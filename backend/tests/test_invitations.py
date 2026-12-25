"""Invitaciones por email (D-152, segunda entrega): apps.core.invitations."""

import hashlib
import logging
import re
import smtplib
import threading
import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core import invitations
from apps.core.exceptions import DomainError
from apps.core.invitations import accept_invitation, create_invitation
from apps.core.models import (
    AuditLog,
    Company,
    Invitation,
    InvitationSend,
    Membership,
    Role,
    User,
)
from apps.core.tenancy import company_context

from .accounting.test_concurrency import _in_thread, _join
from .conftest import PASSWORD, ROOT_HOST, company_host

URL = "/api/invitations/"
LOOKUP = URL + "lookup/"
ACCEPT = URL + "accept/"
NEW_PASSWORD = "Otra-clave-larga-2026"
TOKEN_RE = re.compile(r"#token=([A-Za-z0-9_-]+)")


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def public(company_a):
    return APIClient(HTTP_HOST=company_host(company_a))


@pytest.fixture
def invite(api, django_capture_on_commit_callbacks):
    """Invita por la API (con el correo enviado) y devuelve (respuesta JSON, token)."""

    def _invite(email="nuevo@example.com", role="viewer", **extra):
        with django_capture_on_commit_callbacks(execute=True):
            response = api.post(URL, {"email": email, "role": role, **extra}, format="json")
        assert response.status_code == 201, response.json()
        return response.json(), token_in(mail.outbox[-1])

    return _invite


def token_in(message) -> str:
    return TOKEN_RE.search(message.body).group(1)


def stored(pk, company):
    with company_context(company):
        return Invitation.objects.get(pk=pk)


def audit_of(company, invitation_pk):
    with company_context(company):
        return list(
            AuditLog.objects.filter(
                object_type="core.Invitation", object_id=str(invitation_pk)
            ).order_by("id")
        )


def all_audit_text(company) -> str:
    with company_context(company):
        return " ".join(str(c) for c in AuditLog.objects.values_list("changes", flat=True))


def lookup(client, token):
    return client.post(LOOKUP, {"token": token}, format="json")


def accept(client, token, password=NEW_PASSWORD, **extra):
    return client.post(ACCEPT, {"token": token, "password": password, **extra}, format="json")


def assert_invalid(response):
    assert response.status_code == 400
    assert response.json() == {
        "detail": invitations.INVALID_INVITATION_MESSAGE,
        "code": "invalid_invitation",
    }


# ------------------------------------------------------------- alta, envío y listado


def test_invite_sends_link_after_commit_and_stores_only_hash(
    invite, api, company_a, admin_a, settings
):
    data, token = invite("Nuevo@Example.COM", "accountant", language="fr")
    assert data["email"] == "nuevo@example.com"
    assert data["role"] == "accountant" and data["language"] == "fr"
    assert data["invited_by"] == admin_a.email
    assert data["last_sent_at"] is None  # el envío va después de confirmar
    message = mail.outbox[-1]
    assert message.to == ["nuevo@example.com"]
    assert message.from_email == settings.DEFAULT_FROM_EMAIL
    assert "Empresa A" in message.subject and "Comptable" in message.body
    assert f"https://empresa-a.erp.test/invitacion#token={token}&lang=fr" in message.body
    assert len(token) >= 43
    invitation = stored(data["id"], company_a)
    assert invitation.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert invitation.last_sent_at is not None
    assert invitation.expires_at - invitation.created_at == timedelta(hours=72)
    with company_context(company_a), connection.cursor() as cursor:
        cursor.execute("SELECT row_to_json(i)::text FROM core_invitation i")
        rows = " ".join(r[0] for r in cursor.fetchall())
    assert token not in rows
    assert token not in all_audit_text(company_a)
    (created,) = audit_of(company_a, data["id"])
    assert created.user == admin_a
    assert created.changes["email"] == "nuevo@example.com"
    listed = api.get(URL).json()
    assert listed["count"] == 1 and listed["results"][0]["id"] == data["id"]
    assert listed["results"][0]["last_sent_at"]


def test_dev_link_uses_scheme_and_port(settings):
    settings.INVITATION_LINK_SCHEME = "http"
    settings.INVITATION_LINK_PORT = "5173"
    settings.TENANT_BASE_DOMAIN = "localhost"
    assert (
        invitations.invitation_link("empresa-demo", "abc")
        == "http://empresa-demo.localhost:5173/invitacion#token=abc"
    )


