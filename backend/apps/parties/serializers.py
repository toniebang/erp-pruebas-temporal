"""Serializers de la API de terceros: solo forma y traducción a los servicios. Entrada
estricta (campos y parámetros desconocidos -> 400); las reglas están en ``services``."""

from rest_framework import serializers

from apps.core.fields import (
    PAGE_ERRORS,
    JSONIntegerField,
    QueryBooleanField,
    StrictBooleanField,
    StrictFieldsMixin,
    StrictIntegerField,
    StrictQueryParamsMixin,
)
from apps.core.permissions import can_see_internal_user_emails
from apps.core.text import no_control_chars

from . import permissions
from .models import PAYMENT_TERM_MAX_DAYS, Party, PartyKind

# Datos de contacto: solo para administrador y contador (D-065).
CONTACT_FIELDS = ("address", "email", "phone", "notes")


class PartySerializer(serializers.ModelSerializer):
    """Ficha completa (administrador y contador). Necesita ``created_by`` con
    select_related (sin consultas por tercero)."""

    created_by_email = serializers.EmailField(source="created_by.email", read_only=True)

    class Meta:
        model = Party
        fields = [
            "id",
            "code",
            "name",
            "trade_name",
            "kind",
            "is_customer",
            "is_supplier",
            "tax_id",
            "country",
            "legal_form",
            "trade_register_number",
            "anif_code",
            "address",
            "city",
            "email",
            "phone",
            "notes",
            "payment_term_days",
            "supplier_payment_term_days",
            "is_active",
            "created_at",
            "created_by_email",
        ]
        read_only_fields = fields


class PartyPublicSerializer(PartySerializer):
    """Ficha sin datos de contacto (email, teléfono, dirección, notas; D-065) ni el email
    de quien la creó (usuario interno; decisión del usuario): la del lector. Los
    informes y las líneas de asiento solo dan código, nombre y NIF."""

    class Meta(PartySerializer.Meta):
        fields = [
            f
            for f in PartySerializer.Meta.fields
            if f not in CONTACT_FIELDS and f != "created_by_email"
        ]
        read_only_fields = fields


def party_serializer_class(role: str) -> type[PartySerializer]:
    # Ficha completa solo si el rol ve los datos de contacto Y los emails internos
    # (tabla común de ``apps.core.permissions``).
    if role in permissions.VIEW_CONTACT_ROLES and can_see_internal_user_emails(role):
        return PartySerializer
    return PartyPublicSerializer


def _text(field: str, **kwargs):
    """Texto del cuerpo. Tope de longitud holgado (el doble del de la base): la longitud
    real la comprueba el servicio después de quitar espacios (el NIF los pierde todos)."""
    return serializers.CharField(
        max_length=Party._meta.get_field(field).max_length * 2,
        allow_blank=True,
        trim_whitespace=False,  # lo hace el servicio (y cuenta la longitud después)
        validators=[no_control_chars],
        **kwargs,
    )


class PartyWriteSerializer(StrictFieldsMixin, serializers.Serializer):
    """Campos editables de un tercero. En la creación, ``name`` y ``kind`` son
    obligatorios (``PartyCreateSerializer``); en la edición todos son opcionales y al menos
    uno es obligatorio. El servicio normaliza y valida (código, NIF, país, email)."""

    code = _text("code", required=False)
    name = _text("name", required=False)
    trade_name = _text("trade_name", required=False)
    kind = serializers.ChoiceField(
        choices=PartyKind.values,
        required=False,
        error_messages={"invalid_choice": "Tipo no válido: usa company o individual."},
    )
    is_customer = StrictBooleanField(required=False)
    is_supplier = StrictBooleanField(required=False)
    tax_id = _text("tax_id", required=False)
    country = _text("country", required=False)
    legal_form = _text("legal_form", required=False)
    trade_register_number = _text("trade_register_number", required=False)
    anif_code = _text("anif_code", required=False)
    address = _text("address", required=False)
    city = _text("city", required=False)
    email = _text("email", required=False)
    phone = _text("phone", required=False)
    notes = _text("notes", required=False)
    # Plazo de pago por defecto en días (función 6a); null lo quita.
    payment_term_days = JSONIntegerField(
        required=False,
        allow_null=True,
        min_value=0,
        max_value=PAYMENT_TERM_MAX_DAYS,
        error_messages={"invalid": "El plazo de pago debe ser un número entero de días."},
    )
    # Plazo de pago como proveedor en días (función 6b; facturas de compra); null lo quita.
    supplier_payment_term_days = JSONIntegerField(
        required=False,
        allow_null=True,
        min_value=0,
        max_value=PAYMENT_TERM_MAX_DAYS,
        error_messages={
            "invalid": "El plazo de pago como proveedor debe ser un número entero de días."
        },
    )


class PartyCreateSerializer(PartyWriteSerializer):
    def validate(self, attrs):
        missing = {f: ["Este campo es obligatorio."] for f in ("name", "kind") if f not in attrs}
        if missing:
            raise serializers.ValidationError(missing)
        return attrs


class PartyEditSerializer(PartyWriteSerializer):
    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Indica al menos un campo que cambiar.")
        return attrs


class PartyFilterSerializer(StrictQueryParamsMixin, serializers.Serializer):
    is_customer = QueryBooleanField(required=False)
    is_supplier = QueryBooleanField(required=False)
    is_active = QueryBooleanField(required=False)
    # Busca en razón social, nombre comercial, código y NIF (sin distinguir mayúsculas).
    search = serializers.CharField(
        max_length=100, required=False, allow_blank=True, validators=[no_control_chars]
    )
    page = StrictIntegerField(min_value=1, required=False, error_messages=PAGE_ERRORS)
