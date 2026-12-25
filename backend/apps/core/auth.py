"""Autenticación JWT: login, refresh endurecido, revocación y límites de intentos.

El refresh token viaja SOLO en una cookie httpOnly (``JWT_REFRESH_COOKIE_NAME``, en
producción con el prefijo ``__Host-``), con ``SameSite=Strict``, ``Secure`` (salvo en
desarrollo), ``Path=/`` y sin ``Domain``; nunca en el cuerpo de las respuestas ni en el
almacenamiento del navegador. Solo la leen refresh y logout (que exigen además
``RefreshCookieCsrfCheck``); ningún otro endpoint autentica con ella: la autenticación de
la API es solo la cabecera ``Authorization`` (``CompanyJWTAuthentication``).

Subdominio por cliente (D-111): cada dirección ``<subdominio>.<TENANT_BASE_DOMAIN>`` es una
zona aislada. El login emite access y refresh con el claim ``cid`` (id de la empresa del
Host); el access lo hereda y el refresh lo conserva al rotar. Un token usado en un Host
de otra empresa (o sin empresa) es un 401, y un refresh presentado en otro Host se
rechaza sin tratarlo como reutilización (no revoca las demás sesiones). Los tokens sin
``cid`` (anteriores a este cambio) se rechazan.
"""

import time
import uuid

from django.conf import settings
from django.contrib.auth.models import update_last_login
from django.core.cache import cache
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated, Throttled
from rest_framework.permissions import BasePermission
from rest_framework.throttling import BaseThrottle, SimpleRateThrottle
from rest_framework_simplejwt.exceptions import InvalidToken, TokenBackendError
from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer,
    TokenObtainSerializer,
    TokenRefreshSerializer,
)
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import get_md5_hash_password

from . import two_factor
from .authentication import (
    COMPANY_CLAIM,
    INVALID_TOKEN_MESSAGE,
    token_matches_host,
)
from .emails import canonical_email_or_none
from .exceptions import api_exception_handler
from .models import Membership, SessionCompany, User
from .subdomains import company_for_request

AUTH_TIME_CLAIM = "auth_time"
# Identificador de la sesión (familia de refresh): se fija en el login y se conserva al
# rotar. Solo va en el refresh (no se copia al access, ver SessionRefreshToken).
SESSION_CLAIM = "sid"

# Ruta de la cookie del refresh: "/" (el prefijo __Host- lo exige). La cookie viaja en
# todas las peticiones al host, pero solo la leen refresh y logout.
REFRESH_COOKIE_PATH = "/"
# Cabecera que deben enviar refresh y logout (ver RefreshCookieCsrfCheck).
CSRF_HEADER = "X-Requested-With"
CSRF_HEADER_VALUE = "XMLHttpRequest"
_GRACE_KEY = "jwt_refresh_grace:%s"
# Sesión cerrada por logout hace menos de la gracia (ver revoke_session).
_CLOSED_KEY = "jwt_session_closed:%s"
# Máximo de valores distintos de la cookie que revoca un logout con la cookie duplicada.
MAX_DUPLICATE_COOKIES_REVOKED = 5


# ------------------------------------------------------------------ cookie del refresh


def refresh_cookie_max_age(raw_refresh: str) -> int:
    """Segundos de vida de la cookie: hasta que caduca el refresh o termina la sesión
    máxima (``JWT_SESSION_MAX_AGE`` desde el login), lo que llegue antes."""
    payload = token_backend.decode(raw_refresh, verify=False)  # lo acabamos de emitir
    ends = payload["exp"]
    auth_time = payload.get(AUTH_TIME_CLAIM)
    if isinstance(auth_time, int):
        ends = min(ends, auth_time + int(settings.JWT_SESSION_MAX_AGE.total_seconds()))
    return max(0, int(ends - time.time()))


def set_refresh_cookie(response, raw_refresh: str) -> None:
    response.set_cookie(
        settings.JWT_REFRESH_COOKIE_NAME,
        raw_refresh,
        max_age=refresh_cookie_max_age(raw_refresh),
        path=REFRESH_COOKIE_PATH,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite="Strict",
    )


