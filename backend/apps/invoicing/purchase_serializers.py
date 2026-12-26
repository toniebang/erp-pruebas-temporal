"""Serializers de la API de facturas de compra (función 6b): solo forma y traducción a los
servicios; entrada estricta como en ventas (``apps.invoicing.serializers``): importes como
texto decimal, fechas AAAA-MM-DD, campos desconocidos -> 400, un proveedor o una cuenta de
otra empresa dan el mismo error que uno inexistente."""

from rest_framework import serializers

from apps.accounting.models import Account, Journal
from apps.accounting.reports import format_amount
from apps.accounting.serializers import StrictDateField, amount_field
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

from . import permissions
from .purchase_models import (
    MAX_EXTRA_EXPENSE_PREFIXES,
    MAX_PURCHASE_INVOICE_LINES,
    SUPPLIER_NUMBER_MAX_LENGTH,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseInvoiceStatus,
    expense_prefix_problem,
)
from .serializers import (
    BookParamsSerializer,
    InvoiceLineInputSerializer,
    _plain,
    _related,
    expected_version_field,
)
from .services import InvoiceLineInput

NOTES_MAX_LENGTH = PurchaseInvoice._meta.get_field("notes").max_length


class PurchaseInvoiceWriteSerializer(StrictFieldsMixin, serializers.Serializer):
    supplier = JSONIntegerField(min_value=1, max_value=MAX_ID, required=False)
    # Longitud real (tras recortar) en el servicio; aquí un tope holgado. Solo texto: el
    # número del proveedor es el justificante y la clave de duplicados (1.10 ≠ 1.1).
    supplier_invoice_number = StrictCharField(
        max_length=SUPPLIER_NUMBER_MAX_LENGTH * 2,
        required=False,
        trim_whitespace=False,
        validators=[no_control_chars],
    )
    supplier_invoice_date = StrictDateField(required=False)
    registration_date = StrictDateField(required=False, allow_null=True)
    due_date = StrictDateField(required=False, allow_null=True)
    notes = serializers.CharField(
        max_length=NOTES_MAX_LENGTH,
        required=False,
        allow_blank=True,
        validators=[no_control_chars],
    )
    # Base sin IVA que figura en la factura del proveedor (hasta la función 7), como texto
    # decimal (los decimales de la moneda los comprueba el servicio).
    supplier_total = amount_field(
        required=False,
        help_text=(
            "Base sin IVA de la factura del proveedor (hasta la función 7); debe coincidir "
            "con la suma de las líneas para registrar."
        ),
    )
    lines = serializers.ListField(
        child=InvoiceLineInputSerializer(),
        required=False,
        max_length=MAX_PURCHASE_INVOICE_LINES,
        error_messages={
            "max_length": (
                f"Una factura de compra admite como máximo {MAX_PURCHASE_INVOICE_LINES} líneas."
            )
        },
    )

    def validate_supplier(self, supplier_id):
        supplier = Party.objects.filter(pk=supplier_id).first()  # TenantManager
        if supplier is None:
            raise serializers.ValidationError("El proveedor no existe.", code="not_found")
        return supplier

    def validate_lines(self, lines):
        ids = {line["account"] for line in lines if line["account"] is not None}
        accounts = Account.objects.in_bulk(ids) if ids else {}  # solo la empresa activa
        errors = {
            n: {"account": ["La cuenta no existe."]}
            for n, line in enumerate(lines)
            if line["account"] is not None and line["account"] not in accounts
        }
        if errors:
            raise serializers.ValidationError(errors, code="not_found")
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


class PurchaseInvoiceCreateSerializer(PurchaseInvoiceWriteSerializer):
    def validate(self, attrs):
        missing = {
            name: ["Este campo es obligatorio."]
            for name in (
                "supplier",
                "supplier_invoice_number",
                "supplier_invoice_date",
                "supplier_total",
            )
            if name not in attrs
        }
        if missing:
            raise serializers.ValidationError(missing, code="required")
        return attrs


class PurchaseInvoiceEditSerializer(PurchaseInvoiceWriteSerializer):
    # Versión del borrador que el cliente leyó: obligatoria (como en ventas).
    expected_version = expected_version_field(required=True)

    def validate(self, attrs):
        if not set(attrs) - {"expected_version"}:
            raise serializers.ValidationError("Indica al menos un campo que cambiar.")
        return attrs


