"""Contraseña olvidada y cambio de contraseña (D-266).

Recuperación, sin sesión y en el subdominio de la empresa:
1. ``forgot``: quien la olvidó escribe su email. La respuesta es SIEMPRE la misma (202),
   exista o no la cuenta y tenga o no acceso a la empresa, y el correo sale en segundo
   plano: la espera al servidor de correo no delata a las cuentas que existen.
   Solo recibe el enlace una cuenta activa con acceso activo a la empresa del Host.
2. ``reset``: con el enlace y la contraseña nueva. No inicia sesión: después se entra por
   el login, que sigue pidiendo la verificación en dos pasos si está activada.

El enlace es un valor firmado con la ``SECRET_KEY`` (no se guarda nada en la base): lleva la
membresía y una huella de la contraseña vigente, así que caduca en ``PASSWORD_RESET_TTL`` y
deja de valer en cuanto la contraseña cambia, por este enlace o por cualquier otra vía. Va
en el fragmento de la dirección, que el navegador no envía al servidor ni en ``Referer``.

Cambio con sesión (``change``): exige la contraseña actual y conserva solo esta sesión.

La identidad es global: la contraseña nueva vale en todas las empresas de la persona. Todo
cambio cierra las demás sesiones, deja de confiar en los dispositivos recordados, queda en
la auditoría de la empresa del Host (sin la contraseña) y avisa por correo.

Orden de bloqueos: membresía y después usuario, como el login.
"""

from __future__ import annotations

import logging
import threading

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import audit, two_factor
from .access_log import access_change
from .api import NO_ACCESS_MESSAGE, CompanyScopedMixin
from .auth import (
    LoginEmailThrottle,
    LoginSerializer,
    lock_login_access,
    revoke_all_tokens,
    set_refresh_cookie,
)
from .emails import EMAIL_MAX_LENGTH, canonical_email_or_none
from .exceptions import DomainError
from .fields import StrictFieldsMixin
from .invitations import PRODUCT_NAME, PublicCompanyView, company_link, find_account
from .models import AuditAction, InvitationLanguage, Membership, Role, User
from .tenancy import company_context
from .text import no_control_chars
from .throttling import CompanyReadThrottle

logger = logging.getLogger("apps.core.password_reset")

# Ruta de la pantalla del frontend que pide la contraseña nueva.
RESET_PATH = "/nueva-contrasena"
_SALT = "apps.core.password_reset"


class InvalidResetLink(DomainError):
    """Enlace manipulado, caducado, ya usado, de otra empresa o de alguien que ya no tiene
    acceso: siempre el mismo mensaje y código."""

    def __init__(self):
        super().__init__("El enlace no es válido o ha caducado.", code="invalid_reset_link")


# ---------------------------------------------------------------------------- enlace


def _fingerprint(user) -> str:
    """Cambia con la contraseña y con el email: así el enlace es de un solo uso."""
    return salted_hmac(_SALT, f"{user.password}\n{user.email}", algorithm="sha256").hexdigest()[:32]


def make_token(membership) -> str:
    return signing.dumps({"m": membership.pk, "f": _fingerprint(membership.user)}, salt=_SALT)


@sensitive_variables("token")
def read_token(token: str, company) -> Membership:
    """Membresía del enlace, o ``InvalidResetLink``."""
    try:
        payload = signing.loads(token, salt=_SALT, max_age=settings.PASSWORD_RESET_TTL)
    except signing.BadSignature:
        raise InvalidResetLink() from None
    if company is None or not company.is_active:
        raise InvalidResetLink()
    membership = (
        Membership.objects.select_related("user", "company")
        .filter(pk=payload["m"], company_id=company.pk, is_active=True, user__is_active=True)
        .first()
    )
    if membership is None or not constant_time_compare(payload["f"], _fingerprint(membership.user)):
        raise InvalidResetLink()
    return membership


# ---------------------------------------------------------------------------- correo

_RESET_TEXTS = {
    "es": {
        "subject": "Crea una contraseña nueva en {product}",
        "body": (
            "Hola:\n\n"
            "Hemos recibido una petición para cambiar tu contraseña de {product}.\n\n"
            "Para crear una nueva, abre este enlace:\n{link}\n\n"
            "El enlace caduca en {minutes} minutos y solo se puede usar una vez.\n\n"
            "Si no lo has pedido tú, ignora este mensaje: tu contraseña no cambia.\n"
        ),
    },
    "fr": {
        "subject": "Créez un nouveau mot de passe sur {product}",
        "body": (
            "Bonjour,\n\n"
            "Nous avons reçu une demande de changement de votre mot de passe {product}.\n\n"
            "Pour en créer un nouveau, ouvrez ce lien :\n{link}\n\n"
            "Le lien expire dans {minutes} minutes et ne peut être utilisé qu'une seule fois.\n\n"
            "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message : votre mot "
            "de passe ne change pas.\n"
        ),
    },
    "en": {
        "subject": "Create a new password for {product}",
        "body": (
            "Hello,\n\n"
            "We received a request to change your {product} password.\n\n"
            "To create a new one, open this link:\n{link}\n\n"
            "The link expires in {minutes} minutes and can only be used once.\n\n"
            "If you did not request this, ignore this message: your password stays the same.\n"
        ),
    },
}