def delete_refresh_cookie(response) -> None:
    """Borra la cookie con los mismos atributos con los que se creó (un navegador puede
    ignorar el borrado de una cookie Secure hecho sin Secure)."""
    response.set_cookie(
        settings.JWT_REFRESH_COOKIE_NAME,
        "",
        max_age=0,
        expires="Thu, 01 Jan 1970 00:00:00 GMT",
        path=REFRESH_COOKIE_PATH,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite="Strict",
    )


def read_refresh_cookie(request) -> str | None:
    return request.COOKIES.get(settings.JWT_REFRESH_COOKIE_NAME) or None


def refresh_cookie_values(request) -> list[str]:
    """Todos los valores de la cookie del refresh en la cabecera ``Cookie``, en orden.

    ``request.COOKIES`` se queda solo con el último si el nombre se repite. Con el
    prefijo ``__Host-`` un subdominio hermano ya no puede plantar una cookie con este
    nombre (el navegador exige ``Secure``, ``Path=/`` y sin ``Domain``), pero se mantiene
    la defensa: en desarrollo (sin prefijo) o con un navegador antiguo, una cookie con
    ``Domain`` del dominio padre llegaría junto a la nuestra.
    Mismo troceado que ``django.http.cookie.parse_cookie``.
    """
    name = settings.JWT_REFRESH_COOKIE_NAME
    values = []
    for chunk in request.META.get("HTTP_COOKIE", "").split(";"):
        key, sep, value = chunk.partition("=")
        if sep and key.strip() == name:
            values.append(value.strip())
    return values


def allowed_origins(request) -> set[str]:
    """El origen del propio backend (esquema + Host validado contra ALLOWED_HOSTS) más
    ``AUTH_TRUSTED_ORIGINS`` (p. ej. el servidor de Vite en desarrollo).

    Con un subdominio por cliente, el origen propio es el del Host de la petición: una
    página de otro subdominio (otra empresa) tiene otro origen y se rechaza, aunque el
    navegador le envíe la cookie (``SameSite`` no separa subdominios del mismo sitio).
    En producción ``AUTH_TRUSTED_ORIGINS`` debe quedar vacío y prod.py prohíbe en él el
    dominio base y sus subdominios."""
    own = f"{request.scheme}://{request.get_host()}".lower()
    return {own, *(o.lower() for o in settings.AUTH_TRUSTED_ORIGINS)}


def _origin_allowed(request) -> bool:
    origin = (request.headers.get("Origin") or "").lower()
    return bool(origin) and origin in allowed_origins(request)


class LoginOriginCheck(BasePermission):
    """Login CSRF (que otra página inicie sesión en el navegador de la víctima con la
    cuenta del atacante): si la petición trae ``Origin``, debe ser un origen permitido
    (``null`` y vacío se rechazan).

    Sin ``Origin`` se admite: los navegadores la envían en todo POST (``fetch`` y
    formularios, también del mismo origen), así que su ausencia indica un cliente que no
    es un navegador, que no sirve para un ataque CSRF. No se exige ``X-Requested-With``
    para no romper esos clientes; además el login solo admite JSON, que desde otro origen
    necesita una petición previa CORS que no se autoriza.
    """

    message = "Petición rechazada: origen no permitido."

    def has_permission(self, request, view):
        if "Origin" not in request.headers:
            return True
        return _origin_allowed(request)


