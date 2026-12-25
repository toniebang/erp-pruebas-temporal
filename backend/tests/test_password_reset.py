"""Contraseña olvidada y cambio de contraseña (D-266)."""

import datetime
import re
import threading

import pytest
from django.conf import settings as django_settings
from django.core import mail, signing
from django.core.cache import cache

from apps.core import password_reset, two_factor
from apps.core.models import AuditLog, Membership, Role, TrustedDevice, TwoFactor, User
from apps.core.tenancy import company_context

from .conftest import PASSWORD, TenantAPIClient, company_host, company_origin

pytestmark = pytest.mark.django_db
FORGOT = "/api/auth/password/forgot/"
RESET = "/api/auth/password/reset/"
CHANGE = "/api/auth/password/change/"
LOGIN = "/api/auth/login/"
REFRESH = "/api/auth/refresh/"
ME = "/api/me/"
NEW = "Otra-contraseña-456"
COOKIE = django_settings.JWT_REFRESH_COOKIE_NAME


@pytest.fixture(autouse=True)
def _clean_counters():
    cache.clear()


@pytest.fixture
def browser(company_a):
    """Navegador sin sesión en la dirección de una empresa."""

    def make(company=company_a, **extra):
        return TenantAPIClient(HTTP_HOST=company_host(company), **extra)

    return make


def _forgot(client, email, **extra):
    return client.post(FORGOT, {"email": email, **extra}, format="json")


def _token(message=None):
    body = (message or mail.outbox[-1]).body
    return re.search(r"#token=([^&\s]+)", body).group(1)


def _ask(client, user):
    assert _forgot(client, user.email).status_code == 202
    return _token()


def _reset(client, token, password=NEW, **extra):
    return client.post(RESET, {"token": token, "password": password, **extra}, format="json")


def _login(client, user, password):
    return client.post(LOGIN, {"email": user.email, "password": password}, format="json")


def _refresh(client, company):
    return client.post(
        REFRESH,
        HTTP_ORIGIN=company_origin(company),
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )


def _change(client, access, current=PASSWORD, new=NEW, **extra):
    return client.post(
        CHANGE,
        {"current_password": current, "password": new, **extra},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {access}",
    )


# --------------------------------------------------------------------- pedir el enlace


def test_forgot_sends_the_link_of_this_company(browser, admin_a, company_a):
    response = _forgot(browser(), admin_a.email.upper(), language="fr")
    assert response.status_code == 202 and not response.content
    (message,) = mail.outbox
    assert message.to == [admin_a.email]
    assert "mot de passe" in message.subject and "60 minutes" in message.body
    assert f"https://{company_host(company_a)}/nueva-contrasena#token=" in message.body
    assert "&lang=fr" in message.body


def test_forgot_answers_the_same_and_sends_nothing_without_access(
    browser, admin_a, admin_b, make_user, company_a
):
    good = _forgot(browser(), admin_a.email)
    mail.outbox.clear()
    retired = make_user("retirada@example.com")
    Membership.objects.create(user=retired, company=company_a, role=Role.VIEWER, is_active=False)
    inactive = make_user("inactiva@example.com")
    Membership.objects.create(user=inactive, company=company_a, role=Role.VIEWER)
    User.objects.filter(pk=inactive.pk).update(is_active=False)
    unusable = make_user("sin-clave@example.com")
    Membership.objects.create(user=unusable, company=company_a, role=Role.VIEWER)
    unusable.set_unusable_password()
    unusable.save()
    for email in (
        "nadie@example.com",
        admin_b.email,
        retired.email,
        inactive.email,
        unusable.email,
    ):
        response = _forgot(browser(REMOTE_ADDR="10.0.0.9"), email)
        assert (response.status_code, response.content) == (good.status_code, good.content)
    root = TenantAPIClient(HTTP_HOST="erp.test")
    assert _forgot(root, admin_a.email).status_code == 202
    assert mail.outbox == []


def test_forgot_limits_each_account_even_if_it_does_not_exist(browser, admin_a):
    for email in (admin_a.email, "nadie@example.com"):
        for n in range(5):
            assert _forgot(browser(REMOTE_ADDR=f"10.0.1.{n}"), email).status_code == 202
        assert _forgot(browser(REMOTE_ADDR="10.0.1.99"), email).status_code == 429
    assert len(mail.outbox) == 5


def test_other_addresses_cannot_use_up_the_limit_of_an_account(browser, admin_a, company_b):
    """Desde otra empresa o el dominio raíz no llega ningún correo: tampoco gasta el cupo."""
    for host in (company_host(company_b), "erp.test"):
        for n in range(5):
            client = TenantAPIClient(HTTP_HOST=host, REMOTE_ADDR=f"10.0.2.{n}")
            assert _forgot(client, admin_a.email).status_code == 202
    assert mail.outbox == []
    assert _forgot(browser(), admin_a.email).status_code == 202
    assert len(mail.outbox) == 1