_CHANGED_TEXTS = {
    "es": {
        "subject": "Tu contraseña de {product} ha cambiado",
        "body": (
            "Hola:\n\n"
            "La contraseña de tu cuenta de {product} acaba de cambiar y se han cerrado las "
            "demás sesiones.\n\n"
            "Si has sido tú, no tienes que hacer nada.\n\n"
            "Si no has sido tú, crea una contraseña nueva ahora mismo desde «¿Olvidaste tu "
            "contraseña?» y avisa al administrador de tu empresa:\n{link}\n"
        ),
    },
    "fr": {
        "subject": "Votre mot de passe {product} a été modifié",
        "body": (
            "Bonjour,\n\n"
            "Le mot de passe de votre compte {product} vient d'être modifié et les autres "
            "sessions ont été fermées.\n\n"
            "Si c'est bien vous, vous n'avez rien à faire.\n\n"
            "Si ce n'est pas vous, créez immédiatement un nouveau mot de passe avec « Mot de "
            "passe oublié ? » et prévenez l'administrateur de votre entreprise :\n{link}\n"
        ),
    },
    "en": {
        "subject": "Your {product} password has changed",
        "body": (
            "Hello,\n\n"
            "The password of your {product} account has just changed and all other sessions "
            "were closed.\n\n"
            "If this was you, there is nothing else to do.\n\n"
            "If it was not you, create a new password right now with “Forgot your password?” "
            "and tell your company administrator:\n{link}\n"
        ),
    },
}