class RefreshCookieCsrfCheck(BasePermission):
    """Protección CSRF de los endpoints que actúan con la cookie del refresh.

    Tres barreras independientes:
    1. ``SameSite=Strict``: el navegador no envía la cookie en peticiones iniciadas desde
       otro sitio.
    2. Cabecera ``Origin`` obligatoria y en la lista de orígenes permitidos. Los
       navegadores la envían en todo POST (también del mismo origen) y una página no
       puede falsearla. Sin ella se rechaza: un cliente que no la envía no es el
       frontend.
    3. Cabecera ``X-Requested-With: XMLHttpRequest``. Un formulario HTML no puede
       añadirla y ``fetch`` desde otro origen necesita una petición previa CORS que este
       backend no autoriza (no hay CORS), así que ni siquiera se envía.

    No se usa el token CSRF de Django (doble envío): exigiría otra cookie legible por
    JavaScript y un GET previo, sin añadir protección frente a 2 y 3.
    """

    message = "Petición rechazada: falta la cabecera de la aplicación u origen no permitido."

    def has_permission(self, request, view):
        if request.headers.get(CSRF_HEADER) != CSRF_HEADER_VALUE:
            return False
        return _origin_allowed(request)


def client_fingerprint(request) -> str:
    """Huella del cliente para el periodo de gracia: IP real (misma regla que los
    límites, con ``NUM_PROXIES``) y User-Agent. Solo se guarda su HMAC con la
    ``SECRET_KEY`` (una IP no se puede averiguar probando todas contra la caché)."""
    ident = BaseThrottle().get_ident(request) or ""
    agent = request.headers.get("User-Agent", "")
    return salted_hmac(
        "apps.core.auth.client_fingerprint", f"{ident}\n{agent}", algorithm="sha256"
    ).hexdigest()


AUTH_FAILURES = (AuthenticationFailed, NotAuthenticated, InvalidToken, Throttled)


def auth_exception_handler(exc, context):
    """Manejador de errores para login y refresh.

    DRF deshace la transacción de la petición en cualquier APIException. En estas
    vistas eso borraría lo que debe quedar aunque la petición falle: el contador de
    intentos (caché en Postgres) y la revocación de sesiones por reutilización de un
    token. Un fallo de autenticación no ha escrito nada más, así que se confirma.
    Si la transacción ya debía deshacerse por otro motivo, se respeta.
    """
    must_rollback = connection.in_atomic_block and connection.needs_rollback
    response = api_exception_handler(exc, context)
    if isinstance(exc, AUTH_FAILURES) and connection.in_atomic_block and not must_rollback:
        transaction.set_rollback(False)
    return response


def revoke_all_tokens(user_id) -> int:
    """Revoca todos los refresh tokens del usuario ("cerrar todas las sesiones").

    Los access tokens ya emitidos siguen valiendo hasta que caducan (15 min), salvo
    que la revocación venga de un cambio de contraseña (CHECK_REVOKE_TOKEN).
    """
    revoked = 0
    pending = OutstandingToken.objects.filter(user_id=user_id, blacklistedtoken__isnull=True)
    for outstanding in pending:
        BlacklistedToken.objects.get_or_create(token=outstanding)
        revoked += 1
    return revoked


def revoke_company_tokens(user_id, company_id) -> int:
    """Revoca los refresh vigentes del usuario emitidos para una empresa (claim ``cid``).

    Se usa al retirar el acceso a esa empresa: si la membresía se reactivara después, una
    cookie antigua no debe volver a servir. Las sesiones en otras empresas siguen vivas.

    Por precaución revoca también los refresh guardados SIN claim ``cid`` (o ilegibles):
    antes de la corrección de ``LoginSerializer.get_token`` se guardaba el token previo a
    añadir ``sid`` y ``cid``, así que no se puede saber de qué empresa son. Como mucho,
    cierra una sesión de otra empresa de ese usuario emitida antes de la corrección.
    """
    pending = OutstandingToken.objects.filter(
        user_id=user_id, blacklistedtoken__isnull=True, expires_at__gt=timezone.now()
    ).values_list("id", "token")
    ids = [pk for pk, stored in pending if _company_of(stored) in (company_id, None)]
    _blacklist_ids(ids)
    return len(ids)


def _company_of(stored_token: str):
    try:
        return token_backend.decode(stored_token, verify=False).get(COMPANY_CLAIM)
    except TokenBackendError:
        return None


def decode_refresh(raw: str) -> dict | None:
    """Payload si la firma es válida, no ha caducado y es un refresh; si no, None."""
    try:
        payload = token_backend.decode(raw, verify=True)
    except TokenBackendError:
        return None
    if payload.get(api_settings.TOKEN_TYPE_CLAIM) != "refresh":
        return None
    return payload


