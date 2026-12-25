"""Verificación en dos pasos (2FA)."""

import datetime

import pytest
from cryptography.fernet import Fernet
from django.conf import settings as django_settings
from django.core.management import CommandError, call_command

from apps.core import two_factor
from apps.core.models import (
    AuditLog,
    Membership,
    RecoveryCode,
    Role,
    TrustedDevice,
    TwoFactor,
)
from apps.core.tenancy import company_context

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db
LOGIN = "/api/auth/login/"
VERIFY = "/api/auth/login/verify/"
TWO_FA = "/api/auth/2fa/"
ME = "/api/me/"
MEMBERS = "/api/memberships/"
D = datetime.timedelta


@pytest.fixture
def clock(monkeypatch):
    """Reloj de la 2FA que las pruebas adelantan."""

    class Clock:
        now = two_factor.timezone.now()

        def advance(self, **kwargs):
            self.now += D(**kwargs)

    value = Clock()
    monkeypatch.setattr(two_factor, "_now", lambda: value.now)
    return value


@pytest.fixture(autouse=True)
def no_ip_limits(monkeypatch):
    """Los límites por IP y cuenta tienen sus pruebas; aquí estorbarían."""
    from apps.core.auth import LoginEmailThrottle
    from apps.core.throttling import CompanyReadThrottle

    allow = lambda self, request, view: True  # noqa: E731
    from rest_framework.throttling import ScopedRateThrottle

    for cls in (LoginEmailThrottle, CompanyReadThrottle, ScopedRateThrottle):
        monkeypatch.setattr(cls, "allow_request", allow)


def _member(user, company):
    return Membership.objects.select_related("two_factor").get(user=user, company=company)


def _enroll(client, clock, code=None):
    """Configura la 2FA por la API. Devuelve (secreto, códigos de recuperación)."""
    body = {"password": PASSWORD, **({"code": code} if code else {})}
    started = client.post(TWO_FA + "setup/", body, format="json")
    assert started.status_code == 200, started.data
    secret = started.json()["secret"]
    done = client.post(TWO_FA + "confirm/", {"code": _code(secret)}, format="json")
    assert done.status_code == 200, done.data
    clock.advance(seconds=60)  # el código de la confirmación ya está gastado
    return secret, done.json()["recovery_codes"]


def _code(secret):
    return two_factor.totp(secret, two_factor.current_step())


def _bad(secret):
    """Código de 6 cifras que ahora no vale."""
    step = two_factor.current_step()
    valid = {two_factor.totp(secret, step + n) for n in (-1, 0, 1)}
    return next(c for c in ("000000", "111111", "222222", "333333") if c not in valid)


def _login(client, user, password=PASSWORD):
    return client.post(LOGIN, {"email": user.email, "password": password}, format="json")


def _verify(client, challenge, code, **extra):
    return client.post(VERIFY, {"challenge": challenge, "code": code, **extra}, format="json")


def _challenge(client, user):
    response = _login(client, user)
    assert response.status_code == 200, response.data
    assert "access" not in response.json()
    return response.json()["two_factor"]["challenge"]


@pytest.fixture
def anonymous(company_client):
    return company_client


@pytest.fixture
def company_client(company_a):
    from .conftest import TenantAPIClient, company_host

    def make(company=company_a):
        return TenantAPIClient(HTTP_HOST=company_host(company))

    return make


# ------------------------------------------------------------------ TOTP


