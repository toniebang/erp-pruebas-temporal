"""Serializers de la API de facturación: solo forma y traducción a los servicios. Entrada
estricta (campos y parámetros desconocidos -> 400); las reglas están en ``services``.

- Cantidades, precios, descuentos e importes se envían como TEXTO decimal ("2", "1500",
  "12.5"): un número JSON se rechaza (regla 1, como en los asientos).
- Fechas del cuerpo y de la URL: exactamente AAAA-MM-DD.
- Importes de salida con los decimales de la moneda (XAF sin decimales).
- Un cliente o una cuenta de otra empresa dan el mismo error que uno inexistente.
"""

import re

from rest_framework import serializers

from apps.accounting.models import Account, Journal
from apps.accounting.reports import format_amount
from apps.accounting.serializers import (
    AMOUNT_RE,
    DecimalStringField,
    StrictDateField,
)
from apps.core.fields import (
    MAX_ID,
    PAGE_ERRORS,
    JSONIntegerField,
    StrictCharField,
    StrictFieldsMixin,
    StrictIntegerField,
    StrictQueryParamsMixin,
)
from apps.core.member_names import member_names
from apps.core.permissions import can_see_internal_user_emails
from apps.core.text import no_control_chars
from apps.parties.models import Party

from . import permissions, services
from .models import (
    LINE_DESCRIPTION_MAX_LENGTH,
    MAX_EXTRA_REVENUE_PREFIXES,
    MAX_INVOICE_LINES,
    NOTES_MAX_LENGTH,
    CompanyFiscalProfile,
    Invoice,
    InvoiceLanguage,
    InvoiceLine,
    InvoiceStatus,
    IssuerType,
    revenue_prefix_problem,
)
from .services import InvoiceLineInput

# Se aplican con ``fullmatch`` (``DecimalStringField``): sin anclas "^...$", que casarían
# también con un salto de línea final.
QUANTITY_RE = re.compile(r"[0-9]{1,14}(\.[0-9]{1,4})?")
PRICE_RE = re.compile(r"[0-9]{1,16}(\.[0-9]{1,4})?")
DISCOUNT_RE = re.compile(r"[0-9]{1,3}(\.[0-9]{1,2})?")
BOOK_PAGE_SIZE = 100
BOOK_MAX_PAGE_SIZE = 500


def _money(value, currency):
    """Importe con los decimales de la moneda. Si el valor tuviera más (p. ej. un capital
    social guardado antes de un cambio de moneda, que ahora se impide), se devuelve
    exacto, sin redondear, en vez de fallar con un 500."""
    if value is None:
        return None
    try:
        return format_amount(value, currency)
    except ArithmeticError:
        return _plain(value)


def _plain(value) -> str:
    """Decimal sin ceros finales ni exponente ("2", "1.5")."""
    text = f"{value.normalize():f}"
    return text


# --------------------------------------------------------------------------- entrada


class InvoiceLineInputSerializer(StrictFieldsMixin, serializers.Serializer):
    description = serializers.CharField(
        max_length=LINE_DESCRIPTION_MAX_LENGTH, validators=[no_control_chars]
    )
    quantity = DecimalStringField(
        pattern=QUANTITY_RE, hint="solo dígitos, como máximo 14 enteros y 4 decimales"
    )
    unit_price = DecimalStringField(
        pattern=PRICE_RE, hint="solo dígitos, como máximo 16 enteros y 4 decimales"
    )
    # Descuento comercial en factura, en % (tratamiento contable POR VERIFICAR).
    discount_percent = DecimalStringField(
        pattern=DISCOUNT_RE,
        hint="descuento comercial en factura: porcentaje de 0 a 100 con como máximo 2 decimales",
        required=False,
    )
    # Cuenta de ingresos (id, entero de JSON). Sin ella, la cuenta por defecto de la
    # configuración.
    account = JSONIntegerField(
        min_value=1, max_value=MAX_ID, required=False, allow_null=True, default=None
    )


