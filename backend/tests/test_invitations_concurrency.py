"""Invitaciones y accesos (D-152) con carreras reales: varios hilos, cada uno con su
conexión y su transacción (mismo esquema que tests/accounting/test_concurrency.py: datos
confirmados con nombres únicos; la base de pruebas se destruye al final).

Para forzar un orden, el primer hilo se detiene DENTRO de su transacción (justo después
de registrar la auditoría, con sus bloqueos tomados) y se comprueba que el segundo espera
un bloqueo de Postgres antes de dejar continuar al primero."""

import threading
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.conf import settings as django_settings
from django.db import connection
from rest_framework.test import APIClient

from apps.core import invitations, memberships
from apps.core.exceptions import DomainError, NotAuthorizedError
from apps.core.invitations import (
    InvitationAcceptView,
    accept_invitation,
    create_invitation,
    lookup_invitation,
    resend_invitation,
    revoke_invitation,
)
from apps.core.memberships import change_access
from apps.core.models import Company, Invitation, InvitationSend, Membership, Role, User
from apps.core.tenancy import company_context
from apps.core.views import LoginView, RefreshView

from .accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .conftest import PASSWORD, company_host
from .test_invitations import ACCEPT, NEW_PASSWORD
from .test_subdomain_auth import LOGIN, REFRESH, _cookie_post


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    """La marca django_db crea la base de pruebas aunque el módulo se ejecute solo (las
    demás pruebas no la llevan: confirman datos)."""
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def unblocked(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "La prueba debe confirmar sus datos."
        yield


@pytest.fixture(autouse=True)
def _resend_without_wait(settings):
    settings.INVITATION_RESEND_INTERVAL = timedelta(0)


@pytest.fixture
def tokens(monkeypatch):
    """Tokens en claro que genera apps.core.invitations (en orden)."""
    captured = []
    real = invitations.secrets.token_urlsafe

    def token_urlsafe(nbytes):
        captured.append(real(nbytes))
        return captured[-1]

    monkeypatch.setattr(invitations, "secrets", SimpleNamespace(token_urlsafe=token_urlsafe))
    return captured


def _env(admins=2):
    tag = uuid.uuid4().hex[:12]
    company = Company.all_objects.create(name=f"Invitaciones {tag}", subdomain=f"invc-{tag}")
    members = []
    for i in range(admins):
        user = User.objects.create_user(f"{tag}-admin{i}@example.com", PASSWORD)
        members.append(Membership.objects.create(user=user, company=company, role=Role.ADMIN))
    return SimpleNamespace(tag=tag, company=company, members=members, admin=members[0].user)


def _invite(env, tokens, email, actor=None, role=Role.VIEWER):
    with company_context(env.company):
        invitation = create_invitation(actor=actor or env.admin, email=email, role=role)
    return invitation, tokens[-1]


def _invitation(env, pk):
    with company_context(env.company):
        return Invitation.objects.get(pk=pk)


def _accept(env, token, password=NEW_PASSWORD, account_exists=False):
    def run():
        try:
            return accept_invitation(
                company=env.company,
                token=token,
                password=password,
                full_name="Concurrente",
                account_exists=account_exists,
            )["role"]
        except DomainError as exc:
            return exc.code

    return run


def _as_admin(env, fn, actor=None, **kwargs):
    def run():
        with company_context(env.company):
            try:
                fn(actor=actor or env.admin, **kwargs)
            except Invitation.DoesNotExist:
                return "not_found"
            except NotAuthorizedError:
                return "not_authorized"
            except DomainError as exc:
                return exc.code
            return "ok"

    return run


class Pause:
    """Detiene (una vez) al primer hilo que la llama hasta ``release``."""

    def __init__(self):
        self.reached = threading.Event()
        self.release = threading.Event()
        self._lock = threading.Lock()
        self._used = False

    def __call__(self):
        with self._lock:
            if self._used:
                return
            self._used = True
        self.reached.set()
        assert self.release.wait(TIMEOUT), "La prueba no soltó la pausa."


def pause_after_audit(monkeypatch, module, predicate) -> Pause:
    """Pausa dentro de la transacción, tras el registro de auditoría que cumpla
    ``predicate`` (solo en ``module``: invitations o memberships)."""
    pause = Pause()
    real = module.audit.record

    def record(**kwargs):
        result = real(**kwargs)
        if predicate(kwargs):
            pause()
        return result

    monkeypatch.setattr(module, "audit", SimpleNamespace(record=record))
    return pause


def accepted(kwargs):
    return kwargs["obj"]._meta.label == "core.Invitation" and "accepted_at" in kwargs["changes"]


def renewed(kwargs):
    return kwargs["obj"]._meta.label == "core.Invitation" and "token_renewed" in kwargs["changes"]


def revoked(kwargs):
    return kwargs["obj"]._meta.label == "core.Invitation" and "revoked_at" in kwargs["changes"]


def membership_changed(kwargs):
    return kwargs["obj"]._meta.label == "core.Membership"


def hold_then(first, second, pause, *, second_waits=True):
    """``first`` hasta la pausa; luego ``second``, que debe quedarse esperando un bloqueo;
    luego se suelta ``first``. Devuelve los dos resultados."""
    t1, r1 = _in_thread(first)
    t2, r2 = None, {}
    try:
        assert pause.reached.wait(TIMEOUT), ("El primer hilo no llegó a la pausa.", r1)
        t2, r2 = _in_thread(second)
        if second_waits:
            assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "No esperó al bloqueo."
            assert t2.is_alive()
    finally:
        pause.release.set()
    _join(*(t for t in (t1, t2) if t is not None))
    assert "error" not in r1, r1
    assert "error" not in r2, r2
    return r1["value"], r2["value"]


def at_once(*fns):
    """Lanza ``fns`` a la vez (barrera) y devuelve sus resultados."""
    barrier = threading.Barrier(len(fns), timeout=TIMEOUT)

    def wrap(fn):
        def run():
            barrier.wait()
            return fn()

        return run

    started = [_in_thread(wrap(fn)) for fn in fns]
    _join(*(thread for thread, _ in started))
    for _, outcome in started:
        assert "error" not in outcome, outcome
    return [outcome["value"] for _, outcome in started]


# ------------------------------------------------ dos empresas, una misma persona


def test_new_person_accepting_two_companies_at_once_gets_one_account(
    unblocked, tokens, monkeypatch
):
    first, second = _env(1), _env(1)
    email = f"{first.tag}-doble@example.com"
    inv1, tok1 = _invite(first, tokens, email)
    inv2, tok2 = _invite(second, tokens, email, role=Role.ACCOUNTANT)
    monkeypatch.setattr(InvitationAcceptView, "throttle_classes", [])
    # Las dos peticiones pasan la consulta (no hay cuenta) antes de que ninguna la cree.
    barrier = threading.Barrier(2, timeout=TIMEOUT)
    real_validate = invitations.validate_password

    def validate_together(password, user=None):
        barrier.wait()
        return real_validate(password, user=user)

    monkeypatch.setattr(invitations, "validate_password", validate_together)

    def post(env, token):
        def run():
            response = APIClient(HTTP_HOST=company_host(env.company)).post(
                ACCEPT, {"token": token, "password": NEW_PASSWORD}, format="json"
            )
            return response.status_code, response.json()

        return run

    results = [_in_thread(post(first, tok1)), _in_thread(post(second, tok2))]
    _join(*(t for t, _ in results))
    (s1, b1), (s2, b2) = (r["value"] for _, r in results)
    assert sorted([s1, s2])[0] == 200, (b1, b2)
    loser_status, loser_body = (s2, b2) if s1 == 200 else (s1, b1)
    # Sin 500 y sin estado a medias: conflicto o "vuelve a intentarlo".
    assert loser_status == 409 or loser_body.get("code") == "invitation_retry", loser_body
    loser_env, loser_token = (second, tok2) if s1 == 200 else (first, tok1)
    retry = APIClient(HTTP_HOST=company_host(loser_env.company)).post(
        ACCEPT, {"token": loser_token, "password": NEW_PASSWORD}, format="json"
    )
    assert retry.status_code == 200, retry.json()
    (user,) = User.objects.filter(email__iexact=email)
    assert user.check_password(NEW_PASSWORD)
    roles = dict(
        Membership.objects.filter(user=user, is_active=True).values_list("company_id", "role")
    )
    assert roles == {first.company.pk: Role.VIEWER, second.company.pk: Role.ACCOUNTANT}
    assert _invitation(first, inv1.pk).accepted_by_id == user.pk
    assert _invitation(second, inv2.pk).accepted_by_id == user.pk


def test_existing_account_accepting_two_companies_at_once(unblocked, tokens):
    first, second = _env(1), _env(1)
    user = User.objects.create_user(f"{first.tag}-existe@example.com", PASSWORD)
    _, tok1 = _invite(first, tokens, user.email)
    _, tok2 = _invite(second, tokens, user.email)
    results = at_once(
        _accept(first, tok1, PASSWORD, account_exists=True),
        _accept(second, tok2, PASSWORD, account_exists=True),
    )
    assert results == [Role.VIEWER, Role.VIEWER]
    assert Membership.objects.filter(user=user, is_active=True).count() == 2


# --------------------------------------------- aceptar frente a reenviar o revocar


@pytest.mark.parametrize(
    "holder, other",
    [("accept", "resend"), ("resend", "accept"), ("accept", "revoke"), ("revoke", "accept")],
)
def test_accept_races_with_resend_and_revoke(unblocked, tokens, monkeypatch, holder, other):
    env = _env(1)
    email = f"{env.tag}-carrera@example.com"
    invitation, token = _invite(env, tokens, email)
    ops = {
        "accept": _accept(env, token),
        "resend": _as_admin(env, resend_invitation, invitation_id=invitation.pk),
        "revoke": _as_admin(env, revoke_invitation, invitation_id=invitation.pk),
    }
    predicate = {"accept": accepted, "resend": renewed, "revoke": revoked}[holder]
    pause = pause_after_audit(monkeypatch, invitations, predicate)
    first, second = hold_then(ops[holder], ops[other], pause)
    final = _invitation(env, invitation.pk)
    account = User.objects.filter(email=email).first()
    if holder == "accept":
        assert (first, second) == (Role.VIEWER, "not_found")
        assert final.accepted_by_id == account.pk and final.revoked_at is None
        assert final.send_count == 1 and final.token_hash == invitation.token_hash
        with company_context(env.company):
            assert InvitationSend.objects.filter(invitation_id=invitation.pk).count() == 1
    else:
        assert (first, second) == ("ok", "invalid_invitation")
        assert account is None and final.accepted_at is None
        if holder == "resend":
            # El enlace nuevo sí vale.
            assert lookup_invitation(company=env.company, token=tokens[-1])["email"] == email
        else:
            assert final.revoked_at is not None


# ---------------------- quien invitó pierde el rol, o la persona invitada pierde el acceso


@pytest.mark.parametrize("new_role", [Role.VIEWER, None], ids=["degradado", "baja"])
@pytest.mark.parametrize("holder", ["accept", "change"])
def test_creator_loses_admin_while_invitation_is_accepted(
    unblocked, tokens, monkeypatch, holder, new_role
):
    env = _env(2)
    creator, other_admin = env.members
    email = f"{env.tag}-huerfana@example.com"
    invitation, token = _invite(env, tokens, email, actor=creator.user)
    accept = _accept(env, token)
    change = _as_admin(
        env, change_access, actor=other_admin.user, membership_id=creator.pk, role=new_role
    )
    if holder == "accept":
        pause = pause_after_audit(monkeypatch, invitations, accepted)
        first, second = hold_then(accept, change, pause)
        assert (first, second) == (Role.VIEWER, "ok")
        assert _invitation(env, invitation.pk).accepted_at is not None
        assert Membership.objects.filter(user__email=email, company=env.company).exists()
    else:
        pause = pause_after_audit(monkeypatch, invitations, revoked)
        first, second = hold_then(change, accept, pause)
        assert (first, second) == ("ok", "invalid_invitation")
        final = _invitation(env, invitation.pk)
        assert final.revoked_at is not None and final.accepted_at is None
        assert not User.objects.filter(email=email).exists()


@pytest.mark.parametrize("holder", ["accept", "remove"])
def test_invitee_removed_while_accepting(unblocked, tokens, monkeypatch, holder):
    """Miembro con una invitación abierta a su email (su membresía se reactivó fuera del
    flujo de invitación): la baja y la aceptación se serializan."""
    env = _env(1)
    user = User.objects.create_user(f"{env.tag}-invitado@example.com", PASSWORD)
    membership = Membership.objects.create(
        user=user, company=env.company, role=Role.VIEWER, is_active=False
    )
    invitation, token = _invite(env, tokens, user.email, role=Role.ACCOUNTANT)
    Membership.objects.filter(pk=membership.pk).update(is_active=True)
    accept = _accept(env, token, PASSWORD, account_exists=True)
    remove = _as_admin(env, change_access, membership_id=membership.pk, role=None)
    if holder == "accept":
        pause = pause_after_audit(monkeypatch, invitations, accepted)
        first, second = hold_then(accept, remove, pause)
        assert (first, second) == (Role.VIEWER, "ok")  # ya activa: conserva su rol
        assert _invitation(env, invitation.pk).accepted_at is not None
    else:
        pause = pause_after_audit(monkeypatch, invitations, revoked)
        first, second = hold_then(remove, accept, pause)
        assert (first, second) == ("ok", "invalid_invitation")
        assert _invitation(env, invitation.pk).revoked_at is not None
    membership.refresh_from_db()
    assert not membership.is_active  # en los dos órdenes, la baja queda


# ------------------------------------------------ admin degradado a mitad de operación


@pytest.mark.parametrize("operation", ["create", "resend", "revoke"])
def test_admin_demoted_mid_request_cannot_operate_invitations(
    unblocked, tokens, monkeypatch, operation
):
    env = _env(2)
    victim, demoter = env.members
    # Invitación de OTRO admin (si fuera del degradado, la baja la revocaría de todos modos).
    invitation, _ = _invite(env, tokens, f"{env.tag}-x@example.com", actor=demoter.user)
    ops = {
        "create": (create_invitation, {"email": f"{env.tag}-y@example.com", "role": Role.VIEWER}),
        "resend": (resend_invitation, {"invitation_id": invitation.pk}),
        "revoke": (revoke_invitation, {"invitation_id": invitation.pk}),
    }
    fn, kwargs = ops[operation]
    demote = _as_admin(
        env, change_access, actor=demoter.user, membership_id=victim.pk, role=Role.VIEWER
    )
    pause = pause_after_audit(monkeypatch, memberships, membership_changed)
    first, second = hold_then(demote, _as_admin(env, fn, actor=victim.user, **kwargs), pause)
    assert (first, second) == ("ok", "not_authorized")
    final = _invitation(env, invitation.pk)
    assert final.revoked_at is None and final.send_count == 1
    assert final.token_hash == invitation.token_hash
    with company_context(env.company):
        assert not Invitation.objects.filter(email=f"{env.tag}-y@example.com").exists()


# ----------------------------------------------------------- topes con concurrencia


def _create_many(env, emails):
    return at_once(
        *(_as_admin(env, create_invitation, email=email, role=Role.VIEWER) for email in emails)
    )


def test_pending_limit_holds_under_concurrency(unblocked, tokens, settings):
    settings.INVITATION_MAX_PENDING = 2
    env = _env(1)
    results = _create_many(env, [f"{env.tag}-{i}@example.com" for i in range(5)])
    assert sorted(results) == ["invitation_limit"] * 3 + ["ok"] * 2
    with company_context(env.company):
        assert Invitation.objects.filter(revoked_at__isnull=True).count() == 2


def test_daily_send_limit_holds_under_concurrency(unblocked, tokens, settings):
    settings.INVITATION_DAILY_SEND_LIMIT = 2
    env = _env(1)
    results = _create_many(env, [f"{env.tag}-{i}@example.com" for i in range(5)])
    assert sorted(results) == ["company_send_limit"] * 3 + ["ok"] * 2
    with company_context(env.company):
        assert InvitationSend.objects.count() == 2


def test_same_email_invited_concurrently_only_once(unblocked, tokens):
    env = _env(1)
    results = _create_many(
        env, [f"{env.tag}-Mismo@example.com"] * 2 + [f"{env.tag}-mismo@EXAMPLE.com"] * 2
    )
    assert sorted(results) == ["invitation_pending"] * 3 + ["ok"]


def test_concurrent_resends_respect_the_per_invitation_cap(unblocked, tokens):
    env = _env(1)
    invitation, _ = _invite(env, tokens, f"{env.tag}-reenvios@example.com")
    results = at_once(
        *(_as_admin(env, resend_invitation, invitation_id=invitation.pk) for _ in range(6))
    )
    allowed = invitations.INVITATION_MAX_SENDS - 1
    assert sorted(results) == ["invitation_send_limit"] * (6 - allowed) + ["ok"] * allowed
    final = _invitation(env, invitation.pk)
    assert final.send_count == invitations.INVITATION_MAX_SENDS
    # Solo vale el último token generado por un reenvío confirmado.
    assert lookup_invitation(company=env.company, token=tokens[-1])["email"] == final.email


def test_concurrent_resends_respect_the_minimum_interval(unblocked, tokens, settings, monkeypatch):
    settings.INVITATION_RESEND_INTERVAL = timedelta(minutes=1)
    env = _env(1)
    invitation, _ = _invite(env, tokens, f"{env.tag}-intervalo@example.com")
    # Los cuatro intentos se evalúan justo al vencer la primera espera, aunque
    # la máquina tarde en planificar los hilos. Los bloqueos y envíos siguen en BD.
    with company_context(env.company):
        first = InvitationSend.objects.get(invitation=invitation).created_at
    boundary = first + settings.INVITATION_RESEND_INTERVAL
    monkeypatch.setattr(invitations, "_db_now", lambda: boundary)
    results = at_once(
        *(_as_admin(env, resend_invitation, invitation_id=invitation.pk) for _ in range(4))
    )
    assert sorted(results) == ["invitation_resend_too_soon"] * 3 + ["ok"]
    assert _invitation(env, invitation.pk).send_count == 2


# ------------------------------------------------- baja frente a un login en curso


def test_login_racing_with_removal_does_not_survive_a_reactivation(unblocked, monkeypatch):
    monkeypatch.setattr(LoginView, "throttle_classes", [])
    monkeypatch.setattr(RefreshView, "throttle_classes", [])
    env = _env(1)
    user = User.objects.create_user(f"{env.tag}-sesion@example.com", PASSWORD)
    membership = Membership.objects.create(user=user, company=env.company, role=Role.VIEWER)
    host = company_host(env.company)
    pause = pause_after_audit(monkeypatch, memberships, membership_changed)
    remove = _as_admin(env, change_access, membership_id=membership.pk, role=None)

    def login():
        response = APIClient(HTTP_HOST=host).post(
            LOGIN, {"email": user.email, "password": PASSWORD}, format="json"
        )
        return response.status_code, response.cookies

    removed, (status, cookies) = hold_then(remove, login, pause)
    assert removed == "ok"
    if status != 200:
        return  # el login ya se rechaza: correcto
    raw = cookies[django_settings.JWT_REFRESH_COOKIE_NAME].value
    Membership.objects.filter(pk=membership.pk).update(is_active=True)
    assert _cookie_post(REFRESH, host, raw).status_code == 401
