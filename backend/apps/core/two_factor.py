"""Verificación en dos pasos (2FA) con una app de códigos (TOTP, RFC 6238). D-253 a D-256.

Se guarda POR EMPRESA (una ``TwoFactor`` por membresía), no por usuario: cada dirección es
una zona aislada (D-111). Así, el administrador que la reinicia en su empresa no debilita
el acceso de esa persona en otra. Quien trabaja en dos empresas tiene dos entradas en su app.

- Obligatoria para administradores, contadores, Recursos Humanos y delegados de nóminas; el
  plazo de 7 días empieza en su primer inicio de sesión sin tenerla. Vencido el plazo, la
  API solo les deja configurarla (``apps.core.api.CompanyScopedMixin``).
- El secreto se guarda cifrado (``TWO_FACTOR_ENCRYPTION_KEYS``); los códigos de recuperación
  y los dispositivos de confianza, solo como huella.
- Cada código vale una vez (``last_used_step``). Tras ``MAX_FAILURES`` fallos seguidos se
  bloquean los códigos de la app, cada vez más tiempo (``LOCK_TIMES``), y queda en la
  auditoría: quien llega ahí ya tenía la contraseña o una sesión. Los de recuperación
  (80 bits, imposibles de adivinar) ni cuentan ni se bloquean: así el titular siempre puede
  entrar aunque otra persona provoque el bloqueo.

Las funciones que comprueban códigos devuelven False en lugar de lanzar: el contador de
fallos debe confirmarse con la petición (``ATOMIC_REQUESTS``).
"""

import base64
import hashlib
import hmac
import secrets
import struct
from datetime import timedelta
from urllib.parse import quote, urlencode

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework.exceptions import Throttled
from rest_framework_simplejwt.utils import get_md5_hash_password

from . import audit
from .exceptions import DomainError
from .models import AuditAction, Membership, RecoveryCode, Role, TrustedDevice, TwoFactor

ISSUER = "OhadaERP"
PERIOD = 30
DIGITS = 6
# Pasos de 30 s admitidos a cada lado del actual (reloj del móvil algo desajustado).
WINDOW = 1
GRACE = timedelta(days=7)
DEVICE_LIFETIME = timedelta(days=30)
CHALLENGE_LIFETIME = timedelta(minutes=5)
MAX_FAILURES = 5
# Primer bloqueo, segundo y siguientes sin ningún acierto entre medias.
LOCK_TIMES = (timedelta(minutes=15), timedelta(hours=1), timedelta(hours=24))
RECOVERY_CODES = 10
REQUIRED_ROLES = (Role.ADMIN, Role.ACCOUNTANT, Role.HR)
INVALID_CODE = {"detail": "El código no es válido o ya se ha usado.", "code": "invalid_code"}
NOT_ENABLED = {
    "detail": "No tienes activada la verificación en dos pasos.",
    "code": "two_factor_not_enabled",
}
_CHALLENGE_SALT = "apps.core.two_factor.challenge"


# ------------------------------------------------------------------ TOTP y cifrado


def _now():
    """Hora actual (punto único para simular el reloj en las pruebas)."""
    return timezone.now()


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def current_step() -> int:
    return int(_now().timestamp()) // PERIOD


def matching_step(secret: str, code: str) -> int | None:
    """Paso de tiempo al que corresponde ``code``, o None."""
    now = current_step()
    found = None
    for step in range(now - WINDOW, now + WINDOW + 1):
        if constant_time_compare(totp(secret, step), code):
            found = step
    return found


def _fernet() -> MultiFernet:
    return MultiFernet([Fernet(key) for key in settings.TWO_FACTOR_ENCRYPTION_KEYS])


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(stored: str) -> str:
    try:
        return _fernet().decrypt(stored.encode()).decode()
    except InvalidToken:
        # Falta la clave con la que se cifró: error de configuración, nunca «código válido».
        raise RuntimeError("TWO_FACTOR_ENCRYPTION_KEYS no descifra un secreto de 2FA.") from None


def provisioning_uri(secret: str, membership) -> str:
    label = quote(f"{ISSUER} {membership.company.name}:{membership.user.email}")
    query = urlencode({"secret": secret, "issuer": f"{ISSUER} {membership.company.name}"})
    return f"otpauth://totp/{label}?{query.replace('+', '%20')}"


