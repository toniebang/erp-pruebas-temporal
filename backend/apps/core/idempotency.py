"""Cabecera ``Idempotency-Key`` en los POST que crean datos (decisión del usuario).

Uso desde una vista (dentro de la transacción de la petición y con la empresa activa):

    return idempotency.run(request, endpoint="POST /api/...", handler=lambda: ...)

Sin la cabecera, ``run`` llama a ``handler`` sin más: el comportamiento no cambia.

Con la cabecera:
- Formato: 1 a 255 caracteres ASCII visibles (``!`` a ``~``, sin espacios); si no, 400.
- Ámbito: empresa + usuario + endpoint (método y ruta normalizada, que en la reversión
  incluye el id del asiento) + clave. Vale 24 h (``KEY_TTL``).
- Misma clave y mismo contenido (SHA-256 del JSON canónico del cuerpo): se devuelve la
  respuesta guardada (estado y cuerpo) con ``Idempotent-Replayed: true``, sin ejecutar
  nada ni auditar. El cuerpo guardado es el JSON compacto que genera el renderizador por
  defecto: es idéntico a la primera respuesta salvo que esta se pidiera con sangría
  (``Accept: application/json; indent=...``); el contenido JSON es siempre el mismo.
- Misma clave con otro contenido: 422.
- Solo se guardan las respuestas 2xx que se confirman: un error deshace la transacción
  y con ella la clave.
- La respuesta (original o repetida) no devuelve la cabecera ``Idempotency-Key``: el
  cliente ya la conoce y no hace falta repetirla.
- Pasadas 24 h la clave caduca: un reintento con la misma clave se trata como una
  petición nueva y CREA OTRO ASIENTO. El cliente no debe reintentar después de ese plazo
  sin comprobar antes si la operación se hizo.
- Solo para peticiones con empresa activa resuelta (``request.membership``): sin ella,
  ``run`` falla cerrado sin repetir nada.
- El cuerpo guardado tiene como máximo ``MAX_RESPONSE_BYTES`` (2 MiB, también CHECK en
  la base); una respuesta mayor deshace la operación (500) en vez de guardarse a medias.

CONCURRENCIA (misma clave a la vez; el diseño se apoya en el índice único y en
``lock_timeout``, no en bloqueos consultivos):
1. La petición reserva la clave al empezar: en un savepoint borra la fila de la misma
   clave si ya caducó e inserta una fila "pendiente" (sin respuesta).
2. Si otra petición con la misma clave está en curso (fila pendiente sin confirmar), el
   INSERT espera al índice único hasta que la primera termine, como mucho
   ``DB_LOCK_TIMEOUT`` (5 s por defecto):
   - la primera se confirma -> violación de unicidad -> se deshace el savepoint, se lee
     la fila ya confirmada y se repite su respuesta (o 422 si el contenido es otro);
   - la primera se deshace -> el INSERT sigue adelante y esta petición hace la operación;
   - pasa ``lock_timeout`` (SQLSTATE 55P03) -> se deshace el savepoint y se responde
     409 ("petición en curso", con ``Retry-After``). Nada queda guardado.
3. Al terminar con 2xx se completa la fila (único UPDATE que la base permite). Un
   trigger diferido impide confirmar una fila pendiente. La base fija ``created_at`` y
   ``expires_at`` (now() y now() + 24 h) al insertar: nadie puede crear una clave que
   dure más.
La reserva se hace antes de cualquier bloqueo contable (empresa, cuentas, secuencias):
dos peticiones con la misma clave se detienen en el índice sin haber tomado nada más.

El límite de frecuencia de escrituras se evalúa antes (DRF, en ``initial``): una
repetición cuenta como una escritura más.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import timedelta

from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models.functions import Now
from django.http import HttpResponse
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.renderers import JSONRenderer

from .exceptions import RETRY_AFTER_SECONDS
from .models import (
    IDEMPOTENCY_KEY_REGEX,
    IDEMPOTENCY_MAX_RESPONSE_BYTES,
    Company,
    IdempotencyKey,
    User,
)
from .tenancy import company_context, require_current_company_id

HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
KEY_TTL = timedelta(hours=24)
UNIQUE_CONSTRAINT = "idempotency_unique_key"
LOCK_NOT_AVAILABLE = "55P03"
_KEY_RE = re.compile(IDEMPOTENCY_KEY_REGEX)
MAX_RESPONSE_BYTES = IDEMPOTENCY_MAX_RESPONSE_BYTES
PURGE_BATCH_SIZE = 5000


class InvalidIdempotencyKey(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = (
        f"La cabecera {HEADER} debe tener de 1 a 255 caracteres ASCII visibles, sin espacios."
    )
    default_code = "invalid_idempotency_key"


class IdempotencyKeyReused(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = (
        f"La clave {HEADER} ya se usó en las últimas 24 horas con una petición distinta. "
        "Para una operación nueva, usa una clave nueva."
    )
    default_code = "idempotency_key_reused"


class IdempotencyRequestInProgress(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = (
        f"Hay otra petición con la misma clave {HEADER} en curso. "
        "Espera unos segundos y repítela para obtener su resultado."
    )
    default_code = "idempotency_request_in_progress"
    # DRF añade la cabecera Retry-After con este valor.
    wait = int(RETRY_AFTER_SECONDS)


class IdempotentResponseTooLarge(APIException):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_detail = (
        f"La respuesta es demasiado grande para guardarla con {HEADER}: la operación no se "
        "ha hecho. Repítela sin la cabecera."
    )
    default_code = "idempotent_response_too_large"


class _Discard(Exception):
    """Respuesta no 2xx sin excepción: se deshace el savepoint (operación y clave)."""

    def __init__(self, response):
        super().__init__()
        self.response = response


def validate_key(raw: str) -> str:
    if not isinstance(raw, str) or not _KEY_RE.fullmatch(raw):
        raise InvalidIdempotencyKey()
    return raw


def request_hash(payload) -> str:
    """SHA-256 del JSON canónico (claves ordenadas, sin espacios, UTF-8): el orden de las
    claves y el formato del cuerpo no cambian la huella; los valores sí."""
    if hasattr(payload, "lists"):  # QueryDict (cuerpo vacío sin tipo de contenido)
        payload = dict(payload.lists())
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run(request, *, endpoint: str, handler: Callable[[], HttpResponse]) -> HttpResponse:
    """Ejecuta ``handler`` con la semántica de ``Idempotency-Key`` si la petición la trae."""
    raw = request.headers.get(HEADER)
    if raw is None:
        return handler()
    # Falla cerrado: la clave solo tiene sentido con la empresa activa ya validada contra
    # la membresía del usuario (CompanyScopedMixin). Sin ella no se repite nada.
    membership = getattr(request, "membership", None)
    if (
        membership is None
        or membership.user_id != getattr(request.user, "pk", None)
        or membership.company_id != require_current_company_id()
    ):
        raise PermissionDenied("No tienes acceso a esta empresa.")
    key = validate_key(raw)
    return execute(
        user=request.user,
        endpoint=endpoint,
        key=key,
        payload=request.data,
        handler=handler,
    )


def execute(
    *, user: User, endpoint: str, key: str, payload, handler: Callable[[], HttpResponse]
) -> HttpResponse:
    """Núcleo de ``run``, sin HTTP de entrada (lo usan también las pruebas de concurrencia).
    Exige transacción y empresa activa."""
    if not connection.in_atomic_block:
        raise RuntimeError("idempotency.execute() debe llamarse dentro de una transacción.")
    validate_key(key)
    fingerprint = request_hash(payload)
    try:
        with transaction.atomic():
            claim_id, stored = _claim(user, endpoint, key, fingerprint)
            if stored is not None:
                return _replay(stored, fingerprint)
            response = handler()
            if not status.is_success(response.status_code):
                raise _Discard(response)
            body = _render(response)
            if len(body.encode("utf-8")) > MAX_RESPONSE_BYTES:
                raise IdempotentResponseTooLarge()
            updated = IdempotencyKey.objects.filter(
                pk=claim_id, response_status__isnull=True
            ).update(response_status=response.status_code, response_body=body)
            if updated != 1:
                raise RuntimeError("No se pudo completar la clave de idempotencia reservada.")
            return response
    except _Discard as discarded:
        return discarded.response


def _claim(
    user: User, endpoint: str, key: str, fingerprint: str
) -> tuple[int | None, IdempotencyKey | None]:
    """Reserva la clave (``(id, None)``) o devuelve la fila ya confirmada (``(None, fila)``).
    Ver "CONCURRENCIA" en la cabecera del módulo."""
    company_id = require_current_company_id()
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM core_idempotencykey WHERE company_id = %s AND user_id = %s "
                "AND endpoint = %s AND key = %s AND expires_at <= now()",
                [company_id, user.pk, endpoint, key],
            )
            cursor.execute(
                "INSERT INTO core_idempotencykey "
                "(company_id, user_id, endpoint, key, request_hash, created_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, now(), now() + %s) RETURNING id",
                [company_id, user.pk, endpoint, key, fingerprint, KEY_TTL],
            )
            return cursor.fetchone()[0], None
    except IntegrityError as exc:
        if _constraint_name(exc) != UNIQUE_CONSTRAINT:
            raise
    except OperationalError as exc:
        if getattr(exc.__cause__, "sqlstate", None) == LOCK_NOT_AVAILABLE:
            raise IdempotencyRequestInProgress() from exc
        raise
    stored = IdempotencyKey.objects.filter(
        user_id=user.pk, endpoint=endpoint, key=key, expires_at__gt=Now()
    ).first()
    if stored is None or stored.response_status is None:
        # No debería ocurrir (una fila pendiente no se confirma): fallar sin ejecutar.
        raise IdempotencyRequestInProgress()
    return None, stored


def _replay(stored: IdempotencyKey, fingerprint: str) -> HttpResponse:
    if stored.request_hash != fingerprint:
        raise IdempotencyKeyReused()
    response = HttpResponse(
        stored.response_body.encode("utf-8"),
        status=stored.response_status,
        content_type="application/json",
    )
    response[REPLAYED_HEADER] = "true"
    return response


def _render(response) -> str:
    """Cuerpo JSON tal como lo envía la API (renderizador JSON por defecto de DRF)."""
    data = getattr(response, "data", None)
    if data is None:
        return response.content.decode("utf-8")
    return JSONRenderer().render(data).decode("utf-8")


def _constraint_name(exc: IntegrityError) -> str | None:
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


def purge_expired(batch_size: int = PURGE_BATCH_SIZE) -> int:
    """Borra las claves caducadas de todas las empresas por lotes de ``batch_size``, cada
    lote en su propia transacción con la empresa activa (la RLS solo deja ver las de esa
    empresa): ningún lote se acerca al ``statement_timeout`` aunque haya mucho atraso.
    ``SKIP LOCKED``: no espera a una petición que esté reutilizando una clave caducada
    (ella misma la borra). Devuelve cuántas se borraron."""
    total = 0
    for company_id in Company.all_objects.order_by("pk").values_list("pk", flat=True):
        while True:
            with company_context(company_id), connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM core_idempotencykey WHERE id IN ("
                    " SELECT id FROM core_idempotencykey"
                    " WHERE company_id = %s AND expires_at <= now()"
                    " ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED)",
                    [company_id, batch_size],
                )
                deleted = cursor.rowcount
            total += deleted
            if deleted < batch_size:
                break
    return total
