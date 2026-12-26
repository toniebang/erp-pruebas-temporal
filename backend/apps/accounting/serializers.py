"""Serializers de la API de contabilidad: solo validación de forma y traducción a los
servicios. Las reglas contables están en ``services``.

Entrada estricta:
- Se rechazan los campos desconocidos (un error tipográfico no se ignora en silencio).
- Los textos libres (nombres, conceptos, justificantes) no admiten caracteres de control
  ni de formato Unicode (``apps.core.text``); el servicio lo vuelve a comprobar.
- Los importes y tipos de cambio se envían como TEXTO decimal ("1000", "12.50"): un
  número JSON se rechaza, porque un número con decimales llega a Python como float
  (regla 1) y aceptar solo los enteros haría la API incoherente.
"""

import datetime
import re
from decimal import Decimal

from rest_framework import serializers

from apps.core.fields import (  # noqa: F401  (reexportados: los usan otras apps y pruebas)
    DATE_ERRORS,
    DATE_RE,
    INTEGER_RE,
    MAX_ID,
    PAGE_ERRORS,
    EmptyBodySerializer,
    JSONIntegerField,
    NoQueryParamsSerializer,
    QueryBooleanField,
    StrictBooleanField,
    StrictCharField,
    StrictDateField,
    StrictFieldsMixin,
    StrictIntegerField,
    StrictQueryParamsMixin,
)
from apps.core.models import Currency
from apps.core.permissions import InternalUserEmailsMixin
from apps.core.text import no_control_chars
from apps.parties.models import Party

from . import exports, reports
from .models import (
    DOCUMENT_REFERENCE_MAX_LENGTH,
    JOURNAL_CODE_REGEX,
    MAX_ENTRY_LINES,
    Account,
    AccountingPeriod,
    FiscalYear,
    Journal,
    JournalEntry,
    JournalEntryLine,
    PeriodStatus,
    PeriodStatusChange,
    format_entry_number,
)
from .services import LineInput

# Se aplican con ``fullmatch`` (``DecimalStringField``): "$" sola también casaría antes
# de un salto de línea final ("1000\n"); se escriben sin anclas.
AMOUNT_RE = re.compile(r"[0-9]{1,18}(\.[0-9]{1,2})?")
RATE_RE = re.compile(r"[0-9]{1,10}(\.[0-9]{1,8})?")
# Importe negativo bien formado (con el signo menos ASCII o el Unicode U+2212).
NEGATIVE_RE = re.compile(r"[-\u2212][0-9]{1,18}(\.[0-9]{1,10})?")


class DecimalStringField(serializers.Field):
    """Decimal enviado como texto, sin signo, exponente ni espacios. El patrón se aplica
    a TODO el texto (``fullmatch``): un salto de línea final no se admite. Con
    ``explain_negative`` (líneas de asiento), un importe negativo tiene su propio mensaje:
    los negativos solo los genera la corrección (storno) de un asiento, nunca la entrada
    manual."""

    default_error_messages = {
        "not_string": 'Envía el importe como texto (p. ej. "1000.50"), no como número.',
        "invalid": "Importe no válido: {hint}.",
        "negative": (
            "Los importes negativos no se admiten al registrar un asiento: solo los genera "
            "la corrección (storno) de un asiento. Para anular un asiento, usa «Revertir»."
        ),
    }

    def __init__(self, *, pattern: re.Pattern, hint: str, explain_negative: bool = False, **kwargs):
        self.pattern = pattern
        self.hint = hint
        # Importes de las líneas de un asiento: un negativo se explica (storno).
        self.explain_negative = explain_negative
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("not_string")
        if not self.pattern.fullmatch(data):
            if self.explain_negative and NEGATIVE_RE.fullmatch(data):
                self.fail("negative")
            self.fail("invalid", hint=self.hint)
        return Decimal(data)

    def to_representation(self, value):
        return str(value)


def amount_field(**kwargs):
    return DecimalStringField(
        pattern=AMOUNT_RE, hint="solo dígitos, como máximo 18 enteros y 2 decimales", **kwargs
    )


# --------------------------------------------------------------------------- cuentas