def _session_of(stored_token: str):
    try:
        return token_backend.decode(stored_token, verify=False).get(SESSION_CLAIM)
    except TokenBackendError:
        return None


def live_session_token_ids(user_id, session_id) -> list[int]:
    """Refresh vigentes (no revocados ni caducados) de la sesión ``session_id``. Con la
    rotación hay uno por sesión (el último); los anteriores están revocados."""
    pending = OutstandingToken.objects.filter(
        user_id=user_id, blacklistedtoken__isnull=True, expires_at__gt=timezone.now()
    ).values_list("id", "token")
    return [pk for pk, stored in pending if _session_of(stored) == session_id]


def _blacklist_ids(ids) -> None:
    for outstanding in OutstandingToken.objects.select_for_update().filter(id__in=ids):
        BlacklistedToken.objects.get_or_create(token=outstanding)


# Rondas de revoke_session: cada una pierde como mucho la carrera con una rotación que ya
# tenía el bloqueo del último token; en la práctica basta con dos.
_REVOKE_SESSION_ROUNDS = 5


def revoke_session(raw: str, request) -> None:
    """Logout: revoca la sesión entera del refresh ``raw`` (no solo ese token).

    - Bloquea (``FOR UPDATE``) la fila del token presentado, como el refresh: un refresh
      simultáneo con el mismo token se serializa con el logout.
    - Revoca ese token y todos los refresh vigentes de su sesión (claim ``sid``): si otra
      pestaña lo acaba de rotar (o lo rotó hace tiempo), el sucesor también muere y la
      sesión no sigue viva tras "Cerrar sesión". Repite la búsqueda por si una rotación
      en curso confirma un sucesor nuevo mientras tanto.
    - Si el token no lleva ``sid`` (emitido antes de este cambio), revoca su sucesor de
      la entrada de gracia, si la hay.
    - Deja durante la gracia la marca de sesión cerrada con la huella del cliente: un
      refresh simultáneo del mismo navegador con un token de esa sesión, que llega
      después del logout, da 401 sin revocar las demás sesiones del usuario (ver
      ``RefreshSerializer.validate``).
    Nunca revoca otras sesiones. Si ``raw`` no es un refresh válido (firma, caducidad,
    tipo) o no es de la empresa del Host (claim ``cid``, D-111), no hace nada.
    """
    payload = decode_refresh(raw)
    if payload is None or not token_matches_host(payload, request):
        return
    jti = payload.get(api_settings.JTI_CLAIM)
    user_id = payload.get(api_settings.USER_ID_CLAIM)
    session_id = payload.get(SESSION_CLAIM)

    own = list(OutstandingToken.objects.select_for_update().filter(jti=jti).values("id"))
    _blacklist_ids([row["id"] for row in own])

    grace_entry = cache.get(_GRACE_KEY % jti)
    successor = grace_entry.get("successor") if isinstance(grace_entry, dict) else None
    if successor:
        _blacklist_ids(OutstandingToken.objects.filter(jti=successor).values("id"))

    if not session_id:
        return
    for _ in range(_REVOKE_SESSION_ROUNDS):
        ids = live_session_token_ids(user_id, session_id)
        if not ids:
            break
        _blacklist_ids(ids)

    grace = int(settings.JWT_REFRESH_REUSE_GRACE.total_seconds())
    if grace > 0:
        cache.set(_CLOSED_KEY % session_id, client_fingerprint(request), timeout=grace)


_REMEMBER_SESSION_COMPANY_SQL = (
    "INSERT INTO {table} (outstanding_id, company_id) "
    "SELECT o.id, %s FROM {outstanding} o WHERE o.jti = %s "
    "ON CONFLICT (outstanding_id) DO NOTHING"
)


