"""Invitaciones (D-152): entradas hostiles, fugas del token, contraseñas, auditoría y
transacciones. Las carreras con hilos están en test_invitations_concurrency.py.

Complementa tests/test_invitations.py (no repite sus casos)."""

import hashlib
import logging
import unicodedata
import uuid
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.core import audit, invitations
from apps.core.auth import revoke_company_tokens
from apps.core.exceptions import DomainError
from apps.core.invitations import accept_invitation, create_invitation, resend_invitation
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

from .conftest import PASSWORD, company_host
from .test_invitations import (
    ACCEPT,
    LOOKUP,
    NEW_PASSWORD,
    URL,
    accept,
    assert_invalid,
    audit_of,
    lookup,
    stored,
    token_in,
)
from .test_subdomain_auth import REFRESH, _cookie_post, _login_refresh


@pytest.fixture(autouse=True)
def _resend_without_wait(settings):
    """Sin la espera mínima entre reenvíos: aquí se prueba el resto."""
    settings.INVITATION_RESEND_INTERVAL = timedelta(0)


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def public(company_a):
    return APIClient(HTTP_HOST=company_host(company_a))


@pytest.fixture
def invite(api, django_capture_on_commit_callbacks):
    def _invite(email="nuevo@example.com", role="viewer", **extra):
        with django_capture_on_commit_callbacks(execute=True):
            response = api.post(URL, {"email": email, "role": role, **extra}, format="json")
        assert response.status_code == 201, response.json()
        return response.json(), token_in(mail.outbox[-1])

    return _invite


def open_count(company, email=None):
    with company_context(company):
        rows = Invitation.objects.filter(accepted_at__isnull=True, revoked_at__isnull=True)
        if email is not None:
            rows = rows.filter(email__iexact=email)
        return rows.count()


def users_with_email(email):
    """Cuentas con ese email (acotado a ese email, no a la tabla entera)."""
    return list(User.objects.filter(email__iexact=email))


def audit_text(company) -> str:
    with company_context(company):
        return " ".join(str(c) for c in AuditLog.objects.values_list("changes", flat=True))


def failing_audit(monkeypatch, label):
    """La auditoría falla al registrar un objeto de tipo ``label`` (regla 6: el cambio
    debe deshacerse con ella)."""
    real = audit.record

    def record(**kwargs):
        if kwargs["obj"]._meta.label == label:
            raise RuntimeError("auditoría no disponible")
        return real(**kwargs)

    monkeypatch.setattr(audit, "record", record)


# ------------------------------------------------------------------- emails hostiles


def test_email_with_spaces_and_mixed_case_is_one_identity_for_duplicates(api, invite):
    data, _ = invite("  MiXto@Ejemplo.COM  ")
    assert data["email"] == "mixto@ejemplo.com"
    assert mail.outbox[-1].to == ["mixto@ejemplo.com"]
    for variant in ("mixto@EJEMPLO.com", "MIXTO@ejemplo.com", " mixto@ejemplo.com\r\n"):
        response = api.post(URL, {"email": variant, "role": "viewer"}, format="json")
        assert response.json()["code"] == "invitation_pending", variant


@pytest.mark.parametrize(
    "email",
    [
        "x@example.com\r\nBcc: espia@example.com",
        "x@example.com\nBcc: espia@example.com",
        "x\x00@example.com",
        "x@exa\tmple.com",
        "x​@example.com",  # espacio de anchura cero en la parte local
        "x‮@example.com",  # cambio de sentido del texto en la parte local
        "<x@example.com>",
        "X <x@example.com>",
        "x@example.com, y@example.com",
        "x@example.com;y@example.com",
        "аdmin@example.com",  # "a" cirílica en la parte local
        "x@",
        "@example.com",
        "x@" + "a" * 250 + ".com",  # más de 254
    ],
)
def test_hostile_email_rejected_without_storing_or_sending(api, company_a, email):
    response = api.post(URL, {"email": email, "role": "viewer"}, format="json")
    assert response.status_code == 400, (email, response.json())
    assert open_count(company_a) == 0
    assert mail.outbox == []