# Tope de ``page_size`` en ``GET accounts/`` (por defecto, 50 como el resto de la API).
ACCOUNT_MAX_PAGE_SIZE = 500


class AccountSerializer(serializers.ModelSerializer):
    """Necesita el queryset de ``AccountViewSet.get_queryset`` (``has_children`` y
    ``has_entries`` anotados y ``parent`` con select_related): sin consultas por cuenta."""

    parent_code = serializers.CharField(source="parent.code", default=None, read_only=True)
    has_entries = serializers.BooleanField(
        read_only=True, help_text="Tiene alguna línea de asiento (también de reversiones)."
    )
    accepts_entries = serializers.SerializerMethodField(
        help_text="Admite movimientos ahora: activa, no solo de agrupación y sin subcuentas."
    )

    class Meta:
        model = Account
        fields = [
            "id",
            "code",
            "name",
            "parent",
            "parent_code",
            "is_active",
            "allows_posting",
            "requires_party",
            "accepts_entries",
            "has_entries",
            "created_at",
        ]
        read_only_fields = fields

    def get_accepts_entries(self, account) -> bool:
        return account.is_active and account.allows_posting and not account.has_children


class AccountCreateSerializer(StrictFieldsMixin, serializers.Serializer):
    code = serializers.RegexField(
        r"^[0-9]+$",
        max_length=20,
        error_messages={"invalid": "El código solo puede contener dígitos."},
    )
    name = serializers.CharField(max_length=200, validators=[no_control_chars])
    # Por defecto la cuenta admite movimientos; false: solo de agrupación.
    allows_posting = StrictBooleanField(required=False, default=True)
    # Por defecto las líneas no llevan tercero; true: todas lo llevan (solo admin).
    requires_party = StrictBooleanField(required=False, default=False)


class AccountRenameSerializer(StrictFieldsMixin, serializers.Serializer):
    name = serializers.CharField(max_length=200, validators=[no_control_chars])


class AccountFilterSerializer(serializers.Serializer):
    code_prefix = serializers.RegexField(
        r"^[0-9]+\Z",
        max_length=20,
        # Estricto: " 4" no es "4" (DRF recorta por defecto).
        trim_whitespace=False,
        required=False,
        error_messages={"invalid": "El prefijo solo puede contener dígitos."},
    )
    is_active = serializers.BooleanField(required=False, allow_null=True, default=None)
    # Código que empieza por el texto o nombre que lo contiene; vacío = sin filtro.
    search = serializers.CharField(
        max_length=200, required=False, allow_blank=True, validators=[no_control_chars]
    )
    # Lo aplica ``AccountPagination``; aquí solo se valida (fuera de rango -> 400).
    page_size = StrictIntegerField(
        min_value=1,
        max_value=ACCOUNT_MAX_PAGE_SIZE,
        required=False,
        error_messages={
            "invalid": "page_size debe ser un entero.",
            "min_value": "page_size debe ser al menos 1.",
            "max_value": f"page_size no puede ser mayor que {ACCOUNT_MAX_PAGE_SIZE}.",
        },
    )


class ChartTemplateLoadSerializer(StrictFieldsMixin, serializers.Serializer):
    """Carga de la plantilla del plan de cuentas. El idioma lo valida el servicio contra
    los idiomas del archivo de la plantilla."""

    language = serializers.RegexField(
        r"^[a-z]{2}$",
        required=False,
        default="es",
        error_messages={"invalid": "El idioma es un código de 2 letras minúsculas (p. ej. es)."},
    )


# --------------------------------------------------------------------------- diarios


class JournalSerializer(serializers.ModelSerializer):
    class Meta:
        model = Journal
        fields = ["id", "code", "name", "is_active", "created_at"]
        read_only_fields = fields


class JournalCreateSerializer(StrictFieldsMixin, serializers.Serializer):
    # Se admiten minúsculas y el servicio las pasa a mayúsculas (VEN, OD, BAN1).
    code = serializers.RegexField(
        JOURNAL_CODE_REGEX.replace("A-Z", "A-Za-z"),
        max_length=5,
        error_messages={
            "invalid": "El código del diario tiene de 2 a 5 letras mayúsculas o dígitos "
            "y empieza por letra."
        },
    )
    name = serializers.CharField(max_length=100, validators=[no_control_chars])