def remember_session_company(jti: str, company_id: int | None) -> None:
    """Anota la empresa (claim ``cid``) del refresh ``jti`` recién registrado en
    ``OutstandingToken`` (``SessionCompany``), en la misma transacción que lo emite. Una
    sentencia. Solo la usa la lista de Usuarios para filtrar sesiones por empresa en SQL
    (D-195); el acceso lo sigue decidiendo el claim firmado del token."""
    if company_id is None:
        return
    sql = _REMEMBER_SESSION_COMPANY_SQL.format(
        table=connection.ops.quote_name(SessionCompany._meta.db_table),
        outstanding=connection.ops.quote_name(OutstandingToken._meta.db_table),
    )
    with connection.cursor() as cursor:
        cursor.execute(sql, [company_id, jti])


class SessionRefreshToken(RefreshToken):
    """Refresh con el identificador de sesión, que no se copia al access."""

    no_copy_claims = (*RefreshToken.no_copy_claims, SESSION_CLAIM)


def has_login_access(user_id, company) -> bool:
    """El usuario puede iniciar sesión (o seguir con su sesión) en la empresa del Host:
    empresa existente y activa y membresía activa en ella. Lo usan el login y el
    refresh."""
    if company is None or not company.is_active or user_id is None:
        return False
    return Membership.objects.filter(
        user_id=user_id, company_id=company.pk, is_active=True, company__is_active=True
    ).exists()


_LOCK_LOGIN_ACCESS_SQL = (
    "SELECT m.id FROM core_membership m JOIN core_company c ON c.id = m.company_id "
    "WHERE m.user_id = %s AND m.company_id = %s AND m.is_active AND c.is_active "
    "FOR {mode} OF m"
)


def lock_login_access(user_id, company, *, exclusive: bool) -> bool:
    """Como ``has_login_access``, pero bloqueando la fila de la membresía hasta el final
    de la transacción (defecto BAJA del probador: login o refresh simultáneos con una
    baja). Una baja en curso (``change_access``, ``FOR UPDATE`` sobre la membresía) hace
    esperar a esta consulta; al confirmarse, Postgres vuelve a evaluar la fila (READ
    COMMITTED) y ya no la encuentra. Así no se registra ningún refresh de una membresía
    que se acaba de retirar, que sobreviviría a ``revoke_company_tokens`` y volvería a
    servir si la membresía se reactivara. A la inversa, una baja que llega después espera
    a que el login confirme su refresh, y entonces lo revoca.

    ``exclusive``: ``FOR NO KEY UPDATE`` (login, que después actualiza
    ``last_login_at``: con ``FOR SHARE`` dos logins simultáneos se interbloquearían al
    actualizar) o ``FOR SHARE`` (refresh, que no escribe la membresía)."""
    if company is None or not company.is_active or user_id is None:
        return False
    mode = "NO KEY UPDATE" if exclusive else "SHARE"
    with connection.cursor() as cursor:
        cursor.execute(_LOCK_LOGIN_ACCESS_SQL.format(mode=mode), [user_id, company.pk])
        return cursor.fetchone() is not None