class InvoiceWriteSerializer(StrictFieldsMixin, serializers.Serializer):
    customer = JSONIntegerField(min_value=1, max_value=MAX_ID, required=False)
    issue_date = StrictDateField(required=False, allow_null=True)
    due_date = StrictDateField(required=False, allow_null=True)
    # Fecha de entrega del bien o de fin del servicio (P30); null la quita.
    delivery_date = StrictDateField(required=False, allow_null=True)
    notes = serializers.CharField(
        max_length=NOTES_MAX_LENGTH,
        required=False,
        allow_blank=True,
        validators=[no_control_chars],
    )
    # Idioma del PDF de la factura (decisión del usuario). Al crear, sin indicarlo, el
    # idioma por defecto del servicio.
    language = serializers.ChoiceField(
        choices=InvoiceLanguage.values,
        required=False,
        error_messages={
            "invalid_choice": "Idioma no válido: usa " + ", ".join(InvoiceLanguage.values) + "."
        },
    )
    lines = serializers.ListField(
        child=InvoiceLineInputSerializer(),
        required=False,
        max_length=MAX_INVOICE_LINES,
        error_messages={
            "max_length": f"Una factura admite como máximo {MAX_INVOICE_LINES} líneas."
        },
    )

    def validate_customer(self, customer_id):
        customer = Party.objects.filter(pk=customer_id).first()  # TenantManager
        if customer is None:
            raise serializers.ValidationError("El cliente no existe.")
        return customer

    def validate_lines(self, lines):
        ids = {line["account"] for line in lines if line["account"] is not None}
        accounts = Account.objects.in_bulk(ids) if ids else {}  # solo la empresa activa
        errors = {
            n: {"account": ["La cuenta no existe."]}
            for n, line in enumerate(lines)
            if line["account"] is not None and line["account"] not in accounts
        }
        if errors:
            raise serializers.ValidationError(errors)
        result = []
        for line in lines:
            extra = {}
            if "discount_percent" in line:
                extra["discount_percent"] = line["discount_percent"]
            result.append(
                InvoiceLineInput(
                    description=line["description"],
                    quantity=line["quantity"],
                    unit_price=line["unit_price"],
                    account=None if line["account"] is None else accounts[line["account"]],
                    **extra,
                )
            )
        return result


class InvoiceCreateSerializer(InvoiceWriteSerializer):
    def validate(self, attrs):
        if "customer" not in attrs:
            raise serializers.ValidationError({"customer": ["Este campo es obligatorio."]})
        return attrs


# Versión del borrador que el cliente leyó (control de concurrencia optimista, hallazgo
# menor 5 de la F6). Va en el cuerpo JSON, como el resto de datos de las acciones POST de
# esta API (no hay PUT/PATCH ni cabeceras condicionales; ``expected_total`` de las compras
# ya seguía este patrón). Entero de JSON de 1 a 2^31 - 1 (``PositiveIntegerField``).
MAX_VERSION = 2_147_483_647


def expected_version_field(*, required: bool) -> JSONIntegerField:
    return JSONIntegerField(min_value=1, max_value=MAX_VERSION, required=required)


class InvoiceEditSerializer(InvoiceWriteSerializer):
    # Obligatoria (decisión del usuario: el único cliente es el frontend propio).
    expected_version = expected_version_field(required=True)

    def validate(self, attrs):
        if not set(attrs) - {"expected_version"}:
            raise serializers.ValidationError("Indica al menos un campo que cambiar.")
        return attrs


class InvoiceIssueSerializer(StrictFieldsMixin, serializers.Serializer):
    """Emitir: la versión del borrador que el usuario revisó, obligatoria. Si la fecha del
    borrador cae en un periodo cerrado, ``confirmed_issue_date`` (hoy) confirma el cambio."""

    confirmed_issue_date = StrictDateField(required=False)
    expected_version = expected_version_field(required=True)


class InvoiceDeleteSerializer(StrictFieldsMixin, serializers.Serializer):
    """Borrar un borrador: la versión del borrador que el usuario ve, obligatoria
    (hallazgo bajo 1 de la revisión de seguridad: sin ella se borraría una versión que
    el usuario no ha visto)."""

    expected_version = expected_version_field(required=True)