class JournalRenameSerializer(StrictFieldsMixin, serializers.Serializer):
    name = serializers.CharField(max_length=100, validators=[no_control_chars])


# --------------------------------------------------------------------------- asientos


class LineOutputSerializer(serializers.ModelSerializer):
    """Necesita las líneas con ``account`` y ``party`` en select_related."""

    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    party_code = serializers.CharField(source="party.code", default=None, read_only=True)
    party_name = serializers.CharField(source="party.name", default=None, read_only=True)

    class Meta:
        model = JournalEntryLine
        fields = [
            "line_no",
            "account",
            "account_code",
            "account_name",
            "debit",
            "credit",
            "description",
            "currency",
            "amount_currency",
            "exchange_rate",
            "party",
            "party_code",
            "party_name",
        ]
        read_only_fields = fields


# Origen de un asiento (campo ``source`` de ``EntrySerializer``); null = manual o reversión.
ENTRY_SOURCE_SALES_INVOICE = "sales_invoice"
ENTRY_SOURCE_PURCHASE_INVOICE = "purchase_invoice"


class EntrySerializer(serializers.ModelSerializer):
    """Necesita el queryset de ``JournalEntryViewSet.get_queryset`` (journal y
    reversal_of con select_related; reversed_by_*, total_debit, total_credit y source
    anotados): sin consultas por asiento."""

    number = serializers.CharField(read_only=True)
    journal_code = serializers.CharField(source="journal.code", read_only=True)
    reversal_of_number = serializers.SerializerMethodField()
    reversed_by = serializers.IntegerField(source="reversed_by_id", read_only=True, default=None)
    reversed_by_number = serializers.SerializerMethodField()
    # Texto decimal con los decimales del modelo ("1000.00"), como Debe/Haber de las líneas.
    total_debit = serializers.DecimalField(
        max_digits=JournalEntryLine._meta.get_field("debit").max_digits,
        decimal_places=JournalEntryLine._meta.get_field("debit").decimal_places,
        coerce_to_string=True,
        read_only=True,
    )
    total_credit = serializers.DecimalField(
        max_digits=JournalEntryLine._meta.get_field("credit").max_digits,
        decimal_places=JournalEntryLine._meta.get_field("credit").decimal_places,
        coerce_to_string=True,
        read_only=True,
    )
    source = serializers.CharField(
        read_only=True,
        allow_null=True,
        help_text='"sales_invoice", "purchase_invoice" o null (manual o reversión).',
    )

    class Meta:
        model = JournalEntry
        fields = [
            "id",
            "number",
            "registration_number",
            # Ejercicio del asiento: el número de registro vuelve a 1 en cada uno (0021).
            "fiscal_year",
            "journal",
            "journal_code",
            "year",
            "sequence_number",
            "date",
            "description",
            "document_reference",
            "document_date",
            "line_count",
            "reversal_of",
            "reversal_of_number",
            "reversed_by",
            "reversed_by_number",
            "total_debit",
            "total_credit",
            "source",
            "created_at",
        ]
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.is_partial:
            data["is_partial"] = True
        if getattr(instance, "has_partials", False):
            data["has_partials"] = True
        if instance.operation_date:
            data["operation_date"] = instance.operation_date.isoformat()
        return data

    def get_reversal_of_number(self, entry) -> str | None:
        return entry.reversal_of.number if entry.reversal_of_id else None

    def get_reversed_by_number(self, entry) -> str | None:
        if entry.reversed_by_id is None:
            return None
        # La reversión está siempre en el diario del original (lo exige la base).
        return format_entry_number(
            entry.journal.code, entry.reversed_by_year, entry.reversed_by_sequence_number
        )