@pytest.mark.parametrize(
    "email",
    [
        "x@example.com‮",
        "x@‮example.com",
        "x@exa​mple.com",
        "x@example.com​",
        "x@example.com﻿",
    ],
)
def test_format_characters_in_email_domain_rejected(api, company_a, email):
    response = api.post(URL, {"email": email, "role": "viewer"}, format="json")
    assert response.status_code == 400, (ascii(email), response.json())
    assert open_count(company_a) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"email": ["x@example.com"], "role": "viewer"},
        {"email": {"a": 1}, "role": "viewer"},
        {"email": None, "role": "viewer"},
        {"email": 12345, "role": "viewer"},
        {"email": "x@example.com", "role": ["viewer"]},
        {"email": "x@example.com", "role": "Viewer"},
        {"email": "x@example.com", "role": " viewer"},
        {"email": "x@example.com", "role": None},
        {"email": "x@example.com", "role": "viewer", "language": None},
        {"email": "x@example.com", "role": "viewer", "language": "ES"},
        {"email": "x@example.com", "role": "viewer", "token": "a" * 43},
        {"email": "x@example.com", "role": "viewer", "token_hash": "a" * 64},
        {"email": "x@example.com", "role": "viewer", "expires_at": "2099-01-01T00:00:00Z"},
        {"email": "x@example.com", "role": "viewer", "created_by": 1},
        {"email": "x@example.com", "role": "viewer", "accepted_at": None},
    ],
)
def test_create_rejects_wrong_types_and_extra_fields(api, company_a, body):
    response = api.post(URL, body, format="json")
    assert response.status_code == 400, response.json()
    assert open_count(company_a) == 0


def test_existing_account_with_legacy_mixed_case_email_is_reused(invite, public, company_a):
    # Cuenta creada fuera del UserManager (p. ej. a mano), con mayúsculas guardadas.
    legacy = User(email="Mixto.Legado@Example.COM")
    legacy.set_password(PASSWORD)
    legacy.save()
    data, token = invite("mixto.legado@example.com")
    assert lookup(public, token).json()["account_exists"] is True
    response = accept(public, token, password=PASSWORD)
    assert response.status_code == 200, response.json()
    assert users_with_email("mixto.legado@example.com") == [legacy]
    assert Membership.objects.get(user=legacy, company=company_a).role == Role.VIEWER
    assert stored(data["id"], company_a).accepted_by == legacy


def test_legacy_mixed_case_account_cannot_be_taken_over_without_its_password(invite, public):
    legacy = User(email="Duena@Example.COM")
    legacy.set_password(PASSWORD)
    legacy.save()
    _, token = invite("duena@example.com")
    response = accept(public, token, password=NEW_PASSWORD, full_name="Intrusa")
    assert response.json()["code"] == "invalid_credentials"
    legacy.refresh_from_db()
    assert legacy.check_password(PASSWORD) and legacy.full_name == ""
    assert users_with_email("duena@example.com") == [legacy]


def test_homograph_domain_is_a_different_identity(invite, public, admin_a):
    # "exаmple.com" con "а" cirílica: dominio IDN válido, pero es OTRO buzón.
    homograph = "admin.a@exаmple.com"
    _, token = invite(homograph)  # no es "already_member" aunque se parezca a admin_a
    info = lookup(public, token).json()
    # El dominio se guarda canonizado en ASCII (IDNA): el homógrafo se ve como punycode.
    canonical = "admin.a@xn--exmple-4nf.com"
    assert info["email"] == canonical and info["account_exists"] is False
    response = accept(public, token, full_name="Parecida")
    assert response.status_code == 200
    created = User.objects.get(email=canonical)
    assert created.pk != admin_a.pk
    admin_a.refresh_from_db()
    assert admin_a.check_password(PASSWORD)