@pytest.mark.parametrize(
    ("seconds", "code"),
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")],
)
def test_totp_matches_the_rfc_6238_vectors(seconds, code):
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # noqa: S105 (vector público de la RFC)
    assert two_factor.totp(secret, seconds // 30) == code


def test_secret_is_encrypted_and_codes_are_hashed(client_for, admin_a, company_a, clock):
    secret, codes = _enroll(client_for(admin_a, company_a), clock)
    row = TwoFactor.objects.get()
    assert secret not in row.secret and two_factor.decrypt(row.secret) == secret
    assert len(codes) == 10
    stored = set(RecoveryCode.objects.values_list("code_hash", flat=True))
    assert not stored & set(codes)


# ------------------------------------------------------------------ inicio de sesión


def test_login_without_two_factor_works_and_starts_the_seven_days(
    anonymous, admin_a, company_a, clock
):
    assert "access" in _login(anonymous(), admin_a).json()
    due = _member(admin_a, company_a).two_factor_due_at
    assert due == clock.now + D(days=7)
    clock.advance(days=2)
    _login(anonymous(), admin_a)
    assert _member(admin_a, company_a).two_factor_due_at == due  # no se prorroga


def test_login_with_two_factor_needs_the_code(anonymous, client_for, admin_a, company_a, clock):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    first = _login(client, admin_a)
    assert set(first.json()) == {"two_factor"}
    assert django_settings.JWT_REFRESH_COOKIE_NAME not in first.cookies
    challenge = first.json()["two_factor"]["challenge"]
    wrong = _verify(client, challenge, "000000" if _code(secret) != "000000" else "111111")
    assert wrong.status_code == 401 and wrong.json()["code"] == "invalid_code"
    done = _verify(client, challenge, _code(secret))
    assert done.status_code == 200, done.data
    assert django_settings.JWT_REFRESH_COOKIE_NAME in done.cookies
    assert client.get(ME, HTTP_AUTHORIZATION=f"Bearer {done.json()['access']}").status_code == 200


def test_wrong_password_never_reveals_two_factor(anonymous, client_for, admin_a, company_a, clock):
    _enroll(client_for(admin_a, company_a), clock)
    response = _login(anonymous(), admin_a, "otra-contraseña")
    assert response.status_code == 401 and "two_factor" not in response.json()


def test_a_code_cannot_be_used_twice(anonymous, client_for, admin_a, company_a, clock):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    code = _code(secret)
    client = anonymous()
    assert _verify(client, _challenge(client, admin_a), code).status_code == 200
    again = _verify(client, _challenge(client, admin_a), code)
    assert again.status_code == 401 and again.json()["code"] == "invalid_code"


def test_five_failures_lock_even_the_right_code(anonymous, client_for, admin_a, company_a, clock):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    challenge = _challenge(client, admin_a)
    for _ in range(5):
        assert _verify(client, challenge, _bad(secret)).status_code == 401
    locked = _verify(client, challenge, _code(secret))
    assert locked.status_code == 429 and int(locked["Retry-After"]) > 800
    clock.advance(minutes=16)
    assert _verify(client, _challenge(client, admin_a), _code(secret)).status_code == 200


def test_each_lock_lasts_longer_and_is_audited(anonymous, client_for, admin_a, company_a, clock):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    for minutes in (15, 60, 1440, 1440):
        challenge = _challenge(client, admin_a)
        for _ in range(5):
            assert _verify(client, challenge, _bad(secret)).status_code == 401
        assert _verify(client, challenge, _code(secret)).status_code == 429
        clock.advance(minutes=minutes - 1)
        assert _verify(client, _challenge(client, admin_a), _code(secret)).status_code == 429
        clock.advance(minutes=1, seconds=1)
    with company_context(company_a):
        changes = AuditLog.objects.order_by("id").values_list("changes", flat=True)
        locked = [c["minutes"] for c in changes if c.get("two_factor") == "locked"]
    assert locked == [15, 60, 1440, 1440]
    assert _verify(client, _challenge(client, admin_a), _code(secret)).status_code == 200
    assert TwoFactor.objects.get().lockouts == 0


def test_a_recovery_code_enters_during_the_lock(anonymous, client_for, admin_a, company_a, clock):
    secret, codes = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    challenge = _challenge(client, admin_a)
    for _ in range(5):
        _verify(client, challenge, _bad(secret))
    for _ in range(6):  # uno falso ni se bloquea ni alarga el bloqueo
        assert _verify(client, challenge, "AAAA-BBBB-CCCC-DDDD").status_code == 401
    assert _verify(client, challenge, codes[0]).status_code == 200


def test_rejoining_does_not_recover_a_remembered_device(
    anonymous, client_for, admin_a, second_admin_a, company_a, clock
):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    _remember(client, admin_a, secret)
    member = _member(admin_a, company_a)
    assert client_for(second_admin_a, company_a).delete(f"{MEMBERS}{member.pk}/").status_code == 204
    Membership.objects.filter(pk=member.pk).update(is_active=True)
    assert "two_factor" in _login(client, admin_a).json()


def test_setup_without_a_code_cannot_touch_one_just_activated(
    client_for, admin_a, company_a, clock
):
    _enroll(client_for(admin_a, company_a), clock)
    with pytest.raises(two_factor.DomainError):
        two_factor.begin_setup(_member(admin_a, company_a), verified=False)
    assert TwoFactor.objects.get().pending_secret == ""


def test_old_keys_can_be_retired_after_rotating(client_for, admin_a, company_a, clock, settings):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    new = Fernet.generate_key().decode()
    settings.TWO_FACTOR_ENCRYPTION_KEYS = [new, *settings.TWO_FACTOR_ENCRYPTION_KEYS]
    call_command("rotate_two_factor_keys")
    settings.TWO_FACTOR_ENCRYPTION_KEYS = [new]
    assert two_factor.decrypt(TwoFactor.objects.get().secret) == secret


def test_challenge_is_bound_to_password_company_and_signature(
    anonymous, client_for, admin_a, company_a, company_b, clock
):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    challenge = _challenge(client, admin_a)
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    for host, raw in ((anonymous(company_b), challenge), (client, challenge[:-2] + "xx")):
        response = _verify(host, raw, _code(secret))
        assert response.status_code == 401 and response.json()["code"] == "challenge_expired"
    admin_a.set_password("nueva-contraseña-larga")
    admin_a.save()
    assert _verify(client, challenge, _code(secret)).json()["code"] == "challenge_expired"


def test_removed_member_cannot_finish_the_login(anonymous, client_for, admin_a, company_a, clock):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    challenge = _challenge(client, admin_a)
    Membership.objects.filter(user=admin_a).update(is_active=False)
    assert _verify(client, challenge, _code(secret)).json()["code"] == "challenge_expired"


# ------------------------------------------------------------------ dispositivos recordados


def _remember(client, user, secret):
    response = _verify(client, _challenge(client, user), _code(secret), remember=True)
    assert response.status_code == 200, response.data
    return response


def test_remembered_device_skips_the_code_for_30_days(
    anonymous, client_for, admin_a, company_a, clock
):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    response = _remember(client, admin_a, secret)
    name = two_factor.device_cookie_name(_member(admin_a, company_a))
    cookie = response.cookies[name]
    assert cookie["httponly"] and cookie["secure"] and cookie["samesite"] == "Strict"
    assert cookie["max-age"] == 30 * 24 * 3600 and not cookie["domain"]
    assert cookie.value not in TrustedDevice.objects.get().token_hash
    assert "access" in _login(client, admin_a).json()
    assert "two_factor" in _login(anonymous(), admin_a).json()  # otro navegador
    clock.advance(days=30, seconds=1)
    assert "two_factor" in _login(client, admin_a).json()


def test_not_remembered_by_default(anonymous, client_for, admin_a, company_a, clock):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    _verify(client, _challenge(client, admin_a), _code(secret))
    assert not TrustedDevice.objects.exists()
    assert "two_factor" in _login(client, admin_a).json()


def test_device_of_one_person_does_not_serve_another(
    anonymous, client_for, admin_a, second_admin_a, company_a, clock
):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    _enroll(client_for(second_admin_a, company_a), clock)
    client = anonymous()
    response = _remember(client, admin_a, secret)
    mine = response.cookies[two_factor.device_cookie_name(_member(admin_a, company_a))].value
    theirs = two_factor.device_cookie_name(_member(second_admin_a, company_a))
    client.cookies[theirs] = mine
    assert "two_factor" in _login(client, second_admin_a).json()


@pytest.mark.parametrize("action", ["password", "logout-all", "forget", "change"])
def test_devices_are_forgotten(action, anonymous, client_for, admin_a, company_a, clock):
    api = client_for(admin_a, company_a)
    secret, _ = _enroll(api, clock)
    client = anonymous()
    _remember(client, admin_a, secret)
    password = PASSWORD
    if action == "password":
        password = "nueva-contraseña-larga"  # noqa: S105
        admin_a.set_password(password)
        admin_a.save()
    elif action == "logout-all":
        assert api.post("/api/auth/logout-all/").status_code == 204
    elif action == "forget":
        assert api.post(TWO_FA + "forget-devices/").status_code == 204
    else:
        clock.advance(seconds=60)
        _enroll(api, clock, code=_code(secret))
    assert "two_factor" in _login(client, admin_a, password).json()


# ------------------------------------------------------------------ obligación y plazo


@pytest.mark.parametrize(
    ("role", "payroll", "required"),
    [
        (Role.ADMIN, False, True),
        (Role.ACCOUNTANT, False, True),
        (Role.HR, False, True),
        (Role.VIEWER, True, True),
        (Role.VIEWER, False, False),
    ],
)
def test_after_the_deadline_only_setup_is_allowed(
    role, payroll, required, make_user, client_for, company_a, clock, anonymous
):
    user = make_user("persona@example.com")
    Membership.objects.create(user=user, company=company_a, role=role, can_manage_payroll=payroll)
    _login(anonymous(), user)
    assert (_member(user, company_a).two_factor_due_at is not None) is required
    api = client_for(user, company_a)
    url = "/api/payroll/employees/" if role == Role.HR or payroll else "/api/parties/"
    assert api.get(url).status_code == 200
    clock.advance(days=7, seconds=1)
    if not required:
        assert api.get(url).status_code == 200
        assert api.get(ME).json()["two_factor"]["setup_required"] is False
        return
    assert "access" in _login(anonymous(), user).json()  # entra, pero solo a configurarla
    refused = api.get(url)
    assert refused.status_code == 403
    assert refused.json()["code"] == "two_factor_setup_required"
    assert api.get(ME).json()["two_factor"]["setup_required"] is True
    _enroll(api, clock)
    assert api.get(url).status_code == 200
    assert api.get(ME).json()["two_factor"] == {
        "enabled": True,
        "required": True,
        "deadline": None,
        "setup_required": False,
    }


def test_pending_setup_does_not_count_as_configured(client_for, admin_a, company_a, clock):
    Membership.objects.filter(user=admin_a).update(two_factor_due_at=clock.now - D(days=1))
    api = client_for(admin_a, company_a)
    assert api.post(TWO_FA + "setup/", {"password": PASSWORD}, format="json").status_code == 200
    assert api.get("/api/parties/").status_code == 403


# ------------------------------------------------------------------ gestión propia


def test_setup_needs_the_password_and_a_valid_first_code(client_for, admin_a, company_a, clock):
    api = client_for(admin_a, company_a)
    bad = api.post(TWO_FA + "setup/", {"password": "otra"}, format="json")
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_password"
    none = api.post(TWO_FA + "confirm/", {"code": "123456"}, format="json")
    assert none.json()["code"] == "two_factor_no_setup"
    started = api.post(TWO_FA + "setup/", {"password": PASSWORD}, format="json").json()
    assert started["uri"].startswith("otpauth://totp/OhadaERP%20Empresa%20A")
    assert {len(r) for r in started["qr"]} == {len(started["qr"])}
    wrong = api.post(TWO_FA + "confirm/", {"code": "12345"}, format="json")
    assert wrong.status_code == 400 and wrong.json()["code"] == "invalid_code"
    assert not TwoFactor.objects.filter(confirmed_at__isnull=False).exists()


def test_changing_phone_needs_a_current_code_and_keeps_the_old_until_confirmed(
    client_for, admin_a, company_a, clock
):
    api = client_for(admin_a, company_a)
    secret, _ = _enroll(api, clock)
    refused = api.post(TWO_FA + "setup/", {"password": PASSWORD}, format="json")
    assert refused.status_code == 400 and refused.json()["code"] == "invalid_code"
    body = {"password": PASSWORD, "code": _code(secret)}
    assert api.post(TWO_FA + "setup/", body, format="json").status_code == 200
    assert two_factor.decrypt(TwoFactor.objects.get().secret) == secret


def test_failures_inside_a_session_are_counted_too(client_for, admin_a, company_a, clock):
    api = client_for(admin_a, company_a)
    secret, _ = _enroll(api, clock)
    bad = {"code": _bad(secret)}
    for _ in range(5):
        assert api.post(TWO_FA + "recovery-codes/", bad, format="json").status_code == 400
    assert api.post(TWO_FA + "recovery-codes/", bad, format="json").status_code == 429


def test_recovery_codes_work_once_and_can_be_renewed(
    anonymous, client_for, admin_a, company_a, clock
):
    api = client_for(admin_a, company_a)
    secret, codes = _enroll(api, clock)
    client = anonymous()
    typed = codes[0].lower().replace("-", " ")
    assert _verify(client, _challenge(client, admin_a), typed).status_code == 200
    assert _verify(client, _challenge(client, admin_a), codes[0]).status_code == 401
    assert api.get(TWO_FA).json()["recovery_codes_left"] == 9
    renewed = api.post(TWO_FA + "recovery-codes/", {"code": _code(secret)}, format="json").json()
    assert not set(codes) & set(renewed["recovery_codes"])
    assert _verify(client, _challenge(client, admin_a), codes[1]).status_code == 401
    with company_context(company_a):
        events = [
            c["two_factor"]
            for c in AuditLog.objects.order_by("id").values_list("changes", flat=True)
            if "two_factor" in c
        ]
        text = str(list(AuditLog.objects.values_list("changes", flat=True)))
    assert events == ["enabled", "recovery_code_used", "recovery_codes_renewed"]
    assert secret not in text and codes[0] not in text


def test_only_optional_users_can_disable(make_user, client_for, admin_a, company_a, clock):
    viewer = make_user("lector@example.com")
    Membership.objects.create(user=viewer, company=company_a, role=Role.VIEWER)
    for user, status in ((viewer, 204), (admin_a, 400)):
        api = client_for(user, company_a)
        secret, _ = _enroll(api, clock)
        response = api.post(TWO_FA + "disable/", {"code": _code(secret)}, format="json")
        assert response.status_code == status
        assert api.get(TWO_FA).json()["enabled"] is (status == 400)


# ------------------------------------------------------------------ reinicio


def _reset(client, member):
    return client.post(f"{MEMBERS}{member.pk}/reset-two-factor/")


def test_another_admin_resets_and_setup_is_immediate(
    anonymous, client_for, admin_a, second_admin_a, company_a, clock
):
    secret, _ = _enroll(client_for(admin_a, company_a), clock)
    client = anonymous()
    _remember(client, admin_a, secret)
    boss = client_for(second_admin_a, company_a)
    member = _member(admin_a, company_a)
    rows = {r["id"]: r for r in boss.get(MEMBERS).json()["results"]}
    assert rows[member.pk]["two_factor_enabled"] is True
    assert _reset(boss, member).status_code == 204
    assert not TwoFactor.objects.exists() and not TrustedDevice.objects.exists()
    # La sesión abierta no se puede renovar.
    refresh = client.post(
        "/api/auth/refresh/",
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        HTTP_ORIGIN="https://empresa-a.erp.test",
        secure=True,
    )
    assert refresh.status_code == 401
    access = _login(client, admin_a).json()["access"]
    refused = client.get("/api/parties/", HTTP_AUTHORIZATION=f"Bearer {access}")
    assert refused.json()["code"] == "two_factor_setup_required"
    assert _reset(boss, member).json()["code"] == "two_factor_not_enabled"


def test_reset_is_limited_to_admins_others_and_the_own_company(
    make_user, client_for, admin_a, second_admin_a, admin_b, company_a, company_b, clock
):
    _enroll(client_for(admin_a, company_a), clock)
    Membership.objects.create(user=admin_a, company=company_b, role=Role.VIEWER)
    _enroll(client_for(admin_a, company_b), clock)
    member = _member(admin_a, company_a)
    assert _reset(client_for(admin_a, company_a), member).json()["code"] == "own_two_factor"
    assert _reset(client_for(admin_b, company_b), member).status_code == 404
    user = make_user("contable@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    assert _reset(client_for(user, company_a), member).status_code == 403
    # Reiniciarla en una empresa no toca la de la otra.
    assert _reset(client_for(admin_b, company_b), _member(admin_a, company_b)).status_code == 204
    assert TwoFactor.objects.get().membership_id == member.pk


def test_reset_of_an_optional_user_does_not_use_up_a_future_deadline(
    make_user, anonymous, client_for, admin_a, company_a, clock
):
    viewer = make_user("lector@example.com")
    Membership.objects.create(user=viewer, company=company_a, role=Role.VIEWER)
    _enroll(client_for(viewer, company_a), clock)
    member = _member(viewer, company_a)
    assert _reset(client_for(admin_a, company_a), member).status_code == 204
    Membership.objects.filter(pk=member.pk).update(role=Role.ACCOUNTANT)
    _login(anonymous(), viewer)
    assert _member(viewer, company_a).two_factor_due_at == clock.now + D(days=7)


def test_support_command(client_for, admin_a, company_a, clock):
    options = dict(company="empresa-a", email=admin_a.email, operator="soporte@example.com")
    with pytest.raises(CommandError):
        call_command("reset_two_factor", **options)
    _enroll(client_for(admin_a, company_a), clock)
    call_command("reset_two_factor", **options)
    assert not TwoFactor.objects.exists()
    with company_context(company_a):
        changes = AuditLog.objects.latest("id").changes
    assert changes["two_factor"] == "reset" and changes["operator"] == "soporte@example.com"
