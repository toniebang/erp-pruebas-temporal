"""Campos y mezclas de entrada estricta para los serializers de la API.

Compartidos por todas las apps de dominio (contabilidad, terceros...). Antes vivían en
``apps.accounting.serializers``, que los sigue importando con los mismos nombres.

- Campos del cuerpo: se rechazan los desconocidos (``StrictFieldsMixin``).
- Parámetros de consulta: se rechazan los desconocidos y los repetidos
  (``StrictQueryParamsMixin``).
- Booleanos: solo ``true``/``false`` de JSON en el cuerpo (``StrictBooleanField``) y solo
  los textos ``true``/``false`` en la URL (``QueryBooleanField``).
- Enteros en la URL: solo dígitos ASCII (``StrictIntegerField``).
- Enteros en el cuerpo: solo enteros de JSON (``JSONIntegerField``): ni textos, ni
  booleanos, ni decimales.
"""

import datetime
import re

from rest_framework import serializers

MAX_ID = 2**63 - 1  # bigint de Postgres
INTEGER_RE = re.compile(r"[0-9]{1,19}")
PAGE_ERRORS = {"invalid": "El número de página debe ser un entero."}


class StrictCharField(serializers.CharField):
    """Texto de JSON: ``CharField`` de DRF convierte números en texto (1.10 -> "1.1")."""

    default_error_messages = {"not_string": "Envía este valor como texto, no como número."}

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("not_string")
        return super().to_internal_value(data)


class StrictFieldsMixin:
    """Rechaza claves que el serializer no conoce."""

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError(
                    {key: ["Campo no admitido."] for key in unknown}, code="unknown_field"
                )
        return super().to_internal_value(data)


class StrictBooleanField(serializers.BooleanField):
    """Solo ``true`` o ``false`` de JSON (no "1", "sí", 0...)."""

    def to_internal_value(self, data):
        if not isinstance(data, bool):
            self.fail("invalid", input=data)
        return data


class StrictQueryParamsMixin:
    """Parámetros de consulta estrictos, como los campos del cuerpo: se rechazan los
    desconocidos y los repetidos (``?date_from=a&date_from=b`` es ambiguo)."""

    def to_internal_value(self, data):
        if hasattr(data, "lists"):  # QueryDict
            repeated = sorted(key for key, values in data.lists() if len(values) > 1)
            if repeated:
                raise serializers.ValidationError(
                    {key: ["Parámetro repetido."] for key in repeated}, code="repeated_parameter"
                )
            data = data.dict()
        unknown = sorted(set(data) - set(self.fields))
        if unknown:
            raise serializers.ValidationError(
                {key: ["Parámetro no admitido."] for key in unknown}, code="unknown_parameter"
            )
        return super().to_internal_value(data)


class StrictIntegerField(serializers.IntegerField):
    """Entero solo con dígitos ASCII (``IntegerField`` admite "2.0", "+2", " 2 " y
    dígitos no ASCII)."""

    def to_internal_value(self, data):
        if not isinstance(data, str) or not INTEGER_RE.fullmatch(data):
            self.fail("invalid")
        return super().to_internal_value(data)


class JSONIntegerField(serializers.IntegerField):
    """Entero de JSON (no texto, no booleano, no decimal): ``IntegerField`` de DRF admite
    "12", 12.0 y otros valores que se convierten en silencio. Para identificadores del
    cuerpo (proveedor, cuenta de una línea...) y cantidades enteras."""

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


class QueryBooleanField(serializers.Field):
    """Solo ``true`` o ``false`` en la URL (no "1", "sí", "on"...)."""

    default_error_messages = {"invalid": "Usa true o false."}

    def to_internal_value(self, data):
        if data == "true":
            return True
        if data == "false":
            return False
        self.fail("invalid")

    def to_representation(self, value):
        return "true" if value else "false"


DATE_ERRORS = {"invalid": "Fecha no válida: usa el formato AAAA-MM-DD (p. ej. 2026-03-31)."}
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class StrictDateField(serializers.DateField):
    """Fecha exactamente AAAA-MM-DD con dígitos ASCII. ``DateField`` con "iso-8601"
    usaría ``date.fromisoformat``, que en Python 3.11 acepta también semanas ISO
    ("2026-W01-1"), el formato compacto ("20260101") y dígitos no ASCII."""

    default_error_messages = {"invalid": DATE_ERRORS["invalid"]}

    def to_internal_value(self, value):
        if not isinstance(value, str) or not DATE_RE.fullmatch(value):
            self.fail("invalid")
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            self.fail("invalid")


class NoQueryParamsSerializer(StrictQueryParamsMixin, serializers.Serializer):
    """Detalle y acciones: no admiten parámetros de consulta."""


class EmptyBodySerializer(StrictFieldsMixin, serializers.Serializer):
    """Acciones sin datos (activar, desactivar...): cualquier campo se rechaza."""
