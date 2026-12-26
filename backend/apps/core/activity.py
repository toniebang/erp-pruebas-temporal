"""Actividad de los miembros para el estado «en línea» de la pantalla Usuarios (D-195).

SOLO para la lista de miembros (``apps.core.memberships.MemberList``, administradores).
Es un dato de actividad de empleados: no se guarda en la auditoría, no se escribe en
logs por petición y no se expone en ninguna otra vista.

Dos señales por membresía:

- ``Membership.last_seen_at``: última petición a la API de ESA empresa, con resolución de
  ``LAST_SEEN_WRITE_INTERVAL`` (como mucho una escritura por membresía cada 60 s). El
  frontend decide «en línea» (últimos 5 minutos) con la hora del servidor de la lista.
- Sesión abierta (``users_with_open_session``): algún refresh vigente de la empresa.

Cómo se limita la carga de ``last_seen_at``
-------------------------------------------
1. Solo cuentan las vistas de empresa (``CompanyScopedMixin``) que han pasado
   autenticación, membresía, rol y límites de frecuencia: la vista marca la petición
   (``note_activity``) con la membresía que YA cargó la autenticación (empresa del Host
   y del claim ``cid`` del token), sin consultas extra. Login, refresh y logout no son
   vistas de empresa: el refresh (que el navegador puede hacer sin que el usuario haga
   nada) no cuenta como actividad. Tampoco las vistas con ``counts_as_activity = False``
   (la campana de avisos, que se consulta sola cada pocos minutos).
2. ``MemberActivityMiddleware`` decide DESPUÉS de la vista, con la respuesta ya hecha:
   - no escribe si la respuesta es 401, 403, 429 o 5xx;
   - no escribe si el valor cargado tiene menos de 60 s (sin consulta ninguna): con un
     uso normal, una sola sentencia por minuto y membresía;
   - si toca, una única sentencia ``UPDATE`` condicional (vuelve a comprobar en la base
     que han pasado 60 s y que la membresía sigue activa: varias peticiones simultáneas
     escriben una sola vez).
   No se usa la caché de Django para limitar: es una tabla de Postgres, así que
   consultarla en cada petición sería una lectura (y a veces una escritura) más por
   petición; comparar con el valor ya cargado no cuesta nada.
3. No afecta a las operaciones contables:
   - con ``ATOMIC_REQUESTS`` la vista va en su transacción y el middleware corre fuera,
     cuando esa transacción ya se ha confirmado o deshecho: la escritura nunca forma
     parte de la operación (no la deshace ni la alarga, ni alarga sus bloqueos);
   - la sentencia va en autocommit (su propia transacción de una sentencia) y bloquea la
     fila con ``SKIP LOCKED``: si otra transacción tiene bloqueada la membresía (login
     ``FOR NO KEY UPDATE``, refresh ``FOR SHARE``, baja ``FOR UPDATE``) no espera, se
     salta la escritura y la hará la siguiente petición. Ninguna operación contable
     bloquea filas de ``core_membership``; actualizar una columna que no es clave no
     bloquea la empresa referenciada;
   - si la sentencia falla, se ignora: la respuesta ya está hecha y no cambia.
4. Multiempresa: ``core_membership`` no tiene RLS (la autenticación la lee antes de
   haber empresa activa). Se actualiza por su id, el de la membresía de la empresa del
   Host y del token resuelta en esta petición; nunca la de otra empresa.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, connection
from django.utils import timezone
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.utils import get_md5_hash_password

from .auth import AUTH_TIME_CLAIM, decode_refresh
from .authentication import COMPANY_CLAIM
from .models import SessionCompany

# Resolución de ``last_seen_at``: como mucho una escritura por membresía en este tiempo.
LAST_SEEN_WRITE_INTERVAL = timedelta(seconds=60)

# Respuestas que no cuentan como actividad: rechazadas por autenticación o permisos,
# frenadas por los límites de frecuencia (un bucle no debe escribir) o errores del
# servidor (una base con problemas no debe recibir escrituras extra).
_NOT_ACTIVITY_STATUS = frozenset({401, 403, 429})

# Atributo de la HttpRequest de Django con (id de la membresía, last_seen_at cargado).
_ACTIVITY_ATTR = "_member_activity"

# Fila bloqueada sin esperar (SKIP LOCKED): si está ocupada no se escribe.
_TOUCH_SQL = (
    "UPDATE core_membership SET last_seen_at = %s WHERE id = ("
    "SELECT id FROM core_membership WHERE id = %s AND is_active "
    "AND (last_seen_at IS NULL OR last_seen_at <= %s OR last_seen_at > %s) "
    "FOR NO KEY UPDATE SKIP LOCKED)"
)


def _now():
    """Hora para ``last_seen_at`` (punto único para simular el reloj en las pruebas)."""
    return timezone.now()


def _django_request(request):
    return getattr(request, "_request", request)


def note_activity(request, membership) -> None:
    """La vista de empresa marca la petición como actividad de ``membership`` (la de la
    empresa del Host ya validada). No consulta ni escribe: decide el middleware."""
    setattr(_django_request(request), _ACTIVITY_ATTR, (membership.pk, membership.last_seen_at))


def is_due(last_seen_at, now) -> bool:
    """Han pasado 60 s desde la última escritura, o el valor guardado está más de 60 s en
    el futuro: el reloj del servidor estuvo adelantado y se corrigió (sin esto la
    actividad se quedaría congelada en esa fecha futura y el miembro figuraría «en línea»
    para siempre). Unos segundos de desfase entre servidores siguen limitando."""
    if last_seen_at is None:
        return True
    elapsed = now - last_seen_at
    return elapsed >= LAST_SEEN_WRITE_INTERVAL or elapsed < -LAST_SEEN_WRITE_INTERVAL


def touch_last_seen(membership_id: int, now=None) -> bool:
    """Guarda ``now`` como última actividad si han pasado al menos 60 s desde la anterior
    (o si la anterior está más de 60 s en el futuro, ver ``is_due``) y la membresía sigue
    activa. Una sentencia, sin esperar a bloqueos. True si escribió."""
    now = _now() if now is None else now
    with connection.cursor() as cursor:
        cursor.execute(
            _TOUCH_SQL,
            [now, membership_id, now - LAST_SEEN_WRITE_INTERVAL, now + LAST_SEEN_WRITE_INTERVAL],
        )
        return cursor.rowcount > 0


class MemberActivityMiddleware:
    """Actualiza ``Membership.last_seen_at`` después de la vista (ver el docstring del
    módulo). No añade nada a la respuesta ni la cambia."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not settings.MEMBER_ACTIVITY_TRACKING:
            return response
        pending = getattr(request, _ACTIVITY_ATTR, None)
        status = getattr(response, "status_code", 500)
        if pending is None or status >= 500 or status in _NOT_ACTIVITY_STATUS:
            return response
        membership_id, last_seen_at = pending
        now = _now()
        if not is_due(last_seen_at, now):
            return response
        # Dato informativo: si falla (p. ej. statement_timeout), no se toca la respuesta
        # ni se registra nada; la siguiente petición lo reintentará.
        with suppress(DatabaseError):
            touch_last_seen(membership_id, now)
        return response


