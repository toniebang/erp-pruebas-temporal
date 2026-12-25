"""Invitaciones por email a la empresa (D-152, segunda entrega).

Flujo:
1. Un administrador de la empresa del Host invita a un email con rol ``accountant`` o
   ``viewer`` (``create_invitation``). Se genera un token aleatorio
   (``secrets.token_urlsafe(32)``) y se guarda SOLO su SHA-256. Tras confirmar la
   transacción se envía el correo con el enlace
   ``<esquema>://<subdominio>.<TENANT_BASE_DOMAIN>[:puerto]/invitacion#token=<token>``
   (el token va en el fragmento: el navegador no lo envía al servidor ni en ``Referer``).
2. Quien recibe el enlace consulta la invitación (``lookup``) y la acepta (``accept``)
   en el subdominio de la empresa, sin sesión. Si ya tiene cuenta (identidad global),
   prueba su identidad con su contraseña; si no, crea la cuenta. El acceso solo se
   activa al aceptar (decisión del usuario, 2026-12-16). No se inicia sesión: el
   frontend lleva al login.
3. Caduca a las 72 horas (``INVITATION_TTL``). Reenviar genera un token nuevo y una
   caducidad nueva; el enlace anterior deja de valer. Revocar la cierra. Un solo uso.

El token en claro nunca se guarda ni se escribe en logs ni en la auditoría.

Topes de envío (revisión de seguridad M1), contados en la base con la empresa bloqueada
(``core_invitationsend``, append-only, ``created_at`` = ``now()`` de la base): como mucho
``INVITATION_MAX_SENDS`` intentos por invitación, uno por ``INVITATION_RESEND_INTERVAL`` y
``INVITATION_DAILY_SEND_LIMIT`` por empresa en 24 horas (también de invitaciones revocadas
o sustituidas). Los límites de la caché de las vistas son solo una primera barrera.

Invitaciones huérfanas (revisión M2): una invitación solo vale mientras quien la creó
siga siendo administrador activo de la empresa (con usuario activo). Además, al quitarle
el rol de administrador o el acceso (``apps.core.memberships.change_access``) se revocan
con auditoría sus invitaciones abiertas, y al retirarle el acceso, también las dirigidas
a su email.

Orden de bloqueos: las operaciones del administrador bloquean la empresa
(``FOR NO KEY UPDATE``, como ``apps.core.memberships``) y después la invitación;
``change_access`` bloquea la empresa, las invitaciones afectadas y después la membresía;
la aceptación bloquea solo la invitación (``FOR UPDATE``) y después la membresía. Así
invitación → membresía es siempre el mismo orden.

Conservación de los datos de invitaciones (emails de personas que no llegan a ser
usuarios) y de su auditoría: POR VERIFICAR (normativa de protección de datos).
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import EmailMessage
from django.db import connection, transaction
from django.db.models import Max, Q
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from rest_framework import generics, serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import audit
from .access_log import access_change
from .api import CompanyScopedMixin
from .auth import LoginEmailThrottle, LoginOriginCheck
from .emails import (
    EMAIL_MAX_LENGTH,
    EmailNormalizationError,
    canonical_email,
    canonical_email_or_none,
)
from .exceptions import DomainError
from .fields import MAX_ID, StrictFieldsMixin, StrictIntegerField, StrictQueryParamsMixin
from .models import (
    INVITABLE_ROLES,
    INVITATION_MAX_SENDS,
    AuditAction,
    Company,
    Invitation,
    InvitationLanguage,
    InvitationSend,
    Membership,
    Role,
    User,
)
from .permissions import require_company_role
from .tenancy import company_context, require_current_company_id
from .text import CONTROL_CATEGORIES, no_control_chars
from .throttling import CompanyReadThrottle, FirstRejectionThrottleMixin

logger = logging.getLogger("apps.core.invitations")

# Nombre del producto en los correos (provisional, ver CLAUDE.md).
PRODUCT_NAME = "OhadaERP"
# Ruta de la pantalla del frontend que acepta la invitación.
INVITATION_PATH = "/invitacion"
# Formato de token_urlsafe (43 caracteres para 32 bytes); se admite un margen.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{20,128}")

INVALID_INVITATION_MESSAGE = "El enlace de invitación no es válido o ha caducado."
INVALID_CREDENTIALS_MESSAGE = "La contraseña no es correcta o la cuenta no está activa."


class InvalidInvitation(DomainError):
    """Token desconocido, de otra empresa, caducado, revocado o ya usado: siempre el
    mismo mensaje y código (no permite distinguir los casos ni enumerar tokens)."""

    def __init__(self):
        super().__init__(INVALID_INVITATION_MESSAGE, code="invalid_invitation")


@sensitive_variables("token")
def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class InvalidEmail(DomainError):
    def __init__(self):
        super().__init__("El email no es válido.", code="invalid_email", field="email")


def normalize_email(email: str) -> str:
    """Forma canónica (``apps.core.emails.canonical_email``, la misma que ``UserManager``
    y el login) o ``InvalidEmail`` (400 con código ``invalid_email``)."""
    try:
        return canonical_email(email)
    except EmailNormalizationError:
        raise InvalidEmail() from None


def find_account(email: str) -> User | None:
    """Cuenta (identidad global) del email ya normalizado.

    Igualdad exacta con el email guardado (``UserManager`` guarda los emails en
    minúsculas). Solo si no la hay, se buscan cuentas antiguas guardadas sin normalizar
    (p. ej. con mayúsculas, creadas fuera de ``UserManager``): ``iexact`` solo propone
    candidatas y decide Python comparando las formas normalizadas, así que la
    intercalación de la base (que en ``UPPER()`` puede plegar ``ſ`` en ``S`` o ``ı`` en
    ``I``) nunca hace coincidir dos buzones distintos."""
    user = User.objects.filter(email=email).first()
    if user is not None:
        return user
    for candidate in User.objects.filter(email__iexact=email).order_by("pk"):
        if canonical_email_or_none(candidate.email) == email:
            return candidate
    return None


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


# ------------------------------------------------------------------------ consultas


def open_invitations():
    """Invitaciones abiertas (sin aceptar ni revocar) de la empresa activa, caducadas o no."""
    return Invitation.objects.filter(
        company_id=require_current_company_id(),
        accepted_at__isnull=True,
        revoked_at__isnull=True,
    )


def pending_invitations(now=None):
    """Abiertas y vigentes: las que se pueden aceptar y las que cuentan para el tope."""
    return open_invitations().filter(expires_at__gt=now or timezone.now())


def _is_active_member(email: str) -> bool:
    user = find_account(email)
    return (
        user is not None
        and Membership.objects.filter(
            company_id=require_current_company_id(), is_active=True, user_id=user.pk
        ).exists()
    )


# ---------------------------------------------------------------- servicios del admin


def _lock_company_and_check_admin(actor) -> Company:
    """Serializa las operaciones de invitación de la empresa (tope, una abierta por email)
    y vuelve a comprobar el rol del actor ya con el bloqueo."""
    company = Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    require_company_role(actor, (Role.ADMIN,))
    return company


def _ensure_not_member(email: str) -> None:
    if _is_active_member(email):
        raise DomainError(
            "Esa persona ya tiene acceso a esta empresa.", code="already_member", field="email"
        )


def _ensure_below_limit(now) -> None:
    if pending_invitations(now).count() >= settings.INVITATION_MAX_PENDING:
        raise DomainError(
            f"La empresa ya tiene {settings.INVITATION_MAX_PENDING} invitaciones pendientes. "
            "Revoca alguna o espera a que se acepten o caduquen.",
            code="invitation_limit",
        )


def _db_now():
    """Hora real de la base en este momento (``clock_timestamp()``), ya con la empresa
    bloqueada. No ``now()``: es la hora de inicio de la transacción, y una petición que
    esperaba el bloqueo vería «en el futuro» el ``created_at`` de un envío confirmado
    mientras tanto por una transacción que empezó después."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def _ensure_send_allowed(invitation: Invitation | None = None) -> None:
    """Topes de envío. Debe llamarse con la empresa bloqueada: así se ven todos los
    intentos registrados por peticiones anteriores, incluso si falló el correo."""
    now = _db_now()
    sends = InvitationSend.objects.filter(company_id=require_current_company_id())
    if invitation is not None:
        if invitation.send_count >= INVITATION_MAX_SENDS:
            raise DomainError(
                f"Se han realizado {INVITATION_MAX_SENDS} intentos de envío de esta invitación. "
                "Revócala y crea otra si hace falta.",
                code="invitation_send_limit",
            )
        last = sends.filter(invitation=invitation).aggregate(last=Max("created_at"))["last"]
        if last is not None and last > now - settings.INVITATION_RESEND_INTERVAL:
            raise DomainError(
                "Espera un minuto desde el último intento antes de reenviar la invitación.",
                code="invitation_resend_too_soon",
            )
    if (
        sends.filter(created_at__gt=now - timedelta(hours=24)).count()
        >= settings.INVITATION_DAILY_SEND_LIMIT
    ):
        raise DomainError(
            "La empresa ha alcanzado el límite de intentos de envío de invitaciones en las "
            "últimas 24 horas. Inténtalo más tarde.",
            code="company_send_limit",
        )


