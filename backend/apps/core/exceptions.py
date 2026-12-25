"""Errores de dominio y manejador global de errores de la API.

Regla: el cliente nunca recibe el mensaje interno de Postgres (su DETAIL revela valores,
nombres de columnas o la existencia de filas de otras empresas) ni trazas. Los errores de
base de datos se traducen a un mensaje genérico en español y el detalle va al log.
"""

from __future__ import annotations

import logging

from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

logger = logging.getLogger("apps.api")


class DomainError(ValueError):
    """Violación de una regla de negocio. El código no depende del idioma del mensaje."""

    def __init__(self, message, *, code="business_rule", field=None):
        super().__init__(message)
        self.code = code
        self.field = field


class NotAuthorizedError(DomainError):
    """El usuario no tiene membresía activa, o su rol no permite la operación, en la
    empresa activa. Lo lanzan los servicios (defensa en profundidad tras la API)."""


class ConflictError(DomainError):
    """El recurso cambió desde que el cliente lo leyó (control de concurrencia
    optimista): la API responde 409 sin aplicar nada. ``extra`` son datos adicionales
    para el cliente (p. ej. ``current_version``); solo valores ya visibles para quien
    hace la petición."""

    def __init__(self, message, *, code="conflict", field=None, extra=None):
        super().__init__(message, code=code, field=field)
        self.extra = dict(extra or {})


# SQLSTATE -> (estado HTTP, mensaje). Se comparan códigos, no mensajes.
CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"
RETRYABLE_SQLSTATES = {
    "55P03",  # lock_not_available (lock_timeout)
    "57014",  # query_canceled (statement_timeout)
    "40001",  # serialization_failure
    "40P01",  # deadlock_detected
}
BUSY_MESSAGE = "El servidor está ocupado. Inténtalo de nuevo en unos segundos."
RETRY_AFTER_SECONDS = "5"


def _db_error_response(exc: DatabaseError) -> Response:
    sqlstate = getattr(exc.__cause__, "sqlstate", None) or ""
    if sqlstate == CHECK_VIOLATION:
        code, message = (
            status.HTTP_400_BAD_REQUEST,
            "La operación incumple una regla contable y no se ha guardado.",
        )
    elif sqlstate == UNIQUE_VIOLATION:
        code, message = (
            status.HTTP_409_CONFLICT,
            "La operación entra en conflicto con un registro existente. "
            "Vuelve a cargar los datos e inténtalo de nuevo.",
        )
    elif sqlstate in RETRYABLE_SQLSTATES:
        code, message = status.HTTP_503_SERVICE_UNAVAILABLE, BUSY_MESSAGE
    elif sqlstate.startswith(("22", "23")):  # datos no válidos / otra restricción
        code, message = (
            status.HTTP_400_BAD_REQUEST,
            "Los datos no cumplen las restricciones de la base de datos.",
        )
    else:
        code, message = status.HTTP_500_INTERNAL_SERVER_ERROR, "Error interno del servidor."

    if code >= 500:
        # Error inesperado: mensaje completo (con DETAIL) y traza, solo en el log.
        logger.error(
            "Error de base de datos en la API (SQLSTATE %s): %s", sqlstate, exc, exc_info=exc
        )
    else:
        # Error esperable (4xx, 503): solo el diagnóstico, sin el DETAIL, que puede
        # contener valores introducidos por el usuario o datos de otras filas.
        diag = getattr(exc.__cause__, "diag", None)
        logger.warning(
            "Error de base de datos en la API: SQLSTATE=%s constraint=%s table=%s",
            sqlstate or "?",
            getattr(diag, "constraint_name", None),
            getattr(diag, "table_name", None),
        )
    response = Response({"detail": message}, status=code)
    if code == status.HTTP_503_SERVICE_UNAVAILABLE:
        response["Retry-After"] = RETRY_AFTER_SECONDS
    return response


def api_exception_handler(exc, context):
    """Manejador global de DRF (``REST_FRAMEWORK["EXCEPTION_HANDLER"]``).

    - Errores de DRF (validación, autenticación, permisos, 404): como DRF.
    - ``NotAuthorizedError`` -> 403; ``ConflictError`` -> 409 con su ``code`` y sus
      datos adicionales; otros ``DomainError`` (p. ej. ``AccountingError``) -> 400 con su
      mensaje, que está escrito para el usuario.
    - ``ObjectDoesNotExist`` -> 404 genérico.
    - ``DatabaseError`` -> 400/409/503/500 con mensaje genérico, sin el DETAIL.
    - Cualquier otra excepción -> 500 genérico (la traza va al log, nunca al cliente).

    Siempre marca la transacción de la petición para deshacerse.
    """
    if isinstance(exc, ObjectDoesNotExist):
        exc = Http404()
    response = drf_exception_handler(exc, context)
    if response is not None:
        # Conservar los índices de líneas y no sobrescribir campos desconocidos.
        if (
            isinstance(exc, ValidationError)
            and isinstance(response.data, dict)
            and "error_codes" not in response.data
        ):
            response.data = {**response.data, "error_codes": exc.get_codes()}
        return response

    if isinstance(exc, NotAuthorizedError):
        response = Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    elif isinstance(exc, DomainError):
        data = {"detail": str(exc), "code": exc.code}
        if exc.field is not None:
            data["field"] = exc.field
        http_status = status.HTTP_400_BAD_REQUEST
        if isinstance(exc, ConflictError):
            data = {**exc.extra, **data}
            http_status = status.HTTP_409_CONFLICT
        response = Response(data, status=http_status)
    elif isinstance(exc, DatabaseError):
        response = _db_error_response(exc)
    else:
        logger.error("Error no controlado en la API", exc_info=exc)
        response = Response(
            {"detail": "Error interno del servidor."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    set_rollback()
    return response