class EntryDetailSerializer(InternalUserEmailsMixin, EntrySerializer):
    """El lector no recibe ``created_by_email`` (decisión del usuario; necesita la
    petición en el contexto)."""

    internal_user_email_fields = ("created_by_email",)
    lines = LineOutputSerializer(many=True, read_only=True)
    created_by_email = serializers.EmailField(source="created_by.email", read_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.reversal_of_id:
            for line, raw in zip(instance.lines.all(), data["lines"], strict=True):
                if line.original_line_no:
                    raw["original_line_no"] = line.original_line_no
        elif data.get("has_partials"):
            history = {}
            used = {}
            for line in (
                JournalEntryLine.objects.filter(entry__reversal_of=instance)
                .select_related("entry__journal")
                .order_by("entry__posting_number", "line_no")
            ):
                history.setdefault(
                    line.entry_id,
                    {
                        "id": line.entry_id,
                        "number": line.entry.number,
                        "date": line.entry.date.isoformat(),
                    },
                )
                n = line.original_line_no
                used[n] = used.get(n, Decimal(0)) - line.debit - line.credit
            data["corrections"] = list(history.values())
            for raw in data["lines"]:
                amount = Decimal(raw["debit"]) + Decimal(raw["credit"])
                raw["remaining"] = str(amount - used.get(raw["line_no"], Decimal(0)))
        return data

    class Meta(EntrySerializer.Meta):
        fields = [*EntrySerializer.Meta.fields, "created_by_email", "lines"]
        read_only_fields = fields


class LineInputSerializer(StrictFieldsMixin, serializers.Serializer):
    """Línea de asiento. Debe y Haber siempre en la moneda base de la empresa.

    Moneda extranjera (opcional, los tres juntos): ``currency``, ``amount_currency``
    (importe en esa moneda) y ``exchange_rate`` = unidades de moneda BASE por una unidad
    de la moneda extranjera, es decir, importe en moneda base ≈ amount_currency ×
    exchange_rate. Ejemplo en una empresa en EUR: 100000 XAF a 0.00152449 → 152.45 EUR.
    Son informativos: no se valida esa coherencia ni su redondeo (POR VERIFICAR,
    art. 50-58 AUDCIF); el cuadre se comprueba en moneda base.
    """

    account = JSONIntegerField(min_value=1, max_value=MAX_ID)
    debit = amount_field(required=False, default=Decimal("0"), explain_negative=True)
    credit = amount_field(required=False, default=Decimal("0"), explain_negative=True)
    description = serializers.CharField(
        max_length=255, required=False, allow_blank=True, validators=[no_control_chars]
    )
    currency = serializers.ChoiceField(Currency.choices, required=False, allow_null=True)
    amount_currency = amount_field(required=False, allow_null=True, explain_negative=True)
    exchange_rate = DecimalStringField(
        pattern=RATE_RE,
        hint="solo dígitos, como máximo 10 enteros y 8 decimales",
        required=False,
        allow_null=True,
    )
    # Tercero (función 5): id de un tercero de la empresa activa. Obligatorio si la cuenta
    # lo exige y prohibido si no (lo comprueba el servicio).
    party = JSONIntegerField(
        min_value=1, max_value=MAX_ID, required=False, allow_null=True, default=None
    )


class EntryCreateSerializer(StrictFieldsMixin, serializers.Serializer):
    operation_date = serializers.DateField(input_formats=["iso-8601"], required=False)
    journal = JSONIntegerField(min_value=1, max_value=MAX_ID)
    date = serializers.DateField(input_formats=["iso-8601"])
    description = serializers.CharField(max_length=255, validators=[no_control_chars])
    # Justificante: referencia obligatoria (sin espacios alrededor, no vacía); fecha
    # opcional. Que ninguna fecha sea posterior a hoy lo comprueba el servicio.
    document_reference = serializers.CharField(
        max_length=DOCUMENT_REFERENCE_MAX_LENGTH, validators=[no_control_chars]
    )
    document_date = serializers.DateField(
        input_formats=["iso-8601"], required=False, allow_null=True, default=None
    )
    lines = serializers.ListField(
        child=LineInputSerializer(),
        min_length=2,
        max_length=MAX_ENTRY_LINES,
        error_messages={
            "min_length": "Un asiento necesita al menos dos líneas.",
            "max_length": f"Un asiento admite como máximo {MAX_ENTRY_LINES} líneas.",
        },
    )

    def validate_journal(self, journal_id):
        """Diario de la empresa activa. Uno de otra empresa da el mismo error que uno
        inexistente (no se revela su existencia)."""
        journal = Journal.objects.filter(pk=journal_id).first()  # TenantManager
        if journal is None:
            raise serializers.ValidationError("El diario no existe.")
        return journal

    def validate_lines(self, lines):
        """Resuelve las cuentas y los terceros de la empresa activa en una consulta cada
        uno. Una cuenta o un tercero de otra empresa da el mismo error que uno inexistente
        (no se revela su existencia)."""
        ids = {line["account"] for line in lines}
        accounts = Account.objects.in_bulk(ids)  # TenantManager: solo la empresa activa
        party_ids = {line["party"] for line in lines if line["party"] is not None}
        parties = Party.objects.in_bulk(party_ids) if party_ids else {}
        errors = {}
        for n, line in enumerate(lines):
            if line["account"] not in accounts:
                errors.setdefault(n, {})["account"] = ["La cuenta no existe."]
            if line["party"] is not None and line["party"] not in parties:
                errors.setdefault(n, {})["party"] = ["El tercero no existe."]
        if errors:
            raise serializers.ValidationError(errors)
        return [
            LineInput(
                account=accounts[line["account"]],
                debit=line["debit"],
                credit=line["credit"],
                description=line.get("description", ""),
                currency=line.get("currency"),
                amount_currency=line.get("amount_currency"),
                exchange_rate=line.get("exchange_rate"),
                party=None if line["party"] is None else parties[line["party"]],
            )
            for line in lines
        ]


class StornoAllocationSerializer(StrictFieldsMixin, serializers.Serializer):
    line_no = JSONIntegerField(min_value=1, max_value=MAX_ENTRY_LINES)
    amount = amount_field()


class EntryReverseSerializer(StrictFieldsMixin, serializers.Serializer):
    allocations = StornoAllocationSerializer(
        many=True, required=False, min_length=2, max_length=MAX_ENTRY_LINES
    )
    previous_corrections = JSONIntegerField(min_value=0, max_value=MAX_ID, required=False)

    def validate_allocations(self, value):
        selected = {item["line_no"]: item["amount"] for item in value}
        if len(selected) != len(value):
            raise serializers.ValidationError("No se puede repetir una línea de origen.")
        return selected

    # Fecha obligatoria (decisión del usuario): sin "hoy" implícito, el usuario elige
    # la fecha contable de la reversión.
    date = serializers.DateField(input_formats=["iso-8601"])
    description = serializers.CharField(
        max_length=255, required=False, allow_blank=True, validators=[no_control_chars]
    )
    # Justificante propio de la reversión (decisión del usuario): obligatorio, sin valor
    # por defecto (la interfaz propondrá "Corrección de {número}").
    document_reference = serializers.CharField(
        max_length=DOCUMENT_REFERENCE_MAX_LENGTH, validators=[no_control_chars]
    )
    document_date = serializers.DateField(
        input_formats=["iso-8601"], required=False, allow_null=True, default=None
    )


# --------------------------------------------------------------------------- informes


class PeriodParamsSerializer(StrictQueryParamsMixin, serializers.Serializer):
    """Periodo de un informe. Valores por defecto (en el servicio): ``date_to`` hoy en
    Africa/Malabo y ``date_from`` el 1 de enero de ese año. El servicio rechaza
    ``date_from`` > ``date_to``."""

    date_from = StrictDateField(required=False)
    date_to = StrictDateField(required=False)


PAGE_SIZE_ERRORS = {"invalid": "El tamaño de página debe ser un entero."}
MAX_PAGE = 10**9


class GeneralJournalParamsSerializer(PeriodParamsSerializer):
    search = StrictCharField(required=False, max_length=200, validators=[no_control_chars])
    order = serializers.ChoiceField(
        choices=list(reports.GENERAL_JOURNAL_ORDERS),
        required=False,
        default=reports.ORDER_DATE,
        error_messages={"invalid_choice": "Orden no válido: usa date o registration."},
    )
    page = StrictIntegerField(
        min_value=1, max_value=MAX_PAGE, required=False, default=1, error_messages=PAGE_ERRORS
    )
    page_size = StrictIntegerField(
        min_value=1,
        max_value=reports.GENERAL_JOURNAL_MAX_PAGE_SIZE,
        required=False,
        default=reports.GENERAL_JOURNAL_PAGE_SIZE,
        error_messages=PAGE_SIZE_ERRORS,
    )


class FinancialStatementsParamsSerializer(StrictQueryParamsMixin, serializers.Serializer):
    fiscal_year = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        error_messages={
            "required": "Indica el ejercicio.",
            "invalid": "El id del ejercicio debe ser un entero.",
        },
    )
    language = serializers.ChoiceField(
        choices=["es", "fr", "en"],
        required=False,
        default="es",
        error_messages={"invalid_choice": "Idioma no válido: usa es, fr o en."},
    )