class PreviewLineSerializer(InvoiceLineInputSerializer):
    description = None
    account = None


class PurchasePreviewSerializer(StrictFieldsMixin, serializers.Serializer):
    lines = serializers.ListField(
        child=PreviewLineSerializer(), max_length=MAX_PURCHASE_INVOICE_LINES
    )


class PurchaseRegisterSerializer(StrictFieldsMixin, serializers.Serializer):
    confirmed_posting_date = StrictDateField(required=False)
    # Obligatoria: la versión del borrador que el usuario revisó en el diálogo.
    expected_version = expected_version_field(required=True)
    expected_total = amount_field(required=False)


class PurchaseDeleteSerializer(StrictFieldsMixin, serializers.Serializer):
    """Borrar un borrador: la versión es obligatoria (como en ventas)."""

    expected_version = expected_version_field(required=True)


class PurchaseInvoiceFilterSerializer(StrictQueryParamsMixin, serializers.Serializer):
    search = StrictCharField(required=False, max_length=200, validators=[no_control_chars])
    status = serializers.ChoiceField(
        choices=PurchaseInvoiceStatus.values,
        required=False,
        error_messages={"invalid_choice": "Estado no válido: usa draft o registered."},
    )
    supplier = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)
    # Fecha de registro (los borradores sin fecha no entran si se filtra por fecha).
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


class _ExpensePrefixField(serializers.Field):
    """Prefijo de cuenta como TEXTO que cumple la regla de los prefijos de gasto."""

    default_error_messages = {"invalid": 'Cada prefijo debe ser un texto (p. ej. "64").'}

    def to_internal_value(self, data):
        if not isinstance(data, str) or len(data) > 50:
            self.fail("invalid")
        problem = expense_prefix_problem(data.strip())
        if problem:
            raise serializers.ValidationError(
                f"El prefijo «{data.strip()}» no es válido: {problem}."
            )
        return data


class PurchasingSettingsWriteSerializer(StrictFieldsMixin, serializers.Serializer):
    purchase_journal = _related(Journal, "El diario")
    payable_account = _related(Account, "La cuenta")
    default_expense_account = _related(Account, "La cuenta")
    extra_expense_prefixes = serializers.ListField(
        child=_ExpensePrefixField(),
        required=False,
        allow_empty=True,
        max_length=MAX_EXTRA_EXPENSE_PREFIXES,
        error_messages={
            "max_length": (
                f"Se admiten como máximo {MAX_EXTRA_EXPENSE_PREFIXES} prefijos de gasto "
                "adicionales."
            )
        },
    )

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Indica al menos un campo que cambiar.")
        return attrs


# --------------------------------------------------------------------------- salida


class PurchaseInvoiceLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    quantity = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    discount_percent = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseInvoiceLine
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


class PurchaseInvoiceSerializer(serializers.ModelSerializer):
    """Lista. Necesita ``supplier`` y ``journal_entry__journal`` con select_related.
    Datos del proveedor: en una registrada, la copia fija; en un borrador, la ficha."""

    total = serializers.SerializerMethodField()
    supplier_total = serializers.SerializerMethodField()
    supplier_name = serializers.SerializerMethodField()
    supplier_tax_id = serializers.SerializerMethodField()
    supplier_data_is_snapshot = serializers.SerializerMethodField()
    journal_entry_number = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseInvoice
        fields = [
            "id",
            "status",
            "number",
            "supplier_invoice_number",
            "supplier_invoice_date",
            "registration_date",
            "due_date",
            "supplier",
            "supplier_name",
            "supplier_tax_id",
            "supplier_data_is_snapshot",
            "currency",
            "total",
            "supplier_total",
            "journal_entry",
            "journal_entry_number",
            "created_at",
            "registered_at",
            "version",
        ]
        read_only_fields = fields

    @staticmethod
    def _registered(invoice) -> bool:
        return invoice.status == PurchaseInvoiceStatus.REGISTERED

    def _supplier(self, invoice, snapshot_field, party_field):
        if self._registered(invoice):
            return getattr(invoice, snapshot_field)
        return getattr(invoice.supplier, party_field)

    def get_total(self, invoice) -> str:
        return format_amount(invoice.total, invoice.currency)

    def get_supplier_total(self, invoice) -> str:
        return format_amount(invoice.supplier_total, invoice.currency)

    def get_supplier_name(self, invoice) -> str:
        return self._supplier(invoice, "supplier_name", "name")

    def get_supplier_tax_id(self, invoice) -> str:
        return self._supplier(invoice, "supplier_tax_id", "tax_id")

    def get_supplier_data_is_snapshot(self, invoice) -> bool:
        return self._registered(invoice)

    def get_journal_entry_number(self, invoice) -> str | None:
        return invoice.journal_entry.number if invoice.journal_entry_id else None