def test_kelvin_sign_is_folded_and_mail_goes_to_the_folded_address(invite, public, make_user):
    karl = make_user("karl@example.com")
    data, token = invite("Karl@example.com")  # "K" signo de kelvin
    assert data["email"] == "karl@example.com"
    assert mail.outbox[-1].to == ["karl@example.com"]
    assert lookup(public, token).json()["account_exists"] is True
    assert accept(public, token, password=PASSWORD).status_code == 200
    assert users_with_email("karl@example.com") == [karl]


@pytest.mark.parametrize("local", ["ſara", "admın"])  # "ſ" s larga, "ı" sin punto
def test_casefold_lookalike_never_matches_the_ascii_account(invite, public, make_user, local):
    """Python deja "ſ" e "ı" tal cual al pasar a minúsculas, pero ``iexact`` compara con
    ``UPPER()`` de Postgres, que depende de la intercalación de la base: con la de glibc
    (``en_US.UTF-8``/``C.UTF-8``, la habitual en Linux) ``upper('ſ') = 'S'`` y la invitación
    a "ſara@…" (otro buzón) se trataría como la cuenta "sara@…"."""
    ascii_local = local.replace("ſ", "s").replace("ı", "i")
    owner = make_user(f"{ascii_local}@example.com")
    # Sea cual sea la intercalación de la base (pliegue o no 'ſ'/'ı' en UPPER()), la
    # búsqueda de la cuenta decide con la forma normalizada en Python.
    _, token = invite(f"{local}@example.com")
    info = lookup(public, token).json()
    assert info["account_exists"] is False
    response = accept(public, token, full_name="Otra")
    assert response.status_code == 200
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD)


def test_idn_domain_in_unicode_matches_existing_punycode_account(invite, public, make_user):
    make_user("persona@xn--exmple-cua.com")
    _, token = invite("persona@exämple.com")
    assert lookup(public, token).json()["account_exists"] is True


def test_nfc_and_nfd_domain_are_the_same_pending_invitation(api, invite):
    nfc = "persona@exämple.com"
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd
    invite(nfc)
    response = api.post(URL, {"email": nfd, "role": "viewer"}, format="json")
    assert response.status_code == 400 and response.json()["code"] == "invitation_pending"


# ------------------------------------------------------------------- tokens hostiles


def _fullwidth(text):
    return "".join(chr(ord(c) + 0xFEE0) if c.isascii() and c.isalnum() else c for c in text)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t + "\n",
        lambda t: "\n" + t,
        lambda t: " " + t,
        lambda t: t + " ",
        lambda t: t + "\x00",
        lambda t: t.swapcase(),
        lambda t: t + "=",
        lambda t: t[:-1],
        lambda t: t + "A",
        lambda t: t[:10] + "​" + t[10:],
        _fullwidth,
        lambda t: hashlib.sha256(t.encode()).hexdigest(),  # la huella guardada
        lambda t: f"#token={t}",
        lambda t: f"{t}%00",
        lambda t: t.replace("-", "+").replace("_", "/"),  # base64 normal, no urlsafe
    ],
    ids=[
        "salto-final",
        "salto-inicial",
        "espacio-inicial",
        "espacio-final",
        "nul",
        "mayusculas",
        "relleno",
        "corto",
        "largo",
        "anchura-cero",
        "ancho-completo",
        "huella",
        "fragmento",
        "nul-url",
        "base64",
    ],
)
def test_near_miss_tokens_are_rejected_and_leave_the_invitation_open(
    invite, public, company_a, mutate
):
    data, token = invite()
    bad = mutate(token)
    if bad == token:  # p. ej. swapcase de un token sin letras (no ocurre en la práctica)
        pytest.skip("la mutación no cambia el token")
    for response in (lookup(public, bad), accept(public, bad, full_name="X")):
        assert response.status_code == 400
        assert set(response.json()) <= {"detail", "code", "token", "error_codes"}
    assert open_count(company_a) == 1
    assert not users_with_email("nuevo@example.com")
    assert lookup(public, token).status_code == 200
    assert stored(data["id"], company_a).accepted_at is None