def _get_open_for_update(invitation_id: int) -> Invitation:
    if invitation_id > MAX_ID:
        raise Invitation.DoesNotExist
    invitation = open_invitations().select_for_update().filter(pk=invitation_id).first()
    if invitation is None:
        raise Invitation.DoesNotExist
    return invitation


@transaction.atomic
def create_invitation(*, actor, email: str, role: str, language: str = "es") -> Invitation:
    """Crea la invitación y programa el correo para después de confirmar."""
    company = _lock_company_and_check_admin(actor)
    if role not in INVITABLE_ROLES:
        raise DomainError(
            "Solo se puede invitar con el rol de contador, recursos humanos o consulta.",
            code="role_not_invitable",
            field="role",
        )
    if language not in InvitationLanguage.values:
        raise DomainError("Idioma no admitido.", code="invalid_language", field="language")
    email = normalize_email(email)
    _ensure_not_member(email)
    now = timezone.now()
    # Los emails de las invitaciones se guardan siempre normalizados: igualdad exacta.
    previous = open_invitations().select_for_update().filter(email=email).first()
    if previous is not None:
        if previous.expires_at > now:
            raise DomainError(
                "Ya hay una invitación pendiente para ese email. Puedes reenviarla.",
                code="invitation_pending",
                field="email",
            )
        # Caducada sin aceptar: se cierra para dejar sitio a la nueva (una abierta por email).
        previous.revoked_at = now
        previous.save(update_fields=["revoked_at"])
        audit.record(
            action=AuditAction.UPDATE,
            obj=previous,
            user=actor,
            changes={"revoked_at": [None, _iso(now)], "reason": "expired_replaced"},
        )
    _ensure_below_limit(now)
    _ensure_send_allowed()
    token = secrets.token_urlsafe(32)
    invitation = Invitation.objects.create(
        email=email,
        role=role,
        language=language,
        token_hash=hash_token(token),
        created_by=actor,
        created_at=now,
        expires_at=now + settings.INVITATION_TTL,
    )
    audit.record(
        action=AuditAction.CREATE,
        obj=invitation,
        user=actor,
        changes={
            "email": email,
            "role": role,
            "language": language,
            "expires_at": _iso(invitation.expires_at),
        },
    )
    InvitationSend.objects.create(invitation=invitation)
    send_invitation_on_commit(invitation, token, company)
    return invitation