def test_forgot_limits_each_ip(browser):
    client = browser()
    codes = [_forgot(client, f"p{n}@example.com").status_code for n in range(31)]
    assert codes == [202] * 30 + [429]


def test_forgot_from_another_origin_is_rejected(browser, admin_a, company_b):
    response = browser().post(
        FORGOT, {"email": admin_a.email}, format="json", HTTP_ORIGIN=company_origin(company_b)
    )
    assert response.status_code == 403 and mail.outbox == []


def test_email_leaves_in_another_thread(browser, admin_a, settings, monkeypatch):
    settings.EMAIL_IN_BACKGROUND = True
    release, sent = threading.Event(), threading.Event()

    def slow(message, user_id):
        assert release.wait(5)
        sent.set()

    monkeypatch.setattr(password_reset, "_send", slow)
    assert _forgot(browser(), admin_a.email).status_code == 202  # no espera al correo
    assert not sent.is_set()
    release.set()
    assert sent.wait(5)


def test_mail_failure_is_hidden_and_logged_without_the_address(
    browser, admin_a, monkeypatch, caplog
):
    def fail(self, *args, **kwargs):
        raise OSError(f"rechazado {admin_a.email}")

    monkeypatch.setattr(password_reset.EmailMessage, "send", fail)
    assert _forgot(browser(), admin_a.email).status_code == 202
    assert "No se pudo enviar" in caplog.text
    assert admin_a.email not in caplog.text and "token" not in caplog.text


# --------------------------------------------------------------------- usar el enlace


def test_reset_changes_the_password_once(
    browser, admin_a, company_a, django_capture_on_commit_callbacks
):
    token = _ask(browser(), admin_a)
    other = _ask(browser(), admin_a)
    with django_capture_on_commit_callbacks(execute=True):
        response = _reset(browser(), token, language="en")
    assert response.status_code == 204
    assert COOKIE not in response.cookies  # no inicia sesión
    assert _login(browser(), admin_a, PASSWORD).status_code == 401
    assert _login(browser(), admin_a, NEW).status_code == 200
    # Ni el mismo enlace ni otro pedido antes valen ya.
    for used in (token, other):
        again = _reset(browser(), used, "Tercera-contraseña-789")
        assert again.status_code == 400 and again.json()["code"] == "invalid_reset_link"
    notice = mail.outbox[-1]
    assert notice.to == [admin_a.email] and "has changed" in notice.subject
    assert "#token" not in notice.body and NEW not in notice.body
    with company_context(company_a):
        (row,) = AuditLog.objects.filter(changes__password="reset")
    assert row.user == admin_a and NEW not in str(row.changes)


def test_link_expires_in_one_hour(browser, admin_a, monkeypatch):
    token = _ask(browser(), admin_a)
    now = signing.time.time()
    monkeypatch.setattr(signing.time, "time", lambda: now + 3590)
    weak = _reset(browser(), token, "123")
    assert weak.status_code == 400 and "password" in weak.json()  # todavía vale
    monkeypatch.setattr(signing.time, "time", lambda: now + 3610)
    late = _reset(browser(), token)
    assert late.status_code == 400 and late.json()["code"] == "invalid_reset_link"
    admin_a.refresh_from_db()
    assert admin_a.check_password(PASSWORD)


def test_weak_password_keeps_the_link_alive(browser, admin_a):
    token = _ask(browser(), admin_a)
    response = _reset(browser(), token, "12345678901234")
    assert response.status_code == 400 and response.json()["password"]
    assert _reset(browser(), token).status_code == 204


def test_link_is_only_for_its_company(browser, admin_a, company_b):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.VIEWER)
    token = _ask(browser(), admin_a)
    for client in (browser(company_b), TenantAPIClient(HTTP_HOST="erp.test")):
        response = _reset(client, token)
        assert response.status_code == 400 and response.json()["code"] == "invalid_reset_link"


@pytest.mark.parametrize("case", ["membership", "user", "company", "email"])
def test_link_dies_when_access_is_lost(browser, admin_a, company_a, case):
    token = _ask(browser(), admin_a)
    if case == "membership":
        Membership.objects.filter(user=admin_a).update(is_active=False)
    elif case == "user":
        User.objects.filter(pk=admin_a.pk).update(is_active=False)
    elif case == "email":
        User.objects.filter(pk=admin_a.pk).update(email="nuevo@example.com")
    else:
        with company_context(company_a):
            assert type(company_a).objects.update(is_active=False) == 1
    response = _reset(browser(), token)
    assert response.status_code == 400 and response.json()["code"] == "invalid_reset_link"
    admin_a.refresh_from_db()
    assert admin_a.check_password(PASSWORD)


def test_tampered_or_foreign_tokens_are_rejected(browser, admin_a, company_a):
    token = _ask(browser(), admin_a)
    membership = Membership.objects.get(user=admin_a, company=company_a)
    challenge = two_factor.make_challenge(membership, admin_a)  # firmado, con otro uso
    for bad in ("x", token[:-1] + ("A" if token[-1] != "A" else "B"), challenge):
        response = _reset(browser(), bad)
        assert response.status_code == 400 and response.json()["code"] == "invalid_reset_link"