def qr_matrix(text: str) -> list[str]:
    """Código QR como filas de «0» y «1»; lo dibuja la interfaz, sin servicios externos."""
    from reportlab.graphics.barcode import qrencoder

    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(text)
    code.make()
    size = range(code.getModuleCount())
    return ["".join("1" if code.isDark(r, c) else "0" for c in size) for r in size]


def rotate_keys() -> int:
    """Vuelve a cifrar todo con la primera clave, para poder retirar las demás."""
    keys, count = _fernet(), 0
    for pk in TwoFactor.objects.order_by("pk").values_list("pk", flat=True):
        with transaction.atomic():
            row = TwoFactor.objects.select_for_update().filter(pk=pk).first()
            if row is None:
                continue
            for field in ("secret", "pending_secret"):
                if stored := getattr(row, field):
                    decrypt(stored)  # error claro si falta la clave con la que se cifró
                    setattr(row, field, keys.rotate(stored.encode()).decode())
            row.save(update_fields=["secret", "pending_secret"])
            count += 1
    return count


# ------------------------------------------------------------------ estado


def configured(membership) -> TwoFactor | None:
    """La 2FA activa de la membresía (None si no la tiene o está a medio configurar)."""
    row = getattr(membership, "two_factor", None)
    return row if row is not None and row.confirmed_at is not None else None


def is_required(membership) -> bool:
    return membership.role in REQUIRED_ROLES or membership.can_manage_payroll


def setup_required(membership) -> bool:
    """Plazo vencido: solo puede configurarla."""
    due = membership.two_factor_due_at
    return (
        is_required(membership)
        and configured(membership) is None
        and due is not None
        and due <= _now()
    )


def summary(membership) -> dict:
    enabled = configured(membership) is not None
    required = is_required(membership)
    due = membership.two_factor_due_at if required and not enabled else None
    return {
        "enabled": enabled,
        "required": required,
        "deadline": due.isoformat() if due else None,
        "setup_required": setup_required(membership),
    }


def details(membership) -> dict:
    row = configured(membership)
    return {
        **summary(membership),
        "recovery_codes_left": row.recovery_codes.filter(used_at=None).count() if row else 0,
        "trusted_devices": row.devices.filter(expires_at__gt=_now()).count() if row else 0,
    }


def start_grace(membership) -> None:
    """Primer inicio de sesión sin 2FA de quien debe tenerla: empieza el plazo."""
    if (
        membership.two_factor_due_at is None
        and is_required(membership)
        and configured(membership) is None
    ):
        membership.two_factor_due_at = _now() + GRACE
        membership.save(update_fields=["two_factor_due_at"])


# ------------------------------------------------------------------ comprobación