@pytest.mark.parametrize(
    "value",
    [123, 12345678901234567890123, 1.5, 1e300, True, False, None, [], {}, ["x" * 43], {"$ne": ""}],
)
@pytest.mark.parametrize("url", [LOOKUP, ACCEPT])
def test_token_with_wrong_json_type_is_a_clean_400(invite, public, company_a, url, value):
    invite()
    body = {"token": value}
    if url == ACCEPT:
        body.update(password=NEW_PASSWORD, full_name="X")
    response = public.post(url, body, format="json")
    assert response.status_code == 400, response.content
    assert open_count(company_a) == 1
    assert not users_with_email("nuevo@example.com")


@pytest.mark.parametrize(
    "field, value",
    [
        ("password", ["x"]),
        ("password", {"a": 1}),
        ("password", None),
        ("password", ""),
        ("password", "x" * 1025),
        ("password", NEW_PASSWORD + "\x00"),
        ("full_name", None),
        ("full_name", ["Ana"]),
        ("full_name", "A" * 201),
        ("full_name", "Ana\nBcc: x"),
        ("full_name", "Ana‮admin"),
    ],
)
def test_accept_rejects_bad_password_and_name_types(invite, public, company_a, field, value):
    _, token = invite()
    body = {"token": token, "password": NEW_PASSWORD, "full_name": "Ana", field: value}
    response = public.post(ACCEPT, body, format="json")
    assert response.status_code == 400, response.content
    assert open_count(company_a) == 1
    assert not users_with_email("nuevo@example.com")


@pytest.mark.parametrize(
    "extra",
    [
        {"role": "admin"},
        {"email": "otro@example.com"},
        {"company": 1},
        {"account_exists": False},
        {"accepted_by": 1},
        {"is_staff": True},
        {"is_superuser": True},
    ],
)
def test_accept_with_extra_fields_changes_nothing(invite, public, company_a, make_user, extra):
    make_user("otro@example.com")
    _, token = invite()
    response = accept(public, token, full_name="Ana", **extra)
    assert response.status_code == 400
    assert list(response.json()) != ["detail"]  # error de validación, no de la invitación
    assert open_count(company_a) == 1
    assert not users_with_email("nuevo@example.com")
    assert not Membership.objects.filter(user__email="otro@example.com").exists()


@pytest.mark.parametrize("url", [LOOKUP, ACCEPT])
@pytest.mark.parametrize(
    "payload, content_type",
    [
        ("[]", "application/json"),
        ('"texto"', "application/json"),
        ("null", "application/json"),
        ("42", "application/json"),
        ("", "application/json"),
        ("{", "application/json"),
        ('{"token": "\\ud800"}', "application/json"),
        ("token=abc&password=x", "application/x-www-form-urlencoded"),
        ("token=abc", "text/plain"),
    ],
)
def test_malformed_bodies_never_succeed_nor_crash(
    public, invite, company_a, url, payload, content_type
):
    invite()
    response = public.generic("POST", url, payload, content_type=content_type)
    assert 400 <= response.status_code < 500, (response.status_code, response.content)
    assert open_count(company_a) == 1


@pytest.mark.parametrize("size", [201, 300_000, 2 * 1024 * 1024])
def test_huge_tokens_are_rejected_without_crash(public, invite, size):
    invite()
    response = lookup(public, "a" * size)
    assert response.status_code in (400, 413)


# --------------------------------------------------------------------- contraseñas


@pytest.mark.parametrize(
    "password",
    [
        "nueva.persona@example.com",
        "NUEVA.PERSONA@EXAMPLE.COM",
        "password1234",
        "123456789012",
        "corta-1",
    ],
)
def test_weak_or_email_like_password_rejected_for_new_account(invite, public, company_a, password):
    _, token = invite("nueva.persona@example.com")
    response = accept(public, token, password=password, full_name="Nueva Persona")
    assert response.status_code == 400 and "password" in response.json()
    assert not users_with_email("nueva.persona@example.com")
    assert open_count(company_a) == 1