def users_with_open_session(company_id: int, memberships) -> set[int]:
    """Ids de los usuarios de ``memberships`` (con ``user`` cargado) que tienen alguna
    sesión abierta en la empresa ``company_id``. Es lo mismo que exige el refresh para
    renovar la sesión:

    - refresh registrado, sin revocar (lista negra) y sin caducar;
    - de esa empresa: fila de ``SessionCompany`` (filtro en SQL) y además claim ``cid``;
    - firma válida con la clave y el algoritmo del refresh (``decode_refresh``, el mismo
      ``token_backend`` de simplejwt: rechaza ``alg: none``, otros algoritmos y tokens
      firmados con una clave antigua tras rotarla) y tipo ``refresh``;
    - dentro de la duración máxima de la sesión desde el login (``JWT_SESSION_MAX_AGE``);
    - emitido con la contraseña actual de un usuario activo.

    Una sola consulta para toda la página, sea cual sea su tamaño (sin N+1), que solo lee
    refresh de ESTA empresa: los de otras empresas del usuario ni se leen ni se
    decodifican, y el coste no crece con ellas.

    Los refresh emitidos antes de ``SessionCompany`` (sin fila) NO cuentan: duran como
    mucho un día (``REFRESH_TOKEN_LIFETIME`` y ``JWT_SESSION_MAX_AGE``), así que tras el
    despliegue esos miembros salen «Visto hace …» en lugar de «Sesión abierta» durante
    ese día como mucho, a cambio de no mantener el camino que leía todos los tokens.

    Al retirar el acceso, ``change_access`` revoca los refresh de esa empresa, así que la
    sesión deja de contar aunque la membresía se reactive después.
    """
    users = {m.user_id: m.user for m in memberships}
    if not users:
        return set()
    now = timezone.now()
    max_age = settings.JWT_SESSION_MAX_AGE.total_seconds()
    live = (
        SessionCompany.for_company(company_id)
        .filter(
            outstanding__user_id__in=list(users),
            outstanding__expires_at__gt=now,
            outstanding__blacklistedtoken__isnull=True,
        )
        .values_list("outstanding__user_id", "outstanding__token")
    )
    open_users = set()
    for user_id, stored in live:
        if user_id in open_users:
            continue
        user = users[user_id]
        try:
            payload = decode_refresh(stored)  # firma, algoritmo, caducidad y tipo
        except (ValueError, TypeError, RecursionError):
            continue  # defensa: un token ilegible no rompe la lista
        if not isinstance(payload, dict):
            continue
        claim = payload.get(COMPANY_CLAIM)
        auth_time = payload.get(AUTH_TIME_CLAIM)
        if isinstance(claim, bool) or not isinstance(claim, int) or claim != company_id:
            continue
        if isinstance(auth_time, bool) or not isinstance(auth_time, int):
            continue
        if now.timestamp() - auth_time > max_age:
            continue
        if not user.is_active or payload.get(
            api_settings.REVOKE_TOKEN_CLAIM
        ) != get_md5_hash_password(user.password):
            continue
        open_users.add(user_id)
    return open_users