def test_reset_attempts_are_limited(browser):
    client = browser()
    codes = [_reset(client, "x").status_code for _ in range(11)]
    assert codes == [400] * 10 + [429]


def test_reset_closes_every_session_and_forgets_devices(browser, admin_a, company_a):
    open_session = browser()
    access = _login(open_session, admin_a, PASSWORD).json()["access"]
    membership = Membership.objects.get(user=admin_a, company=company_a)
    row = TwoFactor.objects.create(membership=membership)
    TrustedDevice.objects.create(
        two_factor=row,
        token_hash="x" * 64,
        expires_at=two_factor.timezone.now() + datetime.timedelta(days=1),
    )
    assert _reset(browser(), _ask(browser(), admin_a)).status_code == 204
    assert open_session.get(ME, HTTP_AUTHORIZATION=f"Bearer {access}").status_code == 401
    assert _refresh(open_session, company_a).status_code == 401
    assert not TrustedDevice.objects.exists()


def test_reset_does_not_skip_two_factor(browser, admin_a, company_a):
    membership = Membership.objects.get(user=admin_a, company=company_a)
    TwoFactor.objects.create(
        membership=membership,
        secret=two_factor.encrypt(two_factor.new_secret()),
        confirmed_at=two_factor.timezone.now(),
    )
    assert _reset(browser(), _ask(browser(), admin_a)).status_code == 204
    body = _login(browser(), admin_a, NEW).json()
    assert "access" not in body and body["two_factor"]["challenge"]


# ------------------------------------------------------------- cambiarla con la sesión


def test_change_keeps_this_session_and_closes_the_others(
    browser, admin_a, company_a, settings, django_capture_on_commit_callbacks
):
    settings.JWT_REFRESH_REUSE_GRACE = datetime.timedelta(0)
    here, elsewhere = browser(), browser()
    access = _login(here, admin_a, PASSWORD).json()["access"]
    old = _login(elsewhere, admin_a, PASSWORD).json()["access"]
    with django_capture_on_commit_callbacks(execute=True):
        response = _change(here, access)
    assert response.status_code == 200, response.data
    fresh = response.json()["access"]
    assert here.get(ME, HTTP_AUTHORIZATION=f"Bearer {fresh}").status_code == 200
    assert elsewhere.get(ME, HTTP_AUTHORIZATION=f"Bearer {old}").status_code == 401
    # El otro navegador presenta su cookie revocada: no debe cerrar la sesión nueva.
    assert _refresh(elsewhere, company_a).status_code == 401
    assert _refresh(here, company_a).status_code == 200
    assert _login(browser(), admin_a, NEW).status_code == 200
    assert "ha cambiado" in mail.outbox[-1].subject
    with company_context(company_a):
        assert AuditLog.objects.filter(changes__password="changed", user=admin_a).count() == 1


def test_change_needs_the_current_password(browser, admin_a):
    client = browser()
    access = _login(client, admin_a, PASSWORD).json()["access"]
    response = _change(client, access, current="otra")
    assert response.status_code == 400 and response.json()["code"] == "invalid_password"
    same = _change(client, access, new=PASSWORD)
    assert same.status_code == 400 and same.json()["code"] == "same_password"
    weak = _change(client, access, new="12345678901234")
    assert weak.status_code == 400 and weak.json()["password"]
    admin_a.refresh_from_db()
    assert admin_a.check_password(PASSWORD) and mail.outbox == []
    assert client.get(ME, HTTP_AUTHORIZATION=f"Bearer {access}").status_code == 200


def test_wrong_current_passwords_are_limited(browser, admin_a):
    client = browser()
    access = _login(client, admin_a, PASSWORD).json()["access"]
    codes = [_change(client, access, current="otra").status_code for _ in range(11)]
    assert codes == [400] * 10 + [429]
    assert _change(client, access).status_code == 429  # ni con la buena


def test_change_stops_if_access_is_removed_meanwhile(browser, admin_a, monkeypatch):
    client = browser()
    access = _login(client, admin_a, PASSWORD).json()["access"]
    # La baja se confirma mientras la petición espera el bloqueo de la membresía.
    monkeypatch.setattr(password_reset, "lock_login_access", lambda *a, **k: False)
    response = _change(client, access)
    assert response.status_code == 403 and COOKIE not in response.cookies
    admin_a.refresh_from_db()
    assert admin_a.check_password(PASSWORD)


def test_change_needs_a_session(browser):
    response = browser().post(
        CHANGE, {"current_password": PASSWORD, "password": NEW}, format="json"
    )
    assert response.status_code == 401


@pytest.mark.parametrize("role", list(Role.values))
def test_every_role_can_change_its_password(browser, make_user, company_a, role):
    user = make_user(f"{role}@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    client = browser()
    access = _login(client, user, PASSWORD).json()["access"]
    assert _change(client, access).status_code == 200