def test_password_equal_to_full_name_rejected(invite, public):
    _, token = invite("persona.x@example.com")
    name = "Mariano Obiang Nsue Ndong"
    response = accept(public, token, password=name, full_name=name)
    assert response.status_code == 400 and "password" in response.json()


# ------------------------------------------------- empresa desactivada y otras carreras


def test_accept_on_deactivated_company_host_is_invalid(invite, public, company_a):
    data, token = invite()
    with company_context(company_a):
        assert Company.objects.update(is_active=False) == 1
    assert_invalid(accept(public, token, full_name="X"))
    assert not users_with_email("nuevo@example.com")
    assert stored(data["id"], company_a).accepted_at is None


def test_company_deactivated_after_the_view_resolved_it_is_rejected(invite, company_a):
    data, token = invite()
    stale = Company.all_objects.get(pk=company_a.pk)  # la vista ya la tenía en memoria
    with company_context(company_a):
        Company.objects.update(is_active=False)
    with pytest.raises(DomainError) as exc:
        accept_invitation(
            company=stale,
            token=token,
            password=NEW_PASSWORD,
            full_name="X",
            account_exists=False,
        )
    assert exc.value.code == "invalid_invitation"
    assert stored(data["id"], company_a).accepted_at is None


def test_account_created_between_lookup_and_accept_asks_to_retry(invite, company_a, make_user):
    data, token = invite("carrera@example.com")
    # La consulta vio account_exists=False; antes de aceptar, alguien crea la cuenta.
    owner = make_user("carrera@example.com")
    with pytest.raises(DomainError) as exc:
        accept_invitation(
            company=company_a,
            token=token,
            password=NEW_PASSWORD,
            full_name="Atacante",
            account_exists=False,
        )
    assert exc.value.code == "invitation_retry"
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD) and owner.full_name == ""
    assert not Membership.objects.filter(user=owner, company=company_a).exists()
    assert stored(data["id"], company_a).accepted_at is None


def test_account_created_mid_request_cannot_be_claimed_with_a_new_password(
    invite, public, company_a, make_user, monkeypatch
):
    _, token = invite("mitad@example.com")
    real_lookup = invitations.lookup_invitation
    created = []

    def lookup_then_register(**kwargs):
        result = real_lookup(**kwargs)
        if not created:
            created.append(make_user("mitad@example.com"))  # entre la consulta y la aceptación
        return result

    monkeypatch.setattr(invitations, "lookup_invitation", lookup_then_register)
    first = accept(public, token, full_name="Intruso")
    assert first.status_code == 400 and first.json()["code"] == "invitation_retry"
    # Al reintentar ya se exige la contraseña de esa cuenta: la nueva no sirve.
    second = accept(public, token, full_name="Intruso")
    assert second.json()["code"] == "invalid_credentials"
    owner = created[0]
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD)
    assert not Membership.objects.filter(user=owner, company=company_a).exists()
    assert accept(public, token, password=PASSWORD).status_code == 200


def test_demoted_creator_repromoted_does_not_resurrect_the_link(
    public, api, make_user, company_a, client_for, django_capture_on_commit_callbacks
):
    other = make_user("otro.admin@example.com")
    other_member = Membership.objects.create(user=other, company=company_a, role=Role.ADMIN)
    body = {"email": "huerfana@example.com", "role": "viewer"}
    with django_capture_on_commit_callbacks(execute=True):
        assert client_for(other, company_a).post(URL, body, format="json").status_code == 201
    token = token_in(mail.outbox[-1])
    url = f"/api/memberships/{other_member.pk}/"
    assert api.patch(url, {"role": "viewer"}, format="json").status_code == 200
    assert_invalid(lookup(public, token))
    assert api.patch(url, {"role": "admin"}, format="json").status_code == 200
    assert_invalid(lookup(public, token))
    assert_invalid(accept(public, token, full_name="X"))
    assert not users_with_email("huerfana@example.com")