class PurchaseInvoiceInternalListSerializer(PurchaseInvoiceSerializer):
    recorded_by = serializers.SerializerMethodField()

    class Meta(PurchaseInvoiceSerializer.Meta):
        fields = [*PurchaseInvoiceSerializer.Meta.fields, "recorded_by"]
        read_only_fields = fields

    def get_recorded_by(self, invoice):
        actor = invoice.registered_by or invoice.created_by
        known = member_names(self.context, invoice.company_id)
        return known.of(actor).strip() or known.email(actor) or "—"


class PurchaseInvoiceDetailSerializer(PurchaseInvoiceSerializer):
    """Detalle con líneas y copia fija (administrador y contador)."""

    lines = serializers.SerializerMethodField()
    supplier_address = serializers.SerializerMethodField()
    supplier_city = serializers.SerializerMethodField()
    supplier_country = serializers.SerializerMethodField()
    supplier_kind = serializers.SerializerMethodField()
    created_by_email = serializers.EmailField(source="created_by.email", read_only=True)
    registered_by_email = serializers.EmailField(
        source="registered_by.email", read_only=True, default=None
    )

    class Meta(PurchaseInvoiceSerializer.Meta):
        fields = [
            *PurchaseInvoiceSerializer.Meta.fields,
            "notes",
            "fiscal_year",
            "supplier_address",
            "supplier_city",
            "supplier_country",
            "supplier_kind",
            "created_by_email",
            "registered_by_email",
            "lines",
        ]
        read_only_fields = fields

    def get_lines(self, invoice) -> list:
        lines = sorted(invoice.lines.all(), key=lambda line: line.line_no)
        for line in lines:
            line.invoice = invoice  # sin consulta por línea para la moneda
        return PurchaseInvoiceLineSerializer(lines, many=True).data

    def get_supplier_address(self, invoice) -> str:
        return self._supplier(invoice, "supplier_address", "address")

    def get_supplier_city(self, invoice) -> str:
        return self._supplier(invoice, "supplier_city", "city")

    def get_supplier_country(self, invoice) -> str:
        return self._supplier(invoice, "supplier_country", "country")

    def get_supplier_kind(self, invoice) -> str:
        return self._supplier(invoice, "supplier_kind", "kind")


# Lo que el lector no recibe: dirección del proveedor (D-065/D-079), observaciones
# (D-087) y emails de usuarios internos (D-093).
VIEWER_HIDDEN_FIELDS = frozenset(
    {"supplier_address", "notes", "created_by_email", "registered_by_email"}
)


class PurchaseInvoiceDetailPublicSerializer(PurchaseInvoiceDetailSerializer):
    class Meta(PurchaseInvoiceDetailSerializer.Meta):
        fields = [
            f for f in PurchaseInvoiceDetailSerializer.Meta.fields if f not in VIEWER_HIDDEN_FIELDS
        ]
        read_only_fields = fields


def purchase_invoice_detail_serializer_class(role: str):
    if (
        role in permissions.VIEW_SUPPLIER_ADDRESS_ROLES
        and role in permissions.VIEW_INTERNAL_DATA_ROLES
        and can_see_internal_user_emails(role)
    ):
        return PurchaseInvoiceDetailSerializer
    return PurchaseInvoiceDetailPublicSerializer


class PurchaseBookParamsSerializer(BookParamsSerializer):
    search = StrictCharField(required=False, max_length=200, validators=[no_control_chars])