@pytest.mark.parametrize(
    "language, suffix",
    [("es", "&lang=es"), ("fr", "&lang=fr"), ("en", "&lang=en"), ("de", ""), (None, "")],
)
def test_link_carries_email_language(settings, language, suffix):
    """D-193: la página de aceptar se abre en el idioma del correo; un código no admitido
    no se añade al enlace."""
    settings.INVITATION_LINK_SCHEME = "https"
    settings.INVITATION_LINK_PORT = ""
    settings.TENANT_BASE_DOMAIN = "erp.test"
    assert invitations.invitation_link("empresa-a", "abc", language) == (
        "https://empresa-a.erp.test/invitacion#token=abc" + suffix
    )


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_email_texts_per_language(language):
    message = invitations.build_invitation_email(
        email="x@example.com",
        language=language,
        role=Role.VIEWER,
        company_name="Mi\nEmpresa‮ S.A.",
        subdomain="mi-empresa",
        token="t" * 43,
    )
    assert "Mi Empresa S.A." in message.subject
    assert "\n" not in message.subject and "‮" not in message.body
    assert "72" in message.body
    assert "#token=" + "t" * 43 in message.body


def test_no_email_if_transaction_rolls_back(admin_a, company_a, django_capture_on_commit_callbacks):
    with (
        django_capture_on_commit_callbacks(execute=True) as callbacks,
        pytest.raises(RuntimeError),
        transaction.atomic(),
        company_context(company_a),
    ):
        create_invitation(actor=admin_a, email="x@example.com", role=Role.VIEWER)
        raise RuntimeError("después de invitar")
    assert callbacks == []
    assert mail.outbox == []
    with company_context(company_a):
        assert not Invitation.objects.exists()


def test_smtp_failure_keeps_invitation_and_logs_without_secrets(
    api, company_a, monkeypatch, caplog, django_capture_on_commit_callbacks
):
    def fail(self, fail_silently=False):
        raise smtplib.SMTPRecipientsRefused({"fallo@example.com": (550, b"no")})

    monkeypatch.setattr("django.core.mail.EmailMessage.send", fail)
    tokens = []
    real = invitations.secrets.token_urlsafe
    monkeypatch.setattr(
        invitations.secrets, "token_urlsafe", lambda n: tokens.append(real(n)) or tokens[-1]
    )
    with caplog.at_level(logging.DEBUG), django_capture_on_commit_callbacks(execute=True):
        response = api.post(URL, {"email": "fallo@example.com", "role": "viewer"}, format="json")
    assert response.status_code == 201
    invitation = stored(response.json()["id"], company_a)
    assert invitation.last_sent_at is None and invitation.revoked_at is None
    retry = resend(api, invitation.pk)
    assert retry.json()["code"] == "invitation_resend_too_soon"
    assert "último intento" in retry.json()["detail"]
    warnings = [r for r in caplog.records if r.name == "apps.core.invitations"]
    assert warnings and "SMTPRecipientsRefused" in warnings[0].getMessage()
    for record in caplog.records:
        text = record.getMessage()
        assert tokens[0] not in text and "fallo@example.com" not in text


# --------------------------------------------------------------- permisos y entrada