class InvoiceFilterSerializer(StrictQueryParamsMixin, serializers.Serializer):
    status = serializers.ChoiceField(
        choices=InvoiceStatus.values,
        required=False,
        error_messages={"invalid_choice": "Estado no válido: usa draft o issued."},
    )
    search = StrictCharField(required=False, max_length=200, validators=[no_control_chars])
    customer = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)
    # Fecha de emisión (los borradores sin fecha no entran si se filtra por fecha).
    date_from = StrictDateField(required=False)
    date_to = StrictDateField(required=False)
    page = StrictIntegerField(min_value=1, required=False, error_messages=PAGE_ERRORS)

    def validate(self, attrs):
        start, end = attrs.get("date_from"), attrs.get("date_to")
        if start and end and start > end:
            raise serializers.ValidationError(
                "La fecha inicial (date_from) no puede ser posterior a la final (date_to)."
            )
        return attrs


class InvoicePdfParamsSerializer(StrictQueryParamsMixin, serializers.Serializer):
    """``?inline=1``: ``Content-Disposition: inline`` (verlo en el navegador)."""

    inline = serializers.ChoiceField(
        choices=["0", "1"],
        required=False,
        error_messages={"invalid_choice": "inline admite 0 o 1."},
    )

    def validate_inline(self, value):
        return value == "1"


def _related(model, label):
    """Id de un objeto de la empresa activa (o null para quitarlo)."""

    class _Field(serializers.Field):
        default_error_messages = {"invalid": "Indica el id (entero) o null."}

        def to_internal_value(self, data):
            if isinstance(data, bool) or not isinstance(data, int) or not 1 <= data <= MAX_ID:
                self.fail("invalid")
            obj = model.objects.filter(pk=data).first()  # TenantManager
            if obj is None:
                raise serializers.ValidationError(f"{label} no existe.")
            return obj

    return _Field(required=False, allow_null=True)


class _PrefixField(serializers.Field):
    """Prefijo de cuenta como TEXTO (un número JSON se rechaza) que cumple la regla de los
    prefijos adicionales (``revenue_prefix_problem``; también en el servicio y la base)."""

    default_error_messages = {"invalid": 'Cada prefijo debe ser un texto (p. ej. "75").'}

    def to_internal_value(self, data):
        if not isinstance(data, str) or len(data) > 50:
            self.fail("invalid")
        problem = revenue_prefix_problem(data.strip())
        if problem:
            raise serializers.ValidationError(
                f"El prefijo «{data.strip()}» no es válido: {problem}."
            )
        return data


class InvoicingSettingsWriteSerializer(StrictFieldsMixin, serializers.Serializer):
    sales_journal = _related(Journal, "El diario")
    receivable_account = _related(Account, "La cuenta")
    default_revenue_account = _related(Account, "La cuenta")
    # Prefijos de la clase 7 admitidos además de 70 (salvo 709 y 70x9); [] los quita todos.
    extra_revenue_prefixes = serializers.ListField(
        child=_PrefixField(),
        required=False,
        allow_empty=True,
        max_length=MAX_EXTRA_REVENUE_PREFIXES,
        error_messages={
            "max_length": (
                f"Se admiten como máximo {MAX_EXTRA_REVENUE_PREFIXES} prefijos de ingresos "
                "adicionales."
            )
        },
    )

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Indica al menos un campo que cambiar.")
        return attrs


def _profile_text(name):
    max_length = CompanyFiscalProfile._meta.get_field(name).max_length
    return serializers.CharField(
        max_length=max_length * 2,  # la longitud real, después de recortar, en el servicio
        required=False,
        allow_blank=True,
        trim_whitespace=False,
        validators=[no_control_chars],
    )