@transaction.atomic
def resend_invitation(*, actor, invitation_id: int) -> Invitation:
    """Token y caducidad nuevos (el enlace anterior deja de valer) y nuevo correo."""
    company = _lock_company_and_check_admin(actor)
    invitation = _get_open_for_update(invitation_id)
    _ensure_not_member(invitation.email)
    now = timezone.now()
    if invitation.expires_at <= now:
        _ensure_below_limit(now)  # vuelve a contar como pendiente
    _ensure_send_allowed(invitation)
    token = secrets.token_urlsafe(32)
    old_expiry = invitation.expires_at
    invitation.token_hash = hash_token(token)
    invitation.expires_at = now + settings.INVITATION_TTL
    invitation.send_count += 1
    # La fecha acredita únicamente el envío del enlace vigente.
    invitation.last_sent_at = None
    invitation.save(update_fields=["token_hash", "expires_at", "send_count", "last_sent_at"])
    InvitationSend.objects.create(invitation=invitation)
    audit.record(
        action=AuditAction.UPDATE,
        obj=invitation,
        user=actor,
        changes={
            "expires_at": [_iso(old_expiry), _iso(invitation.expires_at)],
            "token_renewed": True,
            "send_count": [invitation.send_count - 1, invitation.send_count],
        },
    )
    send_invitation_on_commit(invitation, token, company)
    return invitation