@sensitive_variables("link", "values")
def _email(texts: dict, *, language: str, to: str, link: str) -> EmailMessage:
    chosen = texts.get(language, texts["es"])
    values = {
        "product": PRODUCT_NAME,
        "link": link,
        "minutes": int(settings.PASSWORD_RESET_TTL.total_seconds() // 60),
    }
    return EmailMessage(
        subject=chosen["subject"].format(**values),
        body=chosen["body"].format(**values),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[to],
        headers={"Auto-Submitted": "auto-generated"},
    )


def _send(message: EmailMessage, user_id: int) -> None:
    try:
        message.send()
    except Exception as exc:
        # Sin el mensaje del error: puede llevar el destinatario.
        logger.error(
            "No se pudo enviar el correo de contraseña al usuario %s (%s).",
            user_id,
            type(exc).__name__,
        )


def send_in_background(message: EmailMessage, user_id: int) -> None:
    """Sin esperar al servidor de correo: ni retrasa la respuesta ni delata, por lo que
    tarda, si la cuenta existe. El hilo no usa la base de datos."""
    if settings.EMAIL_IN_BACKGROUND:
        threading.Thread(target=_send, args=(message, user_id), name="password-email").start()
    else:
        _send(message, user_id)


# ------------------------------------------------------------------------- servicios


@sensitive_variables("link", "email", "normalized")
def request_reset(*, company, email: str, language: str) -> None:
    """Envía el enlace si procede. No dice si lo ha enviado."""
    normalized = canonical_email_or_none(email)
    user = find_account(normalized) if normalized else None
    if company is None or not company.is_active or user is None or not user.is_active:
        return
    if not user.has_usable_password():
        return
    membership = (
        Membership.objects.select_related("user", "company")
        .filter(user=user, company_id=company.pk, is_active=True)
        .first()
    )
    if membership is None:
        return
    link = company_link(company.subdomain, RESET_PATH, make_token(membership), language)
    send_in_background(_email(_RESET_TEXTS, language=language, to=user.email, link=link), user.pk)


@sensitive_variables("password")
def _validate(password: str, user) -> None:
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise ValidationError({"password": list(exc.messages)}) from None


@sensitive_variables("password")
def _set_password(user, password: str, *, membership, event: str, language: str) -> None:
    """Guarda la contraseña (con la membresía y el usuario ya bloqueados), cierra todas las
    sesiones, lo audita y avisa a la persona."""
    user.set_password(password)
    with access_change("app", actor=user, audited=membership.company):
        user.save(update_fields=["password"])
    revoke_all_tokens(user.pk)
    two_factor.forget_all_devices(user.pk)
    audit.record(
        user=user,
        obj=membership,
        action=AuditAction.UPDATE,
        changes={"password": event, "user": user.pk},
    )
    link = company_link(membership.company.subdomain, "/")
    message = _email(_CHANGED_TEXTS, language=language, to=user.email, link=link)
    transaction.on_commit(lambda: send_in_background(message, user.pk))


@sensitive_variables("token", "password")
def reset_password(*, company, token: str, password: str, language: str) -> None:
    membership = read_token(token, company)
    with transaction.atomic(), company_context(company):
        if not lock_login_access(membership.user_id, company, exclusive=True):
            raise InvalidResetLink()
        user = User.objects.select_for_update().get(pk=membership.user_id)
        # Otra petición con el mismo enlace pudo llegar antes: se comprueba ya bloqueado.
        membership = read_token(token, company)
        _validate(password, user)
        _set_password(user, password, membership=membership, event="reset", language=language)


# --------------------------------------------------------------------------- entradas


class ForgotInput(StrictFieldsMixin, serializers.Serializer):
    email = serializers.EmailField(max_length=EMAIL_MAX_LENGTH, validators=[no_control_chars])
    language = serializers.ChoiceField(choices=InvitationLanguage.choices, default="es")


class NewPasswordInput(StrictFieldsMixin, serializers.Serializer):
    password = serializers.CharField(max_length=1024, trim_whitespace=False)
    language = serializers.ChoiceField(choices=InvitationLanguage.choices, default="es")


class ResetInput(NewPasswordInput):
    token = serializers.CharField(max_length=500, trim_whitespace=False)


class ChangeInput(NewPasswordInput):
    current_password = serializers.CharField(max_length=1024, trim_whitespace=False)


# ----------------------------------------------------------------------------- vistas


class ForgotEmailThrottle(LoginEmailThrottle):
    """Correos por cuenta y empresa del Host. Cuenta igual para los emails que no existen.

    Con la empresa en la clave, nadie puede gastar el cupo de otra persona desde una
    dirección en la que no recibiría ningún enlace."""

    scope = "password_forgot_email"

    def get_cache_key(self, request, view):
        key = super().get_cache_key(request, view)
        company = view.company()
        return key and f"{key}:{company.pk if company is not None else 0}"


class PasswordForgotView(PublicCompanyView):
    """POST ``{email, language?}`` → 202 siempre."""

    throttle_classes = [ScopedRateThrottle, ForgotEmailThrottle]
    throttle_scope = "password_forgot"

    def post(self, request):
        data = ForgotInput(data=request.data)
        data.is_valid(raise_exception=True)
        request_reset(company=self.company(), **data.validated_data)
        return Response(status=status.HTTP_202_ACCEPTED)


class PasswordResetView(PublicCompanyView):
    """POST ``{token, password, language?}`` → 204."""

    throttle_scope = "password_reset"

    @sensitive_variables("data")
    def post(self, request):
        data = ResetInput(data=request.data)
        data.is_valid(raise_exception=True)
        reset_password(company=self.company(), **data.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)


@method_decorator(sensitive_post_parameters("current_password", "password"), name="dispatch")
class PasswordChangeView(CompanyScopedMixin, APIView):
    """POST ``{current_password, password, language?}`` → ``{access}`` y cookie nuevos: esta
    sesión continúa y las demás se cierran."""

    action_roles = {"post": Role.values}

    @sensitive_variables("data")
    def post(self, request):
        data = ChangeInput(data=request.data)
        data.is_valid(raise_exception=True)
        data = data.validated_data
        membership = request.membership
        # Una baja simultánea puede haber retirado el acceso mientras se esperaba el bloqueo.
        if not lock_login_access(request.user.pk, membership.company, exclusive=True):
            raise PermissionDenied(NO_ACCESS_MESSAGE)
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if not user.is_active:
            raise PermissionDenied(NO_ACCESS_MESSAGE)
        # El límite, con el usuario ya bloqueado: las peticiones en paralelo cuentan una a una.
        throttle = CompanyReadThrottle("password_change", "PASSWORD_CHANGE_THROTTLE_RATE")
        if not throttle.allow_request(request, self):
            self.throttled(request, throttle.wait())
        if not user.check_password(data["current_password"]):
            # Se devuelve, no se lanza: así se confirma el contador de intentos.
            return Response(
                {"detail": "La contraseña no es correcta.", "code": "invalid_password"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if data["password"] == data["current_password"]:
            raise DomainError(
                "La contraseña nueva debe ser distinta de la actual.",
                code="same_password",
                field="password",
            )
        _validate(data["password"], user)
        _set_password(
            user,
            data["password"],
            membership=membership,
            event="changed",
            language=data["language"],
        )
        refresh = LoginSerializer.get_token(user, membership.company)
        response = Response({"access": str(refresh.access_token)})
        set_refresh_cookie(response, str(refresh))
        return response