class FiscalProfileWriteSerializer(StrictFieldsMixin, serializers.Serializer):
    legal_name = _profile_text("legal_name")
    tax_id = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        trim_whitespace=False,
        validators=[no_control_chars],
    )
    street_address = _profile_text("street_address")
    city = _profile_text("city")
    region = _profile_text("region")
    country = _profile_text("country")
    issuer_type = serializers.ChoiceField(
        choices=IssuerType.values, allow_blank=True, required=False
    )
    legal_form = _profile_text("legal_form")
    share_capital = DecimalStringField(
        pattern=AMOUNT_RE,
        hint="solo dígitos, como máximo 18 enteros y 2 decimales",
        required=False,
        allow_null=True,
    )
    trade_register_number = _profile_text("trade_register_number")
    trade_register_place = _profile_text("trade_register_place")

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Indica al menos un campo que cambiar.")
        return attrs


class BookParamsSerializer(StrictQueryParamsMixin, serializers.Serializer):
    date_from = StrictDateField(required=False)
    date_to = StrictDateField(required=False)
    page = StrictIntegerField(
        min_value=1, max_value=10**9, required=False, default=1, error_messages=PAGE_ERRORS
    )
    page_size = StrictIntegerField(
        min_value=1,
        max_value=BOOK_MAX_PAGE_SIZE,
        required=False,
        default=BOOK_PAGE_SIZE,
        error_messages={"invalid": "El tamaño de página debe ser un entero."},
    )


# --------------------------------------------------------------------------- salida


class InvoiceLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    quantity = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    discount_percent = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceLine
        fields = [
            "line_no",
            "description",
            "quantity",
            "unit_price",
            "discount_percent",
            "account",
            "account_code",
            "account_name",
            "amount",
        ]
        read_only_fields = fields

    def get_quantity(self, line) -> str:
        return _plain(line.quantity)

    def get_unit_price(self, line) -> str:
        return _plain(line.unit_price)

    def get_discount_percent(self, line) -> str:
        return _plain(line.discount_percent)

    def get_amount(self, line) -> str:
        return format_amount(line.amount, line.invoice.currency)


class InvoiceSerializer(serializers.ModelSerializer):
    """Lista. Necesita ``customer`` y ``journal_entry__journal`` con select_related.

    Datos del cliente: en una factura emitida, los de la copia fija; en un borrador, los
    actuales de la ficha (``customer_data_is_snapshot`` lo indica)."""

    total = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    customer_tax_id = serializers.SerializerMethodField()
    customer_data_is_snapshot = serializers.SerializerMethodField()
    journal_entry_number = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = [
            "id",
            "status",
            "number",
            "issue_date",
            "due_date",
            "customer",
            "customer_name",
            "customer_tax_id",
            "customer_data_is_snapshot",
            "currency",
            "total",
            "journal_entry",
            "journal_entry_number",
            "created_at",
            "issued_at",
            "version",
        ]
        read_only_fields = fields

    @staticmethod
    def _issued(invoice) -> bool:
        return invoice.status == InvoiceStatus.ISSUED

    def _customer(self, invoice, snapshot_field, party_field):
        if self._issued(invoice):
            return getattr(invoice, snapshot_field)
        return getattr(invoice.customer, party_field)

    def get_total(self, invoice) -> str:
        return format_amount(invoice.total, invoice.currency)

    def get_customer_name(self, invoice) -> str:
        return self._customer(invoice, "customer_name", "name")

    def get_customer_tax_id(self, invoice) -> str:
        return self._customer(invoice, "customer_tax_id", "tax_id")

    def get_customer_data_is_snapshot(self, invoice) -> bool:
        return self._issued(invoice)

    def get_journal_entry_number(self, invoice) -> str | None:
        return invoice.journal_entry.number if invoice.journal_entry_id else None


class InvoiceInternalListSerializer(InvoiceSerializer):
    recorded_by = serializers.SerializerMethodField()

    class Meta(InvoiceSerializer.Meta):
        fields = [*InvoiceSerializer.Meta.fields, "recorded_by"]
        read_only_fields = fields

    def get_recorded_by(self, invoice):
        actor = invoice.issued_by or invoice.created_by
        known = member_names(self.context, invoice.company_id)
        return known.of(actor).strip() or known.email(actor) or "—"