@transaction.atomic
def revoke_invitation(*, actor, invitation_id: int) -> Invitation:
    _lock_company_and_check_admin(actor)
    invitation = _get_open_for_update(invitation_id)
    now = timezone.now()
    invitation.revoked_at = now
    invitation.save(update_fields=["revoked_at"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=invitation,
        user=actor,
        changes={"revoked_at": [None, _iso(now)]},
    )
    return invitation


def lock_invitations_of(user_id: int, email: str) -> list[Invitation]:
    """Invitaciones abiertas de la empresa activa creadas por ``user_id`` o dirigidas a
    ``email``, bloqueadas (``FOR UPDATE``). Para ``change_access``, con la empresa ya
    bloqueada y ANTES de bloquear la membresía (orden invitación → membresía)."""
    return list(
        open_invitations()
        .filter(Q(created_by_id=user_id) | Q(email=canonical_email_or_none(email) or email))
        .select_for_update()
        .order_by("pk")
    )


def revoke_for_access_change(*, actor, member: Membership, invitations, removed: bool) -> int:
    """Revoca (con auditoría) las invitaciones abiertas que creó ``member`` si pierde el
    rol de administrador o el acceso, y si pierde el acceso, también las dirigidas a su
    email (revisión de seguridad M2). ``invitations``: las de ``lock_invitations_of``."""
    now = timezone.now()
    email = canonical_email_or_none(member.user.email) or member.user.email
    revoked = 0
    for invitation in invitations:
        if invitation.created_by_id == member.user_id:
            reason = "creator_lost_admin"
        elif removed and invitation.email == email:
            reason = "invitee_access_removed"
        else:
            continue
        invitation.revoked_at = now
        invitation.save(update_fields=["revoked_at"])
        audit.record(
            action=AuditAction.UPDATE,
            obj=invitation,
            user=actor,
            changes={"revoked_at": [None, _iso(now)], "reason": reason},
        )
        revoked += 1
    return revoked


# ------------------------------------------------------------ servicios públicos


def _lock_active_company(company) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT is_active FROM core_company WHERE id = %s FOR SHARE", [company.pk])
        row = cursor.fetchone()
    if row is None or not row[0]:
        raise InvalidInvitation()


def _usable_company(company) -> Company:
    if company is None or not company.is_active:
        raise InvalidInvitation()
    return company


@sensitive_variables("token")
def _find_usable(token, *, lock: bool = False) -> Invitation:
    """Invitación abierta y vigente del token en la empresa activa (si no, el error
    genérico). Con ``lock``, ``FOR UPDATE``: una aceptación simultánea espera y, al
    reevaluar la fila ya aceptada, no la encuentra. Quien la creó debe seguir siendo
    administrador activo de la empresa (revisión M2); si no, el mismo error genérico."""
    if not isinstance(token, str) or not _TOKEN_RE.fullmatch(token):
        raise InvalidInvitation()
    queryset = pending_invitations().filter(token_hash=hash_token(token))
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    invitation = queryset.first()
    if invitation is None or not _creator_is_admin(invitation):
        raise InvalidInvitation()
    return invitation


def _creator_is_admin(invitation: Invitation) -> bool:
    return Membership.objects.filter(
        user_id=invitation.created_by_id,
        company_id=invitation.company_id,
        role=Role.ADMIN,
        is_active=True,
        user__is_active=True,
    ).exists()


@sensitive_variables("token")
def lookup_invitation(*, company, token) -> dict:
    """Datos para la pantalla de aceptación. El Host debe ser el de la empresa de la
    invitación: la búsqueda se hace con la RLS de la empresa del Host, así que un token
    de otra empresa no se encuentra."""
    company = _usable_company(company)
    with company_context(company):
        invitation = _find_usable(token)
        return {
            "company_name": company.name,
            "email": invitation.email,
            "role": invitation.role,
            "expires_at": invitation.expires_at,
            "account_exists": find_account(invitation.email) is not None,
        }


@sensitive_variables("token", "password")
def accept_invitation(
    *, company, token, password: str, full_name: str = "", account_exists: bool, request=None
) -> dict:
    """Acepta la invitación (un solo uso). ``account_exists`` es lo que vio la consulta
    previa de la vista (con la que aplicó el límite por cuenta): si ha cambiado, se pide
    reintentar en vez de comprobar una contraseña sin ese límite."""
    company = _usable_company(company)
    with transaction.atomic(), company_context(company):
        # La vista leyó la empresa antes de esta transacción: se vuelve a leer, bloqueada
        # (FOR SHARE, antes que la invitación, como las operaciones del admin), por si se
        # ha desactivado entre medias.
        _lock_active_company(company)
        invitation = _find_usable(token, lock=True)
        user = find_account(invitation.email)
        if (user is not None) != account_exists:
            raise DomainError(
                "La invitación ha cambiado mientras se procesaba. Vuelve a intentarlo.",
                code="invitation_retry",
            )
        now = timezone.now()
        if user is not None:
            # Mismo comprobador que el login (ModelBackend: contraseña y usuario activo).
            authenticated = authenticate(request, email=user.email, password=password)
            if authenticated is None or authenticated.pk != user.pk:
                raise DomainError(
                    INVALID_CREDENTIALS_MESSAGE, code="invalid_credentials", field="password"
                )
        else:
            full_name = full_name.strip()
            try:
                validate_password(password, user=User(email=invitation.email, full_name=full_name))
            except DjangoValidationError as exc:
                raise ValidationError({"password": list(exc.messages)}) from None
            with access_change("invitation", audited=True):
                user = User.objects.create_user(invitation.email, password, full_name=full_name)
            audit.record(
                action=AuditAction.CREATE,
                obj=user,
                user=user,
                changes={"email": user.email, "source": "invitation", "invitation": invitation.pk},
            )
        membership = (
            Membership.objects.select_for_update().filter(user=user, company_id=company.pk).first()
        )
        if membership is None:
            with access_change("invitation", actor=user, audited=True):
                membership = Membership.objects.create(
                    user=user, company_id=company.pk, role=invitation.role
                )
            audit.record(
                action=AuditAction.CREATE,
                obj=membership,
                user=user,
                changes={"role": invitation.role, "invitation": invitation.pk},
            )
        elif not membership.is_active:
            changes = {"is_active": [False, True], "invitation": invitation.pk}
            if membership.role != invitation.role:
                changes["role"] = [membership.role, invitation.role]
            # Acceso al dashboard (D-186): una membresía reactivada empieza SIN él, aunque
            # la fila lo conservara (p. ej. desactivada por el admin de Django o por SQL,
            # sin pasar por change_access); solo lo concede después un administrador.
            if membership.can_view_dashboard:
                changes["can_view_dashboard"] = [True, False]
            if membership.can_manage_payroll:
                changes["can_manage_payroll"] = [True, False]
            membership.is_active = True
            membership.role = invitation.role
            membership.can_view_dashboard = False
            membership.can_manage_payroll = False
            with access_change("invitation", actor=user, audited=True):
                membership.save(
                    update_fields=["is_active", "role", "can_view_dashboard", "can_manage_payroll"]
                )
            audit.record(action=AuditAction.UPDATE, obj=membership, user=user, changes=changes)
        # Ya activa (alguien la reactivó después de invitar): se conserva su rol, que
        # puede ser mayor que el de la invitación; la invitación queda usada.
        invitation.accepted_at = now
        invitation.accepted_by = user
        invitation.save(update_fields=["accepted_at", "accepted_by"])
        audit.record(
            action=AuditAction.UPDATE,
            obj=invitation,
            user=user,
            changes={"accepted_at": [None, _iso(now)], "accepted_by": user.pk},
        )
        return {"company_name": company.name, "email": user.email, "role": membership.role}


# ---------------------------------------------------------------------------- correo

_ROLE_LABELS = {
    "es": {Role.HR: "Recursos Humanos", Role.ACCOUNTANT: "Contador", Role.VIEWER: "Consulta"},
    "fr": {
        Role.HR: "Ressources humaines",
        Role.ACCOUNTANT: "Comptable",
        Role.VIEWER: "Consultation",
    },
    "en": {Role.HR: "Human Resources", Role.ACCOUNTANT: "Accountant", Role.VIEWER: "Read-only"},
}

_TEXTS = {
    "es": {
        "subject": "Invitación a {company} en {product}",
        "body": (
            "Hola:\n\n"
            "Te han invitado a acceder a {company} en {product} con el rol «{role}».\n\n"
            "Para aceptar la invitación, abre este enlace:\n{link}\n\n"
            "El enlace caduca en {hours} horas y solo se puede usar una vez.\n\n"
            "Si no esperabas esta invitación, ignora este mensaje: no se activará "
            "ningún acceso.\n"
        ),
    },
    "fr": {
        "subject": "Invitation à rejoindre {company} sur {product}",
        "body": (
            "Bonjour,\n\n"
            "Vous avez été invité(e) à accéder à {company} sur {product} avec le rôle "
            "« {role} ».\n\n"
            "Pour accepter l'invitation, ouvrez ce lien :\n{link}\n\n"
            "Le lien expire dans {hours} heures et ne peut être utilisé qu'une seule fois.\n\n"
            "Si vous n'attendiez pas cette invitation, ignorez ce message : aucun accès "
            "ne sera activé.\n"
        ),
    },
    "en": {
        "subject": "Invitation to {company} on {product}",
        "body": (
            "Hello,\n\n"
            "You have been invited to access {company} on {product} with the "
            "“{role}” role.\n\n"
            "To accept the invitation, open this link:\n{link}\n\n"
            "The link expires in {hours} hours and can only be used once.\n\n"
            "If you were not expecting this invitation, ignore this message: no access "
            "will be granted.\n"
        ),
    },
}


def _plain(value: str) -> str:
    """Una línea sin caracteres de control (el nombre de la empresa va en el asunto)."""
    cleaned = "".join(" " if unicodedata.category(ch) in CONTROL_CATEGORIES else ch for ch in value)
    return " ".join(cleaned.split())


@sensitive_variables("token", "link")
def company_link(
    subdomain: str, path: str, token: str | None = None, language: str | None = None
) -> str:
    """Enlace de un correo a una pantalla de la empresa. El token va en el fragmento. Con
    ``language`` añade ``&lang=<código>`` para que la página se abra en el idioma del correo
    (D-193); solo códigos admitidos."""
    host = f"{subdomain}.{settings.TENANT_BASE_DOMAIN}"
    if settings.INVITATION_LINK_PORT:
        host = f"{host}:{settings.INVITATION_LINK_PORT}"
    link = f"{settings.INVITATION_LINK_SCHEME}://{host}{path}"
    if token is None:
        return link
    link = f"{link}#token={token}"
    if language in InvitationLanguage.values:
        link = f"{link}&lang={language}"
    return link


@sensitive_variables("token")
def invitation_link(subdomain: str, token: str, language: str | None = None) -> str:
    return company_link(subdomain, INVITATION_PATH, token, language)


@sensitive_variables("token", "values")
def build_invitation_email(
    *, email: str, language: str, role: str, company_name: str, subdomain: str, token: str
) -> EmailMessage:
    texts = _TEXTS.get(language, _TEXTS["es"])
    values = {
        "company": _plain(company_name),
        "product": PRODUCT_NAME,
        "role": _ROLE_LABELS.get(language, _ROLE_LABELS["es"]).get(role, role),
        "link": invitation_link(subdomain, token, language),
        "hours": int(settings.INVITATION_TTL.total_seconds() // 3600),
    }
    return EmailMessage(
        subject=texts["subject"].format(**values),
        body=texts["body"].format(**values),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[email],
        headers={"Auto-Submitted": "auto-generated"},
    )


@sensitive_variables("token")
def send_invitation_on_commit(invitation: Invitation, token: str, company: Company) -> None:
    """Envía el correo DESPUÉS de confirmar (si la transacción se deshace, no se envía).
    El token solo vive en la memoria de este cierre."""
    data = {
        "email": invitation.email,
        "language": invitation.language,
        "role": invitation.role,
        "company_name": company.name,
        "subdomain": company.subdomain,
    }
    invitation_id = invitation.pk
    company_id = company.pk
    token_hash = invitation.token_hash

    @sensitive_variables("token")
    def deliver_invitation_email():
        _deliver(invitation_id, company_id, token_hash, token, data)

    transaction.on_commit(deliver_invitation_email, robust=True)


@sensitive_variables("token")
def _deliver(invitation_id: int, company_id: int, token_hash: str, token: str, data) -> None:
    """Si el envío falla, se registra (sin el token ni el email) y la invitación queda:
    el administrador puede reenviarla. ``last_sent_at`` solo se fija si se envió, y solo
    si la invitación sigue abierta con ese mismo token (no un reenvío posterior)."""
    try:
        sent = build_invitation_email(token=token, **data).send(fail_silently=False)
        if sent != 1:
            logger.warning(
                "Envío sin confirmar para la invitación %s de la empresa %s.",
                invitation_id,
                company_id,
            )
            return
    except Exception as exc:
        logger.warning(
            "No se pudo enviar la invitación %s de la empresa %s (%s).",
            invitation_id,
            company_id,
            type(exc).__name__,
        )
        return
    try:
        with company_context(company_id):
            Invitation.objects.filter(
                pk=invitation_id,
                token_hash=token_hash,
                accepted_at__isnull=True,
                revoked_at__isnull=True,
            ).update(last_sent_at=timezone.now())
    except Exception as exc:
        logger.warning(
            "Invitación %s de la empresa %s enviada, pero no se pudo registrar el envío (%s).",
            invitation_id,
            company_id,
            type(exc).__name__,
        )


# --------------------------------------------------------------------- serializers


class InvitationSerializer(serializers.ModelSerializer):
    invited_by = serializers.EmailField(source="created_by.email")

    class Meta:
        model = Invitation
        fields = (
            "id",
            "email",
            "role",
            "language",
            "created_at",
            "expires_at",
            "last_sent_at",
            "invited_by",
        )


class InvitationQuery(StrictQueryParamsMixin, serializers.Serializer):
    page = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)


class InvitationInput(StrictFieldsMixin, serializers.Serializer):
    email = serializers.EmailField(max_length=EMAIL_MAX_LENGTH, validators=[no_control_chars])
    role = serializers.ChoiceField(choices=[(r.value, r.label) for r in INVITABLE_ROLES])
    language = serializers.ChoiceField(
        choices=InvitationLanguage.choices, required=False, default="es"
    )


class EmptyInput(StrictFieldsMixin, serializers.Serializer):
    pass


class TokenInput(StrictFieldsMixin, serializers.Serializer):
    token = serializers.CharField(max_length=200, trim_whitespace=False)


class AcceptInput(TokenInput):
    password = serializers.CharField(max_length=1024, trim_whitespace=False)
    full_name = serializers.CharField(
        max_length=200, required=False, allow_blank=True, validators=[no_control_chars]
    )


# --------------------------------------------------------------------------- límites


class InvitationAccountThrottle(LoginEmailThrottle):
    """Límite por cuenta del login (mismo contador) para la aceptación con una cuenta
    existente: probar contraseñas por aquí cuenta igual que en el login."""

    def __init__(self, email: str):
        super().__init__()
        self.email = email

    def get_cache_key(self, request, view):
        return self.key_for_email(self.email)


def _write_throttle():
    return CompanyReadThrottle("invitation_write", "INVITATION_WRITE_THROTTLE_RATE")


# ---------------------------------------------------------------------------- vistas


class InvitationListView(FirstRejectionThrottleMixin, CompanyScopedMixin, generics.ListAPIView):
    """GET: pendientes y vigentes (paginado). POST: invitar ``{email, role, language?}``."""

    action_roles = {"get": (Role.ADMIN,), "post": (Role.ADMIN,)}
    serializer_class = InvitationSerializer

    def get_throttles(self):
        if self.request.method == "POST":
            return [_write_throttle()]
        return []

    def get_queryset(self):
        InvitationQuery(data=self.request.query_params).is_valid(raise_exception=True)
        return pending_invitations().select_related("created_by").order_by("email", "pk")

    def post(self, request):
        data = InvitationInput(data=request.data)
        data.is_valid(raise_exception=True)
        invitation = create_invitation(actor=request.user, **data.validated_data)
        return Response(InvitationSerializer(invitation).data, status=status.HTTP_201_CREATED)


class InvitationDetailView(FirstRejectionThrottleMixin, CompanyScopedMixin, APIView):
    """DELETE: revoca una invitación abierta (204)."""

    action_roles = {"delete": (Role.ADMIN,)}

    def get_throttles(self):
        return [_write_throttle()]

    def delete(self, request, pk):
        revoke_invitation(actor=request.user, invitation_id=pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class InvitationResendView(FirstRejectionThrottleMixin, CompanyScopedMixin, APIView):
    """POST ``{}``: token y caducidad nuevos y nuevo correo."""

    action_roles = {"post": (Role.ADMIN,)}

    def get_throttles(self):
        return [_write_throttle()]

    def post(self, request, pk):
        EmptyInput(data=request.data).is_valid(raise_exception=True)
        invitation = resend_invitation(actor=request.user, invitation_id=pk)
        return Response(InvitationSerializer(invitation).data)


@method_decorator(sensitive_post_parameters("token", "password"), name="dispatch")
class PublicCompanyView(FirstRejectionThrottleMixin, APIView):
    """Sin sesión, en el subdominio de la empresa. Fuera de ``ATOMIC_REQUESTS``: los
    contadores de los límites se guardan en autocommit y no se deshacen cuando la
    petición falla (token erróneo, contraseña errónea), así que no se pueden probar
    tokens ni contraseñas sin límite. El trabajo va en su propia transacción."""

    authentication_classes: list = []
    permission_classes = [LoginOriginCheck]
    throttle_classes = [ScopedRateThrottle]

    @classmethod
    def as_view(cls, **initkwargs):
        return transaction.non_atomic_requests(super().as_view(**initkwargs))

    def handle_exception(self, exc):
        # El manejador marca para deshacer el bloque atómico más interno: aquí no hay
        # transacción de la petición y marcaría la de quien llama (en las pruebas, la de
        # la prueba). Mismo patrón que apps.accounting.report_views.
        with transaction.atomic():
            return super().handle_exception(exc)

    def company(self):
        from .subdomains import company_for_request

        return company_for_request(self.request)


class InvitationLookupView(PublicCompanyView):
    """POST ``{token}`` → ``{company_name, email, role, expires_at, account_exists}``."""

    throttle_scope = "invitation_lookup"

    @sensitive_variables("data")
    def post(self, request):
        data = TokenInput(data=request.data)
        data.is_valid(raise_exception=True)
        result = lookup_invitation(company=self.company(), token=data.validated_data["token"])
        result["expires_at"] = serializers.DateTimeField().to_representation(result["expires_at"])
        return Response(result)


class InvitationAcceptView(PublicCompanyView):
    """POST ``{token, password, full_name?}`` → ``{company_name, email, role}``.

    Comparte con el login el límite por IP (``login``) y, si la cuenta existe, el límite
    por cuenta (``login_email``)."""

    throttle_scope = "login"

    @sensitive_variables("data", "values")
    def post(self, request):
        data = AcceptInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        company = self.company()
        info = lookup_invitation(company=company, token=values["token"])
        if info["account_exists"]:
            throttle = InvitationAccountThrottle(info["email"])
            if not throttle.allow_request(request, self):
                self.throttled(request, throttle.wait())
        result = accept_invitation(
            company=company,
            token=values["token"],
            password=values["password"],
            full_name=values.get("full_name", ""),
            account_exists=info["account_exists"],
            request=request,
        )
        return Response(result)