# -------------------------------------------------------- auditoría y transacciones


@pytest.mark.parametrize("label", ["core.User", "core.Membership", "core.Invitation"])
def test_accept_is_all_or_nothing_when_audit_fails(invite, company_a, monkeypatch, label):
    data, token = invite("todo@example.com", "accountant")
    before = len(audit_of(company_a, data["id"]))
    failing_audit(monkeypatch, label)
    with pytest.raises(RuntimeError, match="auditoría"):
        accept_invitation(
            company=company_a,
            token=token,
            password=NEW_PASSWORD,
            full_name="Todo",
            account_exists=False,
        )
    assert not users_with_email("todo@example.com")
    invitation = stored(data["id"], company_a)
    assert invitation.accepted_at is None and invitation.accepted_by is None
    assert len(audit_of(company_a, data["id"])) == before
    with company_context(company_a):
        assert not AuditLog.objects.filter(
            object_type__in=["core.User", "core.Membership"], changes__invitation=data["id"]
        ).exists()


def test_accept_reactivation_is_all_or_nothing_when_audit_fails(
    invite, company_a, make_user, monkeypatch
):
    user = make_user("reactiva@example.com")
    membership = Membership.objects.create(
        user=user, company=company_a, role=Role.VIEWER, is_active=False
    )
    data, token = invite("reactiva@example.com", "accountant")
    failing_audit(monkeypatch, "core.Invitation")
    with pytest.raises(RuntimeError):
        accept_invitation(company=company_a, token=token, password=PASSWORD, account_exists=True)
    membership.refresh_from_db()
    assert not membership.is_active and membership.role == Role.VIEWER
    assert stored(data["id"], company_a).accepted_at is None


def test_create_is_rolled_back_and_sends_nothing_when_audit_fails(
    admin_a, company_a, monkeypatch, django_capture_on_commit_callbacks
):
    failing_audit(monkeypatch, "core.Invitation")
    with (
        django_capture_on_commit_callbacks(execute=True) as callbacks,
        pytest.raises(RuntimeError),
        company_context(company_a),
    ):
        create_invitation(actor=admin_a, email="sin-auditoria@example.com", role=Role.VIEWER)
    assert callbacks == [] and mail.outbox == []
    assert open_count(company_a) == 0
    with company_context(company_a):
        assert not InvitationSend.objects.exists()  # el tope diario no se consume


def test_resend_is_rolled_back_and_old_link_still_works_when_audit_fails(
    invite, public, admin_a, company_a, monkeypatch, django_capture_on_commit_callbacks
):
    data, token = invite()
    before = stored(data["id"], company_a)
    sent = len(mail.outbox)
    failing_audit(monkeypatch, "core.Invitation")
    with (
        django_capture_on_commit_callbacks(execute=True) as callbacks,
        pytest.raises(RuntimeError),
        company_context(company_a),
    ):
        resend_invitation(actor=admin_a, invitation_id=data["id"])
    after = stored(data["id"], company_a)
    assert (after.token_hash, after.expires_at, after.send_count) == (
        before.token_hash,
        before.expires_at,
        before.send_count,
    )
    with company_context(company_a):
        assert InvitationSend.objects.filter(invitation_id=data["id"]).count() == 1
    assert callbacks == [] and len(mail.outbox) == sent
    assert lookup(public, token).status_code == 200


def test_revoke_is_rolled_back_when_audit_fails(invite, public, api, company_a, monkeypatch):
    data, token = invite()
    failing_audit(monkeypatch, "core.Invitation")
    response = api.delete(f"{URL}{data['id']}/")
    assert response.status_code == 500
    assert stored(data["id"], company_a).revoked_at is None
    assert lookup(public, token).status_code == 200