@pytest.mark.parametrize("role", [Role.VIEWER, Role.ACCOUNTANT])
def test_only_admin(role, make_user, company_a, client_for, invite):
    data, _ = invite()
    user = make_user(f"{role}@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    client = client_for(user, company_a)
    assert client.get(URL).status_code == 403
    body = {"email": "otro@example.com", "role": "viewer"}
    assert client.post(URL, body, format="json").status_code == 403
    assert client.post(f"{URL}{data['id']}/resend/", {}, format="json").status_code == 403
    assert client.delete(f"{URL}{data['id']}/").status_code == 403


def test_service_rechecks_admin(make_user, company_a):
    user = make_user("contador@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    with company_context(company_a), pytest.raises(DomainError):
        create_invitation(actor=user, email="x@example.com", role=Role.VIEWER)


@pytest.mark.parametrize(
    "body",
    [
        {"email": "x@example.com", "role": "admin"},
        {"email": "x@example.com", "role": "owner"},
        {"email": "x@example.com", "role": "viewer", "language": "de"},
        {"email": "x@example.com", "role": "viewer", "company": 2},
        {"email": "no-es-un-email", "role": "viewer"},
        {"role": "viewer"},
    ],
)
def test_invalid_input(api, body):
    assert api.post(URL, body, format="json").status_code == 400


def test_admin_role_rejected_by_service_and_database(admin_a, company_a):
    with company_context(company_a):
        with pytest.raises(DomainError) as exc:
            create_invitation(actor=admin_a, email="x@example.com", role=Role.ADMIN)
        assert exc.value.code == "role_not_invitable"
        now = timezone.now()
        with pytest.raises(IntegrityError), transaction.atomic():
            Invitation.objects.create(
                email="x@example.com",
                role=Role.ADMIN,
                token_hash="a" * 64,
                created_by=admin_a,
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )


def test_rejects_existing_member_and_duplicate_pending(api, invite, make_user, company_a):
    member = make_user("miembro@example.com")
    Membership.objects.create(user=member, company=company_a, role=Role.VIEWER)
    response = api.post(URL, {"email": "MIEMBRO@example.com", "role": "viewer"}, format="json")
    assert response.json()["code"] == "already_member"
    invite("dup@example.com")
    response = api.post(URL, {"email": "Dup@Example.com", "role": "viewer"}, format="json")
    assert response.json()["code"] == "invitation_pending"


def test_pending_limit(api, invite, settings):
    settings.INVITATION_MAX_PENDING = 2
    invite("a@example.com")
    data, _ = invite("b@example.com")
    response = api.post(URL, {"email": "c@example.com", "role": "viewer"}, format="json")
    assert response.json()["code"] == "invitation_limit"
    assert api.delete(f"{URL}{data['id']}/").status_code == 204
    invite("c@example.com")


def test_database_allows_one_open_invitation_per_email(admin_a, company_a, company_b):
    now = timezone.now()

    def insert(email, token_hash, company):
        Invitation.objects.create(
            email=email,
            role=Role.VIEWER,
            token_hash=token_hash,
            created_by=admin_a,
            created_at=now,
            expires_at=now + timedelta(hours=1),
        )

    with company_context(company_a):
        insert("x@example.com", "a" * 64, company_a)
        with pytest.raises(IntegrityError), transaction.atomic():
            insert("X@EXAMPLE.COM", "b" * 64, company_a)
    with company_context(company_b):
        insert("x@example.com", "c" * 64, company_b)  # otra empresa: independiente


def test_database_guards_closed_and_delete(invite, company_a):
    data, _ = invite()
    with company_context(company_a):
        rows = Invitation.objects.filter(pk=data["id"])
        # Sin permiso de UPDATE en la columna ni de DELETE para el rol de la aplicación.
        with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
            rows.update(role=Role.ACCOUNTANT)
        with (
            pytest.raises(DatabaseError, match="permission denied"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute("DELETE FROM core_invitation WHERE id = %s", [data["id"]])
        rows.update(revoked_at=timezone.now())
        with pytest.raises(IntegrityError), transaction.atomic():
            rows.update(expires_at=timezone.now() + timedelta(days=9))


# ----------------------------------------------------------- aislamiento por empresa


def test_isolation_between_companies(invite, client_for, admin_b, company_a, company_b, public):
    data, token = invite()
    other = client_for(admin_b, company_b)
    assert other.get(URL).json()["count"] == 0
    assert other.delete(f"{URL}{data['id']}/").status_code == 404
    assert other.post(f"{URL}{data['id']}/resend/", {}, format="json").status_code == 404
    host_b = APIClient(HTTP_HOST=company_host(company_b))
    assert_invalid(lookup(host_b, token))
    assert_invalid(accept(host_b, token, full_name="X"))
    assert_invalid(lookup(APIClient(HTTP_HOST=ROOT_HOST), token))
    assert lookup(public, token).status_code == 200
    assert stored(data["id"], company_a).accepted_at is None


def test_inactive_company_host_is_invalid(invite, company_a, public):
    _, token = invite()
    with company_context(company_a):  # RLS: solo se modifica la empresa activa
        assert Company.objects.update(is_active=False) == 1
    assert_invalid(lookup(public, token))


def test_foreign_origin_rejected(invite, public):
    _, token = invite()
    response = public.post(
        LOOKUP, {"token": token}, format="json", HTTP_ORIGIN="https://evil.example.com"
    )
    assert response.status_code == 403


# ----------------------------------------------------------------- caducidad, reenvío


def test_expires_after_72_hours(invite, public, monkeypatch):
    _, token = invite()
    real_now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: real_now + timedelta(hours=71, minutes=59))
    assert lookup(public, token).status_code == 200
    monkeypatch.setattr(timezone, "now", lambda: real_now + timedelta(hours=72, seconds=1))
    assert_invalid(lookup(public, token))
    assert_invalid(accept(public, token, full_name="X"))


def test_expired_invitation_is_hidden_and_replaced(invite, api, company_a, monkeypatch):
    data, _ = invite("x@example.com")
    real_now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: real_now + timedelta(hours=73))
    assert api.get(URL).json()["count"] == 0
    new, _ = invite("x@example.com")
    assert stored(data["id"], company_a).revoked_at is not None
    assert audit_of(company_a, data["id"])[-1].changes["reason"] == "expired_replaced"
    assert api.get(URL).json()["results"][0]["id"] == new["id"]


@pytest.mark.parametrize("failure", ["exception", "zero"])
def test_failed_resend_clears_previous_send_date(
    invite, api, company_a, settings, monkeypatch, django_capture_on_commit_callbacks, failure
):
    settings.INVITATION_RESEND_INTERVAL = timedelta(0)
    data, _ = invite()
    assert stored(data["id"], company_a).last_sent_at is not None

    def failed_send(self, fail_silently=False):
        if failure == "exception":
            raise smtplib.SMTPException()
        return 0

    monkeypatch.setattr("django.core.mail.EmailMessage.send", failed_send)
    with django_capture_on_commit_callbacks(execute=True):
        response = resend(api, data["id"])
    assert response.status_code == 200
    assert response.json()["last_sent_at"] is None
    assert stored(data["id"], company_a).last_sent_at is None


def test_resend_invalidates_previous_token(
    invite, api, public, company_a, django_capture_on_commit_callbacks, settings
):
    settings.INVITATION_RESEND_INTERVAL = timedelta(0)
    data, old = invite()
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post(f"{URL}{data['id']}/resend/", {}, format="json")
    assert response.status_code == 200
    new = token_in(mail.outbox[-1])
    assert len(mail.outbox) == 2 and new != old
    assert_invalid(lookup(public, old))
    assert lookup(public, new).status_code == 200
    record = audit_of(company_a, data["id"])[-1]
    assert record.changes["token_renewed"] is True
    assert old not in all_audit_text(company_a) and new not in all_audit_text(company_a)
    assert api.post(f"{URL}{data['id']}/resend/", {"x": 1}, format="json").status_code == 400


def test_revoke(invite, api, public, company_a, admin_a):
    data, token = invite()
    assert api.delete(f"{URL}{data['id']}/").status_code == 204
    assert api.delete(f"{URL}{data['id']}/").status_code == 404
    assert api.post(f"{URL}{data['id']}/resend/", {}, format="json").status_code == 404
    assert api.get(URL).json()["count"] == 0
    assert_invalid(lookup(public, token))
    assert_invalid(accept(public, token, full_name="X"))
    record = audit_of(company_a, data["id"])[-1]
    assert record.user == admin_a and record.changes["revoked_at"][0] is None


def test_huge_id_is_404(api):
    assert api.delete(f"{URL}{2**63}/").status_code == 404


# ------------------------------------------------------------------------ aceptación


def test_accept_new_user(invite, public, company_a):
    data, token = invite("nueva@example.com", "accountant")
    info = lookup(public, token).json()
    assert info["account_exists"] is False
    assert info["company_name"] == "Empresa A" and info["role"] == "accountant"
    assert info["email"] == "nueva@example.com"
    weak = accept(public, token, password="123", full_name="Nueva")
    assert weak.status_code == 400 and "password" in weak.json()
    response = accept(public, token, full_name=" Nueva Persona ")
    assert response.status_code == 200
    assert response.json() == {
        "company_name": "Empresa A",
        "email": "nueva@example.com",
        "role": "accountant",
    }
    user = User.objects.get(email="nueva@example.com")
    assert user.full_name == "Nueva Persona" and user.check_password(NEW_PASSWORD)
    assert Membership.objects.get(user=user, company=company_a).role == Role.ACCOUNTANT
    invitation = stored(data["id"], company_a)
    assert invitation.accepted_by == user and invitation.accepted_at
    assert_invalid(accept(public, token, full_name="Otra vez"))
    login = public.post(
        "/api/auth/login/", {"email": user.email, "password": NEW_PASSWORD}, format="json"
    )
    assert login.status_code == 200
    with company_context(company_a):
        types = set(AuditLog.objects.filter(user=user).values_list("object_type", flat=True))
    assert types == {"core.User", "core.Membership", "core.Invitation"}


def test_existing_user_needs_password_and_gets_access_only_on_accept(
    invite, public, make_user, company_a, company_b
):
    user = make_user("existe@example.com")
    Membership.objects.create(user=user, company=company_b, role=Role.ADMIN)
    data, token = invite("existe@example.com", "viewer")
    assert lookup(public, token).json()["account_exists"] is True
    body = {"email": user.email, "password": PASSWORD}
    assert public.post("/api/auth/login/", body, format="json").status_code == 401
    wrong = accept(public, token, password="incorrecta-123456")
    assert wrong.status_code == 400 and wrong.json()["code"] == "invalid_credentials"
    assert stored(data["id"], company_a).accepted_at is None
    assert not Membership.objects.filter(user=user, company=company_a).exists()
    response = accept(public, token, password=PASSWORD, full_name="Ignorado")
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.full_name == "" and user.check_password(PASSWORD)
    assert Membership.objects.get(user=user, company=company_a).role == Role.VIEWER
    assert public.post("/api/auth/login/", body, format="json").status_code == 200


def test_inactive_user_rejected(invite, public, make_user):
    make_user("inactivo@example.com", is_active=False)
    _, token = invite("inactivo@example.com")
    response = accept(public, token, password=PASSWORD)
    assert response.json()["code"] == "invalid_credentials"


def test_reactivates_inactive_membership_with_invited_role(invite, public, make_user, company_a):
    user = make_user("antiguo@example.com")
    membership = Membership.objects.create(
        user=user, company=company_a, role=Role.VIEWER, is_active=False
    )
    _, token = invite("antiguo@example.com", "accountant")
    assert accept(public, token, password=PASSWORD).status_code == 200
    membership.refresh_from_db()
    assert membership.is_active and membership.role == Role.ACCOUNTANT
    with company_context(company_a):
        record = AuditLog.objects.filter(
            object_type="core.Membership", object_id=str(membership.pk)
        ).get()
    assert record.changes["is_active"] == [False, True]
    assert record.changes["role"] == ["viewer", "accountant"]
    assert "can_view_dashboard" not in record.changes  # ya era False: no se anota


def test_reactivation_drops_a_leftover_dashboard_access(invite, public, make_user, company_a):
    """B4: una membresía inactiva que conservaba ``can_view_dashboard`` (desactivada por
    el admin de Django o por SQL, sin change_access) vuelve SIN acceso al dashboard, y la
    auditoría lo anota."""
    user = make_user("conacceso@example.com")
    membership = Membership.objects.create(
        user=user,
        company=company_a,
        role=Role.VIEWER,
        is_active=False,
        can_view_dashboard=True,
        can_manage_payroll=True,
    )
    _, token = invite("conacceso@example.com", "viewer")
    assert accept(public, token, password=PASSWORD).status_code == 200
    membership.refresh_from_db()
    assert membership.is_active and membership.can_view_dashboard is False
    with company_context(company_a):
        record = AuditLog.objects.filter(
            object_type="core.Membership", object_id=str(membership.pk)
        ).get()
    assert record.changes["can_view_dashboard"] == [True, False]
    assert record.changes["can_manage_payroll"] == [True, False]
    assert "role" not in record.changes


def test_already_active_member_keeps_role(invite, public, make_user, company_a):
    user = make_user("tarde@example.com")
    _, token = invite("tarde@example.com", "viewer")
    Membership.objects.create(user=user, company=company_a, role=Role.ADMIN)
    response = accept(public, token, password=PASSWORD)
    assert response.json()["role"] == "admin"
    assert Membership.objects.get(user=user, company=company_a).role == Role.ADMIN


def test_resend_rejected_once_member(invite, api, make_user, company_a):
    data, _ = invite("ya@example.com")
    Membership.objects.create(user=make_user("ya@example.com"), company=company_a, role="viewer")
    response = api.post(f"{URL}{data['id']}/resend/", {}, format="json")
    assert response.json()["code"] == "already_member"


@pytest.mark.parametrize("token", ["", "corto", "a" * 300, "x" * 43, "tok en" * 8, "é" * 43])
def test_malformed_or_unknown_tokens_get_the_same_answer(public, invite, token):
    invite()
    response = lookup(public, token)
    if token in ("", "a" * 300):
        assert response.status_code == 400  # validación de la entrada
    else:
        assert_invalid(response)


def test_public_body_is_strict(public, invite):
    _, token = invite()
    assert public.post(LOOKUP, {"token": token, "x": 1}, format="json").status_code == 400
    response = public.post(
        ACCEPT, {"token": token, "password": NEW_PASSWORD, "full_name": "a​b"}, format="json"
    )
    assert response.status_code == 400


def test_account_throttle_shared_with_login(invite, public, make_user):
    make_user("fuerza@example.com")
    _, token = invite("fuerza@example.com")
    codes = [accept(public, token, password=f"mala-{i}-xxxxxxxx").status_code for i in range(5)]
    assert codes == [400] * 5
    assert accept(public, token, password=PASSWORD).status_code == 429
    login = public.post(
        "/api/auth/login/", {"email": "fuerza@example.com", "password": PASSWORD}, format="json"
    )
    assert login.status_code == 429


def test_lookup_throttled_by_ip(public, settings):
    rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
    limit = int(rates["invitation_lookup"].split("/")[0])
    codes = [lookup(public, "x" * 43).status_code for _ in range(limit + 1)]
    assert codes[:limit] == [400] * limit and codes[-1] == 429


def test_token_never_logged(invite, public, caplog):
    with caplog.at_level(logging.DEBUG):
        _, token = invite()
        lookup(public, token)
        accept(public, token, password="123", full_name="X")
        accept(public, token, full_name="X")
    assert all(token not in record.getMessage() for record in caplog.records)


def test_concurrent_accepts_single_use(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        assert connection.settings_dict["NAME"].startswith("test_")
        tag = uuid.uuid4().hex[:12]
        company = Company.all_objects.create(name=tag, subdomain=f"inv-{tag}")
        admin = User.objects.create_user(f"{tag}-admin@example.com")
        Membership.objects.create(company=company, user=admin, role=Role.ADMIN)
        tokens = []
        real = invitations.secrets.token_urlsafe
        original = invitations.secrets.token_urlsafe
        invitations.secrets.token_urlsafe = lambda n: tokens.append(real(n)) or tokens[-1]
        try:
            with transaction.atomic(), company_context(company):
                create_invitation(actor=admin, email=f"{tag}-new@example.com", role=Role.VIEWER)
        finally:
            invitations.secrets.token_urlsafe = original
        barrier = threading.Barrier(2, timeout=10)

        def take():
            barrier.wait()
            try:
                accept_invitation(
                    company=company,
                    token=tokens[0],
                    password=NEW_PASSWORD,
                    full_name="Concurrente",
                    account_exists=False,
                )
            except DomainError as exc:
                return exc.code
            return "accepted"

        first, a = _in_thread(take)
        second, b = _in_thread(take)
        _join(first, second)
        assert "error" not in a and "error" not in b, (a, b)
        assert sorted([a["value"], b["value"]]) == ["accepted", "invalid_invitation"]
        user = User.objects.get(email=f"{tag}-new@example.com")
        assert Membership.objects.filter(company=company, user=user, is_active=True).count() == 1


# ----------------------------------------------- topes de envío (revisión M1)


def resend(api, pk):
    return api.post(f"{URL}{pk}/resend/", {}, format="json")


def test_resend_interval_and_max_sends_per_invitation(invite, api, company_a, settings):
    data, _ = invite()
    assert resend(api, data["id"]).json()["code"] == "invitation_resend_too_soon"
    settings.INVITATION_RESEND_INTERVAL = timedelta(0)
    for _ in range(4):
        assert resend(api, data["id"]).status_code == 200
    response = resend(api, data["id"])
    assert response.status_code == 400 and response.json()["code"] == "invitation_send_limit"
    assert stored(data["id"], company_a).send_count == 5
    with company_context(company_a):
        assert InvitationSend.objects.filter(invitation_id=data["id"]).count() == 5


def test_company_daily_limit_counts_revoked_and_recreated(invite, api, settings):
    settings.INVITATION_DAILY_SEND_LIMIT = 3
    for _ in range(3):
        data, _ = invite("bucle@example.com")
        assert api.delete(f"{URL}{data['id']}/").status_code == 204
    response = api.post(URL, {"email": "bucle@example.com", "role": "viewer"}, format="json")
    assert response.json()["code"] == "company_send_limit"
    response = api.post(URL, {"email": "otra@example.com", "role": "viewer"}, format="json")
    assert response.json()["code"] == "company_send_limit"


def test_daily_limit_is_per_company(invite, client_for, admin_b, company_b, settings):
    settings.INVITATION_DAILY_SEND_LIMIT = 1
    invite("a@example.com")
    other = client_for(admin_b, company_b)
    body = {"email": "a@example.com", "role": "viewer"}
    assert other.post(URL, body, format="json").status_code == 201


def test_send_counters_guarded_in_database(invite, company_a):
    data, _ = invite()
    with company_context(company_a):
        rows = Invitation.objects.filter(pk=data["id"])
        with pytest.raises(IntegrityError, match="uno en uno"), transaction.atomic():
            rows.update(send_count=3)
        with pytest.raises(IntegrityError), transaction.atomic():
            rows.update(send_count=0)
        sends = InvitationSend.objects.filter(invitation_id=data["id"])
        with pytest.raises(DatabaseError, match="permission denied"), transaction.atomic():
            sends.update(created_at=timezone.now() - timedelta(days=2))
        with (
            pytest.raises(DatabaseError, match="permission denied"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute("DELETE FROM core_invitationsend")
        # created_at lo fija la base: no se puede fechar un envío en el pasado.
        old = timezone.now() - timedelta(days=2)
        send = InvitationSend.objects.create(invitation_id=data["id"], created_at=old)
        send.refresh_from_db()
        assert send.created_at > old + timedelta(days=1)


def _committed_company(tag):
    company = Company.all_objects.create(name=tag, subdomain=f"inv-{tag}")
    admin = User.objects.create_user(f"{tag}-admin@example.com")
    Membership.objects.create(company=company, user=admin, role=Role.ADMIN)
    return company, admin


def test_concurrent_sends_respect_limits(django_db_setup, django_db_blocker, settings):
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        tag = uuid.uuid4().hex[:12]
        company, admin = _committed_company(tag)
        with transaction.atomic(), company_context(company):
            first = create_invitation(actor=admin, email=f"{tag}-0@example.com", role="viewer")
        settings.INVITATION_DAILY_SEND_LIMIT = 4
        settings.INVITATION_RESEND_INTERVAL = timedelta(0)

        def run(action, count):
            barrier = threading.Barrier(count, timeout=10)

            def work(i):
                barrier.wait()
                try:
                    with transaction.atomic(), company_context(company):
                        action(i)
                except DomainError as exc:
                    return exc.code
                return "ok"

            started = [_in_thread(lambda i=i: work(i)) for i in range(count)]
            _join(*(thread for thread, _ in started))
            assert all("error" not in outcome for _, outcome in started), started
            return [outcome["value"] for _, outcome in started]

        # Tope diario de la empresa: 1 envío previo + 3 → los otros 3 se rechazan.
        results = run(
            lambda i: create_invitation(
                actor=admin, email=f"{tag}-new{i}@example.com", role="viewer"
            ),
            6,
        )
        assert sorted(results) == ["company_send_limit"] * 3 + ["ok"] * 3
        # Tope por invitación (5 envíos en total), con el tope diario ampliado.
        settings.INVITATION_DAILY_SEND_LIMIT = 100
        results = run(
            lambda i: invitations.resend_invitation(actor=admin, invitation_id=first.pk), 8
        )
        accepted = results.count("ok")
        assert 1 <= accepted <= 4
        assert set(results) <= {"ok", "invitation_send_limit", "invitation_resend_too_soon"}
        with transaction.atomic(), company_context(company):
            first.refresh_from_db()
            sends = InvitationSend.objects.filter(invitation=first).count()
            total = InvitationSend.objects.count()
        assert first.send_count == 1 + accepted == sends <= 5
        assert total == 4 + accepted


# ------------------------------------------- invitaciones huérfanas (revisión M2)


@pytest.fixture
def second_admin(make_user, company_a, client_for):
    user = make_user("admin2.a@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ADMIN)
    return client_for(user, company_a)


def _membership_url(user, company):
    return f"/api/memberships/{Membership.objects.get(user=user, company=company).pk}/"


@pytest.mark.parametrize("change", ["demote", "remove"])
def test_creator_losing_admin_revokes_open_invitations(
    change, invite, second_admin, admin_a, company_a, public
):
    data, token = invite("personal@example.com")
    url = _membership_url(admin_a, company_a)
    if change == "demote":
        response = second_admin.patch(url, {"role": "viewer"}, format="json")
        assert response.status_code == 200
    else:
        assert second_admin.delete(url).status_code == 204
    invitation = stored(data["id"], company_a)
    assert invitation.revoked_at is not None
    record = audit_of(company_a, data["id"])[-1]
    assert record.changes["reason"] == "creator_lost_admin"
    assert_invalid(lookup(public, token))
    assert_invalid(accept(public, token, full_name="X"))


def test_removing_member_revokes_invitations_to_their_email(invite, api, make_user, company_a):
    data, _ = invite("doble@example.com")
    user = make_user("doble@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    other, _ = invite("ajena@example.com")
    assert api.delete(_membership_url(user, company_a)).status_code == 204
    assert stored(data["id"], company_a).revoked_at is not None
    assert audit_of(company_a, data["id"])[-1].changes["reason"] == "invitee_access_removed"
    assert stored(other["id"], company_a).revoked_at is None


def test_promoting_or_demoting_non_admin_keeps_invitations(invite, api, make_user, company_a):
    data, _ = invite("sigue@example.com")
    user = make_user("contador@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    url = _membership_url(user, company_a)
    assert api.patch(url, {"role": "viewer"}, format="json").status_code == 200
    assert stored(data["id"], company_a).revoked_at is None


@pytest.mark.parametrize("how", ["role", "membership", "user"])
def test_invitation_invalid_if_creator_no_longer_admin(how, invite, admin_a, company_a, public):
    _, token = invite()
    # Cambio fuera de la API (admin de Django, SQL): sin revocación, la aceptación lo ve.
    if how == "user":
        User.objects.filter(pk=admin_a.pk).update(is_active=False)
    else:
        field = {"role": {"role": Role.VIEWER}, "membership": {"is_active": False}}[how]
        Membership.objects.filter(user=admin_a, company=company_a).update(**field)
    assert_invalid(lookup(public, token))
    assert_invalid(accept(public, token, full_name="X"))


# ----------------------------------------------------- datos sensibles (revisión B1)


def test_password_and_token_hidden_in_error_reports(invite, make_user, company_a):
    from django.views.debug import ExceptionReporter

    make_user("informe@example.com")
    _, token = invite("informe@example.com")
    try:
        accept_invitation(
            company=company_a, token=token, password="secreta-del-informe", account_exists=True
        )
    except DomainError as exc:
        error = exc
    reporter = ExceptionReporter(None, type(error), error, error.__traceback__)
    frames = [
        frame
        for frame in reporter.get_traceback_frames()
        if frame["function"] == "accept_invitation"
    ]
    assert frames
    text = str([frame["vars"] for frame in frames])
    assert "secreta-del-informe" not in text and token not in text


# ------------------------- el intento fallido cuenta para el login (fuera de la prueba)


def test_failed_accept_counts_for_login_after_rollback(django_db_setup, django_db_blocker):
    from django.core.cache import cache

    from apps.core.auth import LoginEmailThrottle

    ip = "10.77.0.1"
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        tag = uuid.uuid4().hex[:12]
        company, admin = _committed_company(tag)
        email = f"{tag}-cuenta@example.com"
        User.objects.create_user(email, PASSWORD)
        with transaction.atomic(), company_context(company):
            create_invitation(actor=admin, email=email, role="viewer")
        with transaction.atomic(), company_context(company):
            invitation = Invitation.objects.get(email=email)
            token = "x" * 43
            # Token conocido para la prueba: se sustituye el hash (columna del ciclo de vida).
            Invitation.objects.filter(pk=invitation.pk).update(token_hash=hash_of(token))
        keys = [f"throttle_login_{ip}", LoginEmailThrottle().key_for_email(email)]
        client = APIClient(HTTP_HOST=company_host(company), REMOTE_ADDR=ip)
        try:
            for i in range(5):
                response = client.post(
                    ACCEPT, {"token": token, "password": f"mala-{i}-xxxxxxxx"}, format="json"
                )
                assert response.json()["code"] == "invalid_credentials"
            # Cada intento fallido se deshizo, pero el contador de la cuenta quedó guardado.
            other_ip = APIClient(HTTP_HOST=company_host(company), REMOTE_ADDR="10.77.0.2")
            keys.append("throttle_login_10.77.0.2")
            body = {"email": email, "password": PASSWORD}
            assert other_ip.post("/api/auth/login/", body, format="json").status_code == 429
            with transaction.atomic(), company_context(company):
                assert Invitation.objects.get(pk=invitation.pk).accepted_at is None
        finally:
            cache.delete_many(keys)


def hash_of(token):
    return hashlib.sha256(token.encode()).hexdigest()


def test_invite_hr(invite):
    data, _ = invite("staff@example.com", "hr", language="es")
    assert data["role"] == "hr"
    assert "Recursos Humanos" in mail.outbox[-1].body