class InvoiceDetailSerializer(InvoiceSerializer):
    """Detalle con líneas y copia fija (administrador y contador). Necesita además
    ``created_by``, ``issued_by`` y las líneas con su cuenta (prefetch)."""

    lines = serializers.SerializerMethodField()
    customer_address = serializers.SerializerMethodField()
    customer_city = serializers.SerializerMethodField()
    customer_country = serializers.SerializerMethodField()
    customer_kind = serializers.SerializerMethodField()
    issuer_share_capital = serializers.SerializerMethodField()
    created_by_email = serializers.EmailField(source="created_by.email", read_only=True)
    issued_by_email = serializers.EmailField(source="issued_by.email", read_only=True, default=None)
    delivery_notice = serializers.SerializerMethodField()

    class Meta(InvoiceSerializer.Meta):
        fields = [
            *InvoiceSerializer.Meta.fields,
            "delivery_date",
            "delivery_notice",
            "language",
            "notes",
            "fiscal_year",
            "customer_address",
            "customer_city",
            "customer_country",
            "customer_kind",
            "issuer_legal_name",
            "issuer_tax_id",
            "issuer_street_address",
            "issuer_city",
            "issuer_region",
            "issuer_country",
            "issuer_type",
            "issuer_legal_form",
            "issuer_share_capital",
            "issuer_trade_register_number",
            "issuer_trade_register_place",
            "created_by_email",
            "issued_by_email",
            "lines",
        ]
        read_only_fields = fields

    def get_lines(self, invoice) -> list:
        lines = sorted(invoice.lines.all(), key=lambda line: line.line_no)
        for line in lines:
            line.invoice = invoice  # sin consulta por línea para la moneda
        return InvoiceLineSerializer(lines, many=True).data

    def get_customer_address(self, invoice) -> str:
        return self._customer(invoice, "customer_address", "address")

    def get_customer_city(self, invoice) -> str:
        return self._customer(invoice, "customer_city", "city")

    def get_customer_country(self, invoice) -> str:
        return self._customer(invoice, "customer_country", "country")

    def get_customer_kind(self, invoice) -> str:
        return self._customer(invoice, "customer_kind", "kind")

    def get_issuer_share_capital(self, invoice) -> str | None:
        return _money(invoice.issuer_share_capital, invoice.currency)

    def get_delivery_notice(self, invoice) -> dict | None:
        """Aviso no bloqueante de la fecha de entrega (P30; plazo POR VERIFICAR, 8.1):
        ``{"code", "message", "days", "max_days"}`` o null. En un borrador sin fecha de
        emisión se mide hasta hoy."""
        notice = services.delivery_notice(invoice)
        if notice is None:
            return None
        return {
            "code": notice.code,
            "message": notice.message,
            "days": notice.days,
            "max_days": services.MAX_DAYS_DELIVERY_TO_INVOICE,
        }


# Campos que el lector no recibe: la dirección del cliente (D-065 aplicado a la copia
# fija de la factura) y los datos internos (observaciones y emails de usuarios internos;
# decisión del usuario).
VIEWER_HIDDEN_FIELDS = frozenset(
    {"customer_address", "notes", "created_by_email", "issued_by_email"}
)


class InvoiceDetailPublicSerializer(InvoiceDetailSerializer):
    """Detalle del lector: sin ``VIEWER_HIDDEN_FIELDS``."""

    class Meta(InvoiceDetailSerializer.Meta):
        fields = [f for f in InvoiceDetailSerializer.Meta.fields if f not in VIEWER_HIDDEN_FIELDS]
        read_only_fields = fields


def invoice_detail_serializer_class(role: str) -> type[InvoiceDetailSerializer]:
    # Una sola tabla de roles para lo oculto: dirección y datos internos van juntos.
    if (
        role in permissions.VIEW_CUSTOMER_ADDRESS_ROLES
        and role in permissions.VIEW_INTERNAL_DATA_ROLES
        and can_see_internal_user_emails(role)
    ):
        return InvoiceDetailSerializer
    return InvoiceDetailPublicSerializer