class StatementNoteInputSerializer(StrictFieldsMixin, serializers.Serializer):
    """Texto de una nota (o la declaración, sin texto). Lo demás lo comprueba el servicio."""

    section = StrictCharField(max_length=4)
    version = JSONIntegerField(min_value=0, max_value=2**31 - 2)
    text = StrictCharField(required=False, default="", allow_blank=True, max_length=20000)
    declared = StrictBooleanField(required=False, default=False)
    basis = StrictCharField(required=False, default="", allow_blank=True, max_length=64)


class FinancialStatementsExportParamsSerializer(FinancialStatementsParamsSerializer):
    # No ``format``: DRF reserva ese nombre para elegir el formato de la respuesta.
    file_type = serializers.ChoiceField(
        choices=["pdf", "xlsx"],
        error_messages={
            "required": "Indica el formato: pdf o xlsx.",
            "invalid_choice": "Formato no válido: usa pdf o xlsx.",
        },
    )
    include_zero = QueryBooleanField(required=False, default=False)


class LedgerParamsSerializer(PeriodParamsSerializer):
    account = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        required=False,
        error_messages={"invalid": "El id de la cuenta debe ser un entero."},
    )
    account_code = serializers.RegexField(
        r"^[0-9]+\Z",
        max_length=20,
        # Estricto: " 4" no es "4" (DRF recorta por defecto).
        trim_whitespace=False,
        required=False,
        error_messages={"invalid": "El código de la cuenta solo puede contener dígitos."},
    )
    page = StrictIntegerField(
        min_value=1, max_value=MAX_PAGE, required=False, default=1, error_messages=PAGE_ERRORS
    )
    page_size = StrictIntegerField(
        min_value=1,
        max_value=reports.LEDGER_MAX_PAGE_SIZE,
        required=False,
        default=reports.LEDGER_PAGE_SIZE,
        error_messages=PAGE_SIZE_ERRORS,
    )

    def validate(self, attrs):
        if ("account" in attrs) == ("account_code" in attrs):
            raise serializers.ValidationError(
                "Indica la cuenta por id (account) o por código (account_code), no ambos."
            )
        return attrs