def test_expired_replacement_is_rolled_back_with_the_new_invitation(
    invite, admin_a, company_a, monkeypatch
):
    data, _ = invite("caduca@example.com")
    real_now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: real_now + timedelta(hours=73))
    real = audit.record

    def fail_on_create(**kwargs):
        if kwargs["action"] == "create":
            raise RuntimeError("auditoría no disponible")
        return real(**kwargs)

    monkeypatch.setattr(audit, "record", fail_on_create)
    with pytest.raises(RuntimeError), company_context(company_a):
        create_invitation(actor=admin_a, email="caduca@example.com", role=Role.VIEWER)
    # La invitación caducada sigue abierta (no se cerró a medias).
    assert stored(data["id"], company_a).revoked_at is None


def test_full_lifecycle_audit_trail_is_complete_and_secret_free(
    invite, api, public, admin_a, company_a, django_capture_on_commit_callbacks
):
    data, first_token = invite("traza@example.com", "accountant")
    with django_capture_on_commit_callbacks(execute=True):
        assert api.post(f"{URL}{data['id']}/resend/", {}, format="json").status_code == 200
    token = token_in(mail.outbox[-1])
    assert accept(public, token, full_name="Traza").status_code == 200
    user = User.objects.get(email="traza@example.com")
    records = audit_of(company_a, data["id"])
    assert [(r.action, r.user_id) for r in records] == [
        ("create", admin_a.pk),
        ("update", admin_a.pk),
        ("update", user.pk),
    ]
    assert all(r.created_at for r in records)
    assert records[1].changes["token_renewed"] is True
    assert records[2].changes["accepted_by"] == user.pk
    with company_context(company_a):
        membership_audit = AuditLog.objects.get(
            object_type="core.Membership",
            object_id=str(Membership.objects.get(user=user, company=company_a).pk),
        )
        user_audit = AuditLog.objects.get(object_type="core.User", object_id=str(user.pk))
    assert membership_audit.user == user and membership_audit.changes["role"] == "accountant"
    assert user_audit.changes["source"] == "invitation"
    text = audit_text(company_a)
    stored_hash = stored(data["id"], company_a).token_hash
    for secret in (first_token, token, stored_hash, NEW_PASSWORD, user.password):
        assert secret not in text


# --------------------------------------------------------------- el token no se filtra


def test_token_and_hash_never_leak_in_responses_logs_or_errors(
    invite,
    api,
    public,
    company_a,
    make_user,
    caplog,
    monkeypatch,
    django_capture_on_commit_callbacks,
):
    formatter = logging.Formatter("%(message)s")
    with caplog.at_level(logging.DEBUG):
        data, token = invite("fuga@example.com")
        token_hash = stored(data["id"], company_a).token_hash
        bodies = [api.get(URL).content]
        with django_capture_on_commit_callbacks(execute=True):
            resent = api.post(f"{URL}{data['id']}/resend/", {}, format="json")
        bodies.append(resent.content)
        new_token = token_in(mail.outbox[-1])
        new_hash = stored(data["id"], company_a).token_hash
        bodies.append(lookup(public, new_token).content)
        bodies.append(accept(public, new_token, password="corta", full_name="F").content)
        bodies.append(lookup(public, token).content)  # el antiguo
        # Un 500 con traza en el log (auditoría caída) tampoco debe llevar el token.
        failing_audit(monkeypatch, "core.Invitation")
        crashed = accept(public, new_token, full_name="F")
        assert crashed.status_code == 500
        bodies.append(crashed.content)
        monkeypatch.undo()
        ok = accept(public, new_token, full_name="F")
        assert ok.status_code == 200
        bodies.append(ok.content)
        assert not ok.cookies  # aceptar no inicia sesión
        assert set(ok.json()) == {"company_name", "email", "role"}
    secrets = (token, new_token, token_hash, new_hash, NEW_PASSWORD)
    blob = b" ".join(bodies)
    for secret in secrets:
        assert secret.encode() not in blob
    log_text = " ".join(
        formatter.format(record) + (record.exc_text or "") for record in caplog.records
    )
    for secret in secrets:
        assert secret not in log_text
    for message in mail.outbox:
        body = message.body
        assert "?" not in body.split("#token=")[0].rsplit("\n", 1)[-1]  # solo en el fragmento
        assert message.subject.count("#token=") == 0