class LoginSerializer(TokenObtainPairSerializer):
    """Login en la empresa del Host (D-111).

    Primero se comprueba SIEMPRE la contraseña (``authenticate``, mismo coste exista o no
    la empresa). Si es correcta pero el Host no resuelve una empresa activa en la que el
    usuario tenga membresía activa (dominio raíz, empresa desconocida, inactiva o ajena),
    la respuesta es EXACTAMENTE la de una contraseña errónea (mismo ``AuthenticationFailed``,
    mismo código y cuerpo) y cuenta igual para los límites de intentos (que se evalúan
    antes de la vista y no se deshacen: ``auth_exception_handler``). No se emite ningún
    token (ni se registra en ``OutstandingToken``) ni se actualiza ``last_login``.
    """

    token_class = SessionRefreshToken

    @classmethod
    def get_token(cls, user, company=None):
        token = super().get_token(user)
        # Hora del login original: se conserva al rotar el refresh y limita la sesión.
        token[AUTH_TIME_CLAIM] = int(time.time())
        # Sesión: se conserva al rotar; el logout revoca todos sus refresh.
        token[SESSION_CLAIM] = uuid.uuid4().hex
        # Empresa del Host: se copia al access y se conserva al rotar.
        token[COMPANY_CLAIM] = company.pk if company is not None else None
        # ``for_user`` registra el token antes de estos claims: guardar el definitivo
        # para que la revocación por sesión o por empresa lo encuentre.
        OutstandingToken.objects.filter(jti=token[api_settings.JTI_CLAIM]).update(token=str(token))
        remember_session_company(token[api_settings.JTI_CLAIM], token[COMPANY_CLAIM])
        return token

    def validate(self, attrs):
        company = company_for_request(self.context["request"])
        # Contraseña (y usuario activo): si falla, AuthenticationFailed "no_active_account".
        data = TokenObtainSerializer.validate(self, attrs)
        # Con la membresía bloqueada ANTES de emitir (y registrar) ningún token.
        if not lock_login_access(self.user.pk, company, exclusive=True):
            raise AuthenticationFailed(
                self.error_messages["no_active_account"], "no_active_account"
            )
        membership = Membership.objects.select_related("two_factor").get(
            user=self.user, company=company
        )
        two_factor.start_grace(membership)
        if two_factor.configured(membership) is not None and not two_factor.is_trusted(
            self.context["request"], membership, self.user
        ):
            # Falta el segundo paso (two_factor_views.LoginVerifyView): ningún token.
            data["two_factor"] = {"challenge": two_factor.make_challenge(membership, self.user)}
            return data
        return {**data, **self.open_session(self.user, company)}

    @classmethod
    def open_session(cls, user, company) -> dict:
        """Emite la sesión. La membresía debe estar ya comprobada y bloqueada."""
        refresh = cls.get_token(user, company)
        if api_settings.UPDATE_LAST_LOGIN:
            update_last_login(None, user)
            # No mostrar el último acceso global a administradores de otras empresas.
            Membership.objects.filter(user=user, company=company, is_active=True).update(
                last_login_at=user.last_login
            )
        return {"refresh": str(refresh), "access": str(refresh.access_token)}