class TrialBalanceParamsSerializer(PeriodParamsSerializer):
    include_zero = QueryBooleanField(required=False, default=False)
    max_level = StrictIntegerField(
        min_value=1,
        max_value=reports.MAX_ACCOUNT_LEVEL,
        required=False,
        error_messages={"invalid": "max_level debe ser un entero (número de dígitos)."},
    )


class ExportParamsMixin(serializers.Serializer):
    """Exportación CSV: idioma de encabezados y metadatos (español por defecto). Sin
    ``page`` ni ``page_size``: se exporta todo el periodo."""

    language = serializers.ChoiceField(
        choices=list(exports.LANGUAGES),
        required=False,
        default=exports.DEFAULT_LANGUAGE,
        error_messages={"invalid_choice": "Idioma no válido: usa es, fr o en."},
    )


class GeneralJournalExportParamsSerializer(ExportParamsMixin, PeriodParamsSerializer):
    order = serializers.ChoiceField(
        choices=list(reports.GENERAL_JOURNAL_ORDERS),
        required=False,
        default=reports.ORDER_DATE,
        error_messages={"invalid_choice": "Orden no válido: usa date o registration."},
    )


class LedgerExportParamsSerializer(ExportParamsMixin, PeriodParamsSerializer):
    account = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        required=False,
        error_messages={"invalid": "El id de la cuenta debe ser un entero."},
    )
    account_code = serializers.RegexField(
        r"^[0-9]+\Z",
        max_length=20,
        trim_whitespace=False,
        required=False,
        error_messages={"invalid": "El código de la cuenta solo puede contener dígitos."},
    )

    validate = LedgerParamsSerializer.validate


