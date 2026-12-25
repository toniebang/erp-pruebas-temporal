"""Parser JSON con tamaño máximo del cuerpo (``API_MAX_BODY_BYTES``).

Rechaza con 413 tanto si ``Content-Length`` declara más que el límite como si se leen
más bytes de los permitidos (cabecera falsa). El límite principal debe estar también
en el proxy inverso (p. ej. ``client_max_body_size`` de nginx), que corta antes.
"""

import io

from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import APIException, ParseError
from rest_framework.parsers import JSONParser

from .text import has_surrogates


class RequestTooLarge(APIException):
    # Aquí y no en apps.core.exceptions: rest_framework.views importa este parser al
    # cargarse (DEFAULT_PARSER_CLASSES) y exceptions importa rest_framework.views.
    status_code = status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
    default_detail = "La petición es demasiado grande."
    default_code = "request_too_large"


class SizeLimitedJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        limit = settings.API_MAX_BODY_BYTES
        request = (parser_context or {}).get("request")
        declared = request.META.get("CONTENT_LENGTH") if request is not None else None
        try:
            if declared and int(declared) > limit:
                raise RequestTooLarge()
        except ValueError:
            pass  # Content-Length no numérico: manda la lectura limitada
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise RequestTooLarge()
        try:
            parsed = super().parse(io.BytesIO(data), media_type, parser_context)
        except RecursionError:
            # JSON muy anidado ("[[[[..."): el decodificador agota la pila de Python.
            raise ParseError("JSON demasiado anidado.") from None
        if _contains_surrogate(parsed):
            raise ParseError("El JSON contiene caracteres Unicode no válidos (sustitutos sueltos).")
        return parsed


def _contains_surrogate(value) -> bool:
    """Un sustituto suelto escapado en el JSON (de U+D800 a U+DFFF) da un str que no se
    puede codificar en UTF-8: antes daba 500 al calcular la huella de Idempotency-Key o
    al guardar. Recorrido iterativo: el anidamiento ya está limitado por el parser."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if has_surrogates(item):
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False