def test_list_and_resend_responses_have_no_secret_fields(
    invite, api, django_capture_on_commit_callbacks
):
    data, _ = invite()
    with django_capture_on_commit_callbacks(execute=True):
        resent = api.post(f"{URL}{data['id']}/resend/", {}, format="json").json()
    listed = api.get(URL).json()["results"][0]
    for row in (data, resent, listed):
        assert not {"token", "token_hash", "link", "url"} & set(row)


# ------------------------------------------------- idioma del enlace del correo (D-193)


@pytest.mark.parametrize(
    "language",
    ["de", "ES", "Fr", " fr", "fr ", "fr\n", "fr&lang=en", "fr&token=x", "fr#x", "", "__proto__"],
)
def test_email_with_unsupported_language_has_no_lang_and_falls_back_to_spanish(settings, language):
    """Un idioma no admitido (o con caracteres de más) no se añade al fragmento del enlace
    ni puede inyectar otro parámetro; el correo sale en español."""
    settings.INVITATION_LINK_SCHEME = "https"
    settings.INVITATION_LINK_PORT = ""
    settings.TENANT_BASE_DOMAIN = "erp.test"
    token = "t" * 43
    message = invitations.build_invitation_email(
        email="x@example.com",
        language=language,
        role=Role.ACCOUNTANT,
        company_name="Empresa",
        subdomain="empresa-a",
        token=token,
    )
    link_line = next(line for line in message.body.splitlines() if "#token=" in line)
    assert link_line == f"https://empresa-a.erp.test/invitacion#token={token}"
    assert "lang=" not in message.body
    assert message.subject.startswith("Invitación a")
    assert "Contador" in message.body


# --------------------------------------------- revoke_company_tokens (acotado por usuario)


def test_revoke_company_tokens_is_scoped_to_user_and_company(make_user, company_a, company_b):
    alice = make_user("alice.tokens@example.com")
    bob = make_user("bob.tokens@example.com")
    for user in (alice, bob):
        Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    Membership.objects.create(user=alice, company=company_b, role=Role.VIEWER)
    host_a, host_b = company_host(company_a), company_host(company_b)
    alice_a = [_login_refresh(host_a, alice.email) for _ in range(3)]
    alice_b = _login_refresh(host_b, alice.email)
    bob_a = _login_refresh(host_a, bob.email)
    # Uno de Alice en A ya caducado: no cuenta. Uno ilegible (sin cid): se revoca por
    # precaución (documentado en revoke_company_tokens).
    now = timezone.now()
    expired = OutstandingToken.objects.get(user=alice, token=alice_a[2])
    OutstandingToken.objects.filter(pk=expired.pk).update(expires_at=now - timedelta(seconds=1))
    garbage = OutstandingToken.objects.create(
        user=alice,
        jti=uuid.uuid4().hex,
        token="no-es-un-jwt",
        created_at=now,
        expires_at=now + timedelta(days=1),
    )
    assert revoke_company_tokens(alice.pk, company_a.pk) == 3
    assert revoke_company_tokens(alice.pk, company_a.pk) == 0  # idempotente
    assert BlacklistedToken.objects.filter(token=garbage).exists()
    assert not BlacklistedToken.objects.filter(token=expired).exists()
    assert not BlacklistedToken.objects.filter(token__user=bob).exists()
    # Antes de usar los revocados (un refresh revocado se trata como reutilización).
    assert _cookie_post(REFRESH, host_b, alice_b).status_code == 200
    assert _cookie_post(REFRESH, host_a, bob_a).status_code == 200
    for raw in alice_a[:2]:
        assert _cookie_post(REFRESH, host_a, raw).status_code == 401