class TrialBalanceExportParamsSerializer(ExportParamsMixin, TrialBalanceParamsSerializer):
    pass


class PartyLedgerParamsSerializer(PeriodParamsSerializer):
    """Mayor auxiliar: ``party`` obligatorio; cuenta opcional (id o código, no ambos)."""

    party = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        error_messages={"invalid": "El id del tercero debe ser un entero."},
    )
    account = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        required=False,
        error_messages={"invalid": "El id de la cuenta debe ser un entero."},
    )
    account_code = serializers.RegexField(
        r"^[0-9]+\Z",
        max_length=20,
        # Estricto: " 4" no es "4" (DRF recorta por defecto).
        trim_whitespace=False,
        required=False,
        error_messages={"invalid": "El código de la cuenta solo puede contener dígitos."},
    )
    page = StrictIntegerField(
        min_value=1, max_value=MAX_PAGE, required=False, default=1, error_messages=PAGE_ERRORS
    )
    page_size = StrictIntegerField(
        min_value=1,
        max_value=reports.PARTY_LEDGER_MAX_PAGE_SIZE,
        required=False,
        default=reports.PARTY_LEDGER_PAGE_SIZE,
        error_messages=PAGE_SIZE_ERRORS,
    )

    def validate(self, attrs):
        if "account" in attrs and "account_code" in attrs:
            raise serializers.ValidationError(
                "Indica la cuenta por id (account) o por código (account_code), no ambos."
            )
        return attrs


class PartyBalanceParamsSerializer(PeriodParamsSerializer):
    """Balance auxiliar: prefijo de cuenta, marcas del tercero, ``include_zero`` y página
    (por terceros)."""

    account_code = serializers.RegexField(
        r"^[0-9]+\Z",
        max_length=20,
        # Estricto: " 4" no es "4" (DRF recorta por defecto).
        trim_whitespace=False,
        required=False,
        error_messages={"invalid": "El prefijo de cuenta solo puede contener dígitos."},
    )
    # Un solo tercero (de la empresa activa; si no, 400).
    party = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        required=False,
        error_messages={"invalid": "El id del tercero debe ser un entero."},
    )
    is_customer = QueryBooleanField(required=False)
    is_supplier = QueryBooleanField(required=False)
    include_zero = QueryBooleanField(required=False, default=False)
    page = StrictIntegerField(
        min_value=1, max_value=MAX_PAGE, required=False, default=1, error_messages=PAGE_ERRORS
    )
    page_size = StrictIntegerField(
        min_value=1,
        max_value=reports.PARTY_BALANCE_MAX_PAGE_SIZE,
        required=False,
        default=reports.PARTY_BALANCE_PAGE_SIZE,
        error_messages=PAGE_SIZE_ERRORS,
    )


class EntryFilterSerializer(StrictQueryParamsMixin, serializers.Serializer):
    """Filtros de ``GET entries/`` (estrictos, como los de los informes). ``page`` es el
    parámetro de la paginación de DRF: se admite aquí para no rechazarlo."""

    journal = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)
    search = serializers.CharField(
        max_length=200, required=False, allow_blank=True, validators=[no_control_chars]
    )
    # Orden de la lista: "number" (por defecto: año, diario, número), "registration"
    # (número de registro) o "date" (fecha y número de registro).
    order = serializers.ChoiceField(
        choices=["number", "registration", "date"],
        required=False,
        default="number",
        error_messages={"invalid_choice": "Orden no válido: usa number, registration o date."},
    )
    date_from = StrictDateField(required=False)
    date_to = StrictDateField(required=False)
    page = StrictIntegerField(min_value=1, required=False, error_messages=PAGE_ERRORS)

    def validate(self, attrs):
        start, end = attrs.get("date_from"), attrs.get("date_to")
        if start and end and start > end:
            raise serializers.ValidationError("date_from no puede ser posterior a date_to.")
        return attrs


# --------------------------------------------------------------------------- ejercicios


def _context_today(context) -> datetime.date:
    """Hoy en Africa/Malabo (Postgres), una sola vez por respuesta: las vistas lo ponen en
    el contexto; si falta, se calcula y se guarda en él."""
    if "today" not in context:
        from .services import today

        context["today"] = today()
    return context["today"]