def _digest(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _clean(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isascii() and ch.isalnum())


def _is_app_code(cleaned: str) -> bool:
    return len(cleaned) == DIGITS and cleaned.isdigit()


def lock_seconds(row: TwoFactor, code: str) -> int:
    """Segundos que faltan para poder probar ``code`` (0 si se puede)."""
    if row.locked_until is None or not _is_app_code(_clean(code)):
        return 0
    return max(0, int((row.locked_until - _now()).total_seconds()) + 1)


def check_code(row: TwoFactor, code: str, *, user) -> bool:
    """Comprueba un código de la app o de recuperación y lo gasta. ``row`` debe estar
    bloqueada (``FOR UPDATE``): dos peticiones no pueden usar el mismo código. Un fallo
    devuelve False (y cuenta, si es de la app). No comprueba el bloqueo por fallos:
    ``lock_seconds``."""
    code = _clean(code)
    if _is_app_code(code):
        step = matching_step(decrypt(row.secret), code)
        if step is not None and (row.last_used_step is None or step > row.last_used_step):
            row.last_used_step = step
            _clear_failures(row)
            return True
        _count_failure(row, user)
        return False
    used = row.recovery_codes.filter(code_hash=_digest(code), used_at=None).update(used_at=_now())
    if used:
        audit.record(
            user=user,
            obj=row.membership,
            action=AuditAction.UPDATE,
            changes={
                "two_factor": "recovery_code_used",
                "left": row.recovery_codes.filter(used_at=None).count(),
            },
        )
        _clear_failures(row)
    return bool(used)


def _clear_failures(row: TwoFactor) -> None:
    row.failures, row.lockouts, row.locked_until = 0, 0, None
    row.save(update_fields=["last_used_step", "failures", "lockouts", "locked_until"])


def _count_failure(row: TwoFactor, user) -> None:
    row.failures += 1
    if row.failures >= MAX_FAILURES:
        time = LOCK_TIMES[min(row.lockouts, len(LOCK_TIMES) - 1)]
        row.failures, row.locked_until = 0, _now() + time
        row.lockouts = min(row.lockouts + 1, len(LOCK_TIMES))
        _record(row.membership, user, "locked", minutes=int(time.total_seconds() // 60))
    row.save(update_fields=["failures", "lockouts", "locked_until"])


def locked_row(membership) -> TwoFactor | None:
    """La 2FA activa, bloqueada hasta el final de la transacción."""
    return (
        TwoFactor.objects.select_for_update()
        .filter(membership=membership, confirmed_at__isnull=False)
        .first()
    )


def require_code(membership, code: str, *, user) -> tuple[TwoFactor | None, dict | None]:
    """``(fila bloqueada, None)`` o ``(None, cuerpo del error)``. El error se devuelve, no se
    lanza, y quien llama debe responder con él sin deshacer la transacción: así se confirma
    el contador de fallos."""
    row = locked_row(membership)
    if row is None:
        return None, NOT_ENABLED
    if wait := lock_seconds(row, code):
        raise Throttled(wait=wait)
    if not check_code(row, code, user=user):
        return None, INVALID_CODE
    return row, None


# ------------------------------------------------------------------ inicio de sesión


def make_challenge(membership, user) -> str:
    """Prueba firmada de que la contraseña ya se comprobó, para el segundo paso."""
    payload = {"m": membership.pk, "p": get_md5_hash_password(user.password)}
    return signing.dumps(payload, salt=_CHALLENGE_SALT)


def read_challenge(raw: str, company) -> Membership | None:
    """Membresía del desafío si es de esta empresa, sigue activa y la contraseña no ha
    cambiado; si no, None."""
    try:
        payload = signing.loads(raw, salt=_CHALLENGE_SALT, max_age=CHALLENGE_LIFETIME)
    except signing.BadSignature:
        return None
    if company is None or not company.is_active:
        return None
    membership = (
        Membership.objects.select_related("user", "company")
        .filter(pk=payload["m"], company_id=company.pk, is_active=True, user__is_active=True)
        .first()
    )
    if membership is None or payload["p"] != get_md5_hash_password(membership.user.password):
        return None
    return membership


def device_cookie_name(membership) -> str:
    """Una cookie por membresía: dos personas que comparten navegador no se pisan."""
    return f"{settings.TWO_FACTOR_DEVICE_COOKIE_NAME}_{membership.pk}"


def _device_hash(token: str, user) -> str:
    # Con la contraseña en la huella: cambiarla deja de confiar en todos los dispositivos.
    return _digest(token, user.password)


def is_trusted(request, membership, user) -> bool:
    token = request.COOKIES.get(device_cookie_name(membership))
    row = configured(membership)
    if not token or row is None:
        return False
    return row.devices.filter(token_hash=_device_hash(token, user), expires_at__gt=_now()).exists()


def trust_device(response, row: TwoFactor, membership) -> None:
    """Recuerda este navegador 30 días (sin prorrogarlos al volver a entrar)."""
    now = _now()
    row.devices.filter(expires_at__lte=now).delete()
    token = secrets.token_urlsafe(32)
    TrustedDevice.objects.create(
        two_factor=row,
        token_hash=_device_hash(token, membership.user),
        expires_at=now + DEVICE_LIFETIME,
    )
    response.set_cookie(
        device_cookie_name(membership),
        token,
        max_age=int(DEVICE_LIFETIME.total_seconds()),
        path="/",
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite="Strict",
    )


def forget_all_devices(user_id) -> None:
    """«Cerrar todas las sesiones»: ningún navegador queda recordado, en ninguna empresa."""
    TrustedDevice.objects.filter(two_factor__membership__user_id=user_id).delete()


def forget_devices(membership) -> None:
    TrustedDevice.objects.filter(two_factor__membership=membership).delete()


# ------------------------------------------------------------------ gestión


def _record(membership, actor, event: str, **extra) -> None:
    audit.record(
        user=actor,
        obj=membership,
        action=AuditAction.UPDATE,
        changes={"two_factor": event, "user": membership.user_id, **extra},
    )


def begin_setup(membership, *, verified: bool) -> dict:
    """Secreto nuevo, pendiente de confirmar. La configuración vigente sigue valiendo.

    ``verified``: en esta petición se ha comprobado un código vigente. Sin él, no se toca
    una 2FA que otra petición acabe de activar."""
    if locked_row(membership) is not None and not verified:
        raise DomainError("Empieza de nuevo la configuración.", code="two_factor_no_setup")
    secret = new_secret()
    TwoFactor.objects.update_or_create(
        membership=membership, defaults={"pending_secret": encrypt(secret)}
    )
    uri = provisioning_uri(secret, membership)
    return {"secret": secret, "uri": uri, "qr": qr_matrix(uri)}


def _new_recovery_codes(row: TwoFactor) -> list[str]:
    row.recovery_codes.all().delete()
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = base64.b32encode(secrets.token_bytes(10)).decode()  # 80 bits, 16 caracteres
        codes.append("-".join(raw[i : i + 4] for i in range(0, 16, 4)))
    RecoveryCode.objects.bulk_create(
        RecoveryCode(two_factor=row, code_hash=_digest(_clean(code))) for code in codes
    )
    return codes


def confirm_setup(membership, code: str) -> list[str] | None:
    """Activa el secreto pendiente si ``code`` es suyo. Devuelve los códigos de
    recuperación, que solo se muestran esta vez, o None si el código no vale."""
    row = TwoFactor.objects.select_for_update().filter(membership=membership).first()
    if row is None or not row.pending_secret:
        raise DomainError("Empieza de nuevo la configuración.", code="two_factor_no_setup")
    step = matching_step(decrypt(row.pending_secret), _clean(code))
    if step is None:
        return None
    changed = row.confirmed_at is not None
    row.secret, row.pending_secret = row.pending_secret, ""
    row.confirmed_at, row.last_used_step = _now(), step
    row.failures, row.lockouts, row.locked_until = 0, 0, None
    row.save()
    row.devices.all().delete()
    codes = _new_recovery_codes(row)
    _record(membership, membership.user, "changed" if changed else "enabled")
    return codes


def renew_recovery_codes(row: TwoFactor, membership) -> list[str]:
    codes = _new_recovery_codes(row)
    _record(membership, membership.user, "recovery_codes_renewed")
    return codes


def disable(row: TwoFactor, membership) -> None:
    if is_required(membership):
        raise DomainError("Tu rol exige la verificación en dos pasos.", code="two_factor_mandatory")
    row.delete()
    _record(membership, membership.user, "disabled")


@transaction.atomic
def reset(membership, *, actor, operator: str | None = None) -> None:
    """Móvil y códigos perdidos: borra la 2FA, cierra las sesiones de esa persona en la
    empresa y, si su rol la exige, le obliga a configurarla al volver a entrar, sin plazo
    nuevo.
    Exige la empresa activa (auditoría)."""
    from .auth import revoke_company_tokens  # auth depende de este módulo

    membership = Membership.objects.select_for_update().get(pk=membership.pk)
    row = TwoFactor.objects.select_for_update().filter(membership=membership).first()
    if row is None or row.confirmed_at is None:
        raise DomainError(
            "Este usuario no tiene activada la verificación en dos pasos.",
            code="two_factor_not_enabled",
        )
    row.delete()
    # A quien no está obligado no le corre plazo: si luego asciende, tendrá sus 7 días.
    membership.two_factor_due_at = _now() if is_required(membership) else None
    membership.save(update_fields=["two_factor_due_at"])
    revoke_company_tokens(membership.user_id, membership.company_id)
    _record(membership, actor, "reset", **({"operator": operator} if operator else {}))