class RefreshSerializer(TokenRefreshSerializer):
    """Refresh de simplejwt más:
    - exige (también en la gracia) que la empresa del Host siga activa y el usuario
      tenga membresía activa en ella; si no, 401 y revoca solo esta sesión;
    - rechaza (401) un refresh de otra empresa, del dominio raíz o sin claim ``cid``
      (D-111) ANTES de todo lo demás: no bloquea, no rota y no lo trata como
      reutilización (no revoca ninguna sesión); el claim se conserva al rotar y pasa al
      access;
    - serializa los refresh del mismo token (``FOR UPDATE`` sobre su fila en
      ``OutstandingToken``): dos peticiones simultáneas no pueden rotarlo las dos;
    - si se reutiliza un refresh ya revocado (posible robo), revoca todas las sesiones,
      salvo en el periodo de gracia (ver ``_grace_access``) o si su sesión la acaba de
      cerrar un logout desde el mismo cliente (ver ``_closed_by_logout``);
    - rechaza tokens de usuarios borrados o inactivos (sin error 500);
    - rechaza tokens emitidos antes de un cambio de contraseña;
    - impone una duración máxima absoluta de sesión desde el login.

    Necesita ``request`` en el contexto (huella del cliente para la gracia).
    """

    token_class = SessionRefreshToken

    def validate(self, attrs):
        raw = attrs["refresh"]
        payload = decode_refresh(raw)
        if payload is not None and not token_matches_host(payload, self.context["request"]):
            # Refresh de otra empresa (otro Host), del dominio raíz o sin claim cid: no vale
            # aquí. No es una reutilización: no se bloquea ni se revoca nada (D-111).
            raise InvalidToken(INVALID_TOKEN_MESSAGE)
        if payload is not None:
            request = self.context["request"]
            company = company_for_request(request)
            user_id = payload.get(api_settings.USER_ID_CLAIM)
            if not lock_login_access(user_id, company, exclusive=False):
                # Sin acceso a la empresa del Host (membresía o empresa desactivadas tras el
                # login): 401 y se cierra ESTA sesión (todos sus refresh, como un logout),
                # no las demás del usuario. También antes de la gracia: un access de gracia
                # tampoco se da.
                revoke_session(raw, request)
                raise InvalidToken(INVALID_TOKEN_MESSAGE)
            jti = payload.get(api_settings.JTI_CLAIM)
            # Serializa los refresh del mismo token: la segunda petición espera a que la
            # primera confirme y entonces ve el token ya revocado (y la entrada de gracia).
            list(OutstandingToken.objects.select_for_update().filter(jti=jti).values("id"))
            if BlacklistedToken.objects.filter(token__jti=jti).exists():
                granted = self._grace_access(raw, jti)
                if granted is not None:
                    return granted
                if not self._closed_by_logout(payload) and self._current_password(payload):
                    revoke_all_tokens(payload.get(api_settings.USER_ID_CLAIM))
                raise InvalidToken("Token no válido o caducado.")

        self._check_session(SessionRefreshToken(raw))  # firma, caducidad y lista negra
        data = super().validate(attrs)
        if payload is not None:
            self._remember_rotation(payload.get(api_settings.JTI_CLAIM), data["refresh"])
            # El sucesor conserva el cid (ya comprobado: es la empresa del Host).
            if "refresh" in data:
                new = token_backend.decode(data["refresh"], verify=False)  # recién emitido
                remember_session_company(new[api_settings.JTI_CLAIM], payload.get(COMPANY_CLAIM))
        return data

    @staticmethod
    def _current_password(payload: dict) -> bool:
        """El token es de la contraseña vigente. Uno anterior a un cambio de contraseña ya
        se revocó con él: otro navegador que aún lo presente no es una reutilización
        sospechosa y no debe cerrar las sesiones abiertas con la contraseña nueva."""
        user = User.objects.filter(pk=payload.get(api_settings.USER_ID_CLAIM)).first()
        return user is not None and payload.get(
            api_settings.REVOKE_TOKEN_CLAIM
        ) == get_md5_hash_password(user.password)

    def _closed_by_logout(self, payload: dict) -> bool:
        """Logout y refresh simultáneos (pestañas distintas, mismo navegador): si el
        logout gana el bloqueo, el refresh ve el token revocado. No es una reutilización
        sospechosa si un logout cerró esa sesión hace menos de la gracia, desde el mismo
        cliente (IP real y User-Agent) y ya no le queda ningún refresh vigente: se
        responde 401 sin revocar las demás sesiones. Fuera de esas condiciones la
        reutilización revoca todo como siempre (un ladrón que reutiliza un token después
        del logout desde otro cliente, o pasada la gracia, sigue disparando la
        revocación)."""
        session_id = payload.get(SESSION_CLAIM)
        if not session_id:
            return False
        fingerprint = cache.get(_CLOSED_KEY % session_id)
        if not isinstance(fingerprint, str):
            return False
        if not constant_time_compare(fingerprint, client_fingerprint(self.context["request"])):
            return False
        return not live_session_token_ids(payload.get(api_settings.USER_ID_CLAIM), session_id)

    @staticmethod
    def _check_session(token) -> None:
        user = User.objects.filter(pk=token.get(api_settings.USER_ID_CLAIM)).first()
        if user is None or not user.is_active:
            raise InvalidToken("Token no válido o caducado.")
        if token.get(api_settings.REVOKE_TOKEN_CLAIM) != get_md5_hash_password(user.password):
            raise InvalidToken("Token no válido o caducado.")
        auth_time = token.get(AUTH_TIME_CLAIM)
        max_age = settings.JWT_SESSION_MAX_AGE.total_seconds()
        if not isinstance(auth_time, int) or time.time() - auth_time > max_age:
            raise InvalidToken("La sesión ha caducado. Vuelve a iniciar sesión.")

    def _remember_rotation(self, old_jti: str, new_raw: str) -> None:
        """Abre el periodo de gracia del token recién rotado: guarda (en la caché, dentro
        de la transacción de la petición) la huella del cliente que lo rotó y el jti de
        su sucesor. No se guarda ningún token."""
        grace = int(settings.JWT_REFRESH_REUSE_GRACE.total_seconds())
        if grace <= 0:
            return
        new_jti = token_backend.decode(new_raw, verify=False)[api_settings.JTI_CLAIM]
        entry = {"fp": client_fingerprint(self.context["request"]), "successor": new_jti}
        cache.set(_GRACE_KEY % old_jti, entry, timeout=grace)

    def _grace_access(self, raw: str, jti: str) -> dict | None:
        """Refresh concurrentes entre pestañas: con rotación, la segunda pestaña que
        refresca a la vez presenta el token que la primera acaba de rotar. Dentro de
        ``JWT_REFRESH_REUSE_GRACE`` (segundos) se le da SOLO un access nuevo, sin refresh
        (la cookie con el sucesor ya la tiene el navegador por la respuesta de la otra
        pestaña), en lugar de revocar todas las sesiones. Condiciones:
        - la reutilización llega dentro de la gracia desde la rotación;
        - desde el mismo cliente (IP real y User-Agent) que hizo la rotación;
        - el sucesor sigue vigente (ni logout ni logout-all ni otra rotación después);
        - y pasan las comprobaciones de siempre (usuario activo, contraseña, sesión
          máxima).
        Fuera de esas condiciones, la reutilización revoca todo como antes. Un ladrón
        tendría que reutilizar el token robado en los segundos siguientes a la rotación
        legítima, desde la misma IP y el mismo navegador, y solo obtendría un access de
        15 minutos: no puede prolongar la sesión. Si es el ladrón quien rota primero, el
        usuario legítimo recibe un access en la gracia pero su cookie sigue con el token
        revocado, y su siguiente refresh (fuera de la gracia) revoca todo: la detección
        se retrasa como mucho la vida de un access, no se pierde.
        """
        entry = cache.get(_GRACE_KEY % jti)
        if not isinstance(entry, dict):
            return None
        fingerprint = client_fingerprint(self.context["request"])
        if not constant_time_compare(entry.get("fp", ""), fingerprint):
            return None
        if BlacklistedToken.objects.filter(token__jti=entry.get("successor")).exists():
            return None
        token = SessionRefreshToken(raw, verify=False)  # firma y caducidad ya verificadas
        self._check_session(token)
        return {"access": str(token.access_token)}