class PeriodSerializer(InternalUserEmailsMixin, serializers.ModelSerializer):
    """Necesita ``status_changed_by`` con select_related (sin consultas por periodo).

    ``close_deadline``: fecha límite orientativa del cierre, último día del trimestre
    siguiente al del fin del periodo (AUDCIF art. 22). ``close_overdue``:
    sin cerrar y con esa fecha ya pasada. Solo indicadores: nada se cierra solo.

    El lector no recibe ``status_changed_by_email`` (decisión del usuario)."""

    internal_user_email_fields = ("status_changed_by_email",)
    label = serializers.CharField(read_only=True)
    status_changed_by_email = serializers.EmailField(
        source="status_changed_by.email", default=None, read_only=True
    )
    close_deadline = serializers.DateField(read_only=True)
    close_overdue = serializers.SerializerMethodField()

    class Meta:
        model = AccountingPeriod
        fields = [
            "id",
            "fiscal_year",
            "label",
            "start_date",
            "end_date",
            "status",
            "status_changed_at",
            "status_changed_by_email",
            "close_deadline",
            "close_overdue",
        ]
        read_only_fields = fields

    def get_close_overdue(self, period) -> bool:
        return period.is_close_overdue(_context_today(self.context))


class PeriodStatusChangeSerializer(InternalUserEmailsMixin, serializers.ModelSerializer):
    internal_user_email_fields = ("changed_by_email",)
    changed_by_email = serializers.EmailField(source="changed_by.email", read_only=True)

    class Meta:
        model = PeriodStatusChange
        fields = ["old_status", "new_status", "changed_by_email", "changed_at"]
        read_only_fields = fields


class PeriodDetailSerializer(PeriodSerializer):
    """Detalle con el historial de estados escrito por la base (``status_changes``
    precargado con ``changed_by``)."""

    status_history = PeriodStatusChangeSerializer(
        source="status_changes", many=True, read_only=True
    )

    class Meta(PeriodSerializer.Meta):
        fields = [*PeriodSerializer.Meta.fields, "status_history"]
        read_only_fields = fields


class FiscalYearSerializer(InternalUserEmailsMixin, serializers.ModelSerializer):
    """Ejercicio con sus periodos anidados. Necesita ``created_by`` con select_related y
    los periodos precargados. El lector no recibe los emails (decisión del usuario)."""

    internal_user_email_fields = ("created_by_email",)

    created_by_email = serializers.EmailField(source="created_by.email", read_only=True)
    periods = PeriodSerializer(many=True, read_only=True)

    class Meta:
        model = FiscalYear
        fields = ["id", "start_date", "end_date", "created_at", "created_by_email", "periods"]
        read_only_fields = fields


class FiscalYearCreateSerializer(StrictFieldsMixin, serializers.Serializer):
    """``start_date`` siempre. ``end_date`` solo hace falta en el primer ejercicio que
    empieza en el segundo semestre y se quiere largo (31-dic del año siguiente); por
    defecto, el 31-dic del año de inicio. Las reglas las comprueba el servicio."""

    start_date = StrictDateField()
    end_date = StrictDateField(required=False)


class FiscalYearFilterSerializer(StrictQueryParamsMixin, serializers.Serializer):
    page = StrictIntegerField(min_value=1, required=False, error_messages=PAGE_ERRORS)


class PeriodFilterSerializer(StrictQueryParamsMixin, serializers.Serializer):
    fiscal_year = StrictIntegerField(
        min_value=1,
        max_value=MAX_ID,
        required=False,
        error_messages={"invalid": "El id del ejercicio debe ser un entero."},
    )
    status = serializers.ChoiceField(
        choices=PeriodStatus.values,
        required=False,
        error_messages={"invalid_choice": "Estado no válido: usa open, locked o closed."},
    )
    # Sin cerrar y con la fecha límite de cierre pasada (POR VERIFICAR, AUDCIF art. 22).
    overdue = QueryBooleanField(required=False)
    page = StrictIntegerField(min_value=1, required=False, error_messages=PAGE_ERRORS)