class LoginEmailThrottle(SimpleRateThrottle):
    """Límite de intentos por cuenta (email normalizado), independiente de la IP.

    La clave de caché lleva un HMAC del email con la ``SECRET_KEY`` (sin datos personales
    en la caché y sin poder comprobar si un email concreto intentó entrar). Cambiar la
    forma de la clave (este cambio, o rotar la ``SECRET_KEY``) deja huérfanos los
    contadores en curso: durante como mucho una ventana del límite (1 minuto) una cuenta
    admite otros 5 intentos. Con un despliegue escalonado (instancias antiguas y nuevas a
    la vez) son dos contadores mientras dure el despliegue. El límite por IP no cambia.
    """

    scope = "login_email"

    def get_cache_key(self, request, view):
        data = request.data
        if not isinstance(data, dict):
            return None  # cuerpo JSON que no es un objeto: lo rechaza el serializer (400)
        return self.key_for_email(data.get("email", ""))

    def key_for_email(self, email) -> str | None:
        """Clave del contador de ``email``. La usa también la aceptación de invitaciones
        (apps.core.invitations), que comparte el contador de la cuenta con el login."""
        # Forma canónica compartida (apps.core.emails): la forma Unicode y la punycode
        # del mismo dominio comparten contador. Un email no canonizable cuenta con su texto
        # en minúsculas (también se limita).
        email = canonical_email_or_none(email) or str(email).strip().lower()
        if not email:
            return None
        ident = salted_hmac(
            "apps.core.auth.LoginEmailThrottle", email, algorithm="sha256"
        ).hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": ident}
