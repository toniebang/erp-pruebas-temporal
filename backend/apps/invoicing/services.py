"""Servicios de facturación (función 6a). La lógica de negocio va aquí, no en vistas ni
serializers.

Todos exigen una empresa activa (``company_context``), se ejecutan en una transacción,
comprueban el rol del usuario (``require_company_role``, tabla de
``apps.invoicing.permissions``) y dejan auditoría (quién, qué, cuándo) de cada cambio.

AVISO: las facturas de la 6a no llevan IVA. La Orden Ministerial 04/2025 obliga a
reflejarlo (VERIFICADO, FA1); el alcance de la "nulidad" es POR VERIFICAR (FA2). No son
aptas para uso real hasta la función 7: cada emisión devuelve siempre el aviso
``VAT_NOT_INCLUDED_WARNING`` (decisión del usuario; ver ``apps.invoicing.models``).

ORDEN DE BLOQUEOS AL EMITIR (ampliación del de ``apps.accounting.services``):
empresa (FOR SHARE) -> factura (FOR NO KEY UPDATE) -> cliente (FOR SHARE) ->
configuración de facturación (FOR SHARE) -> periodo (FOR SHARE) -> serie de facturas
del ejercicio (fila de ``invoicing_invoicesequence``, exclusiva) -> [asiento: diario ->
cuentas -> terceros -> número de contabilización -> número de registro -> serie
del diario] -> [trigger de la
factura: empresa, cliente, datos fiscales y configuración FOR SHARE, ya bloqueados salvo
los datos fiscales].
- La serie de facturas va ANTES del número de contabilización porque el número de la
  factura es el justificante del asiento, que se inserta ya con él. Es otra tabla, no
  ``accounting_sequence``: la regla "ninguna serie de accounting_sequence antes de
  entry_posting" (antes entry_registration) sigue intacta. Solo la emisión toma la
  serie de facturas, y siempre en este orden, así que no hay ciclo: una emisión puede
  esperar al número de contabilización de un asiento normal, pero un asiento normal
  nunca espera a la serie.
- La empresa, el periodo y el cliente se vuelven a bloquear FOR SHARE dentro del asiento
  (``post_invoice_entry``): es el mismo modo, no se sube ningún bloqueo.
- El cliente se bloquea pronto, antes que el asiento (que lo bloquea después de cuentas
  y diario): quien edita o desactiva un tercero solo bloquea el tercero (FOR NO KEY
  UPDATE) y no espera a nada que tenga la emisión, así que no hay ciclo. Así la emisión
  valida el cliente, compone la descripción del asiento y copia la ficha con el MISMO
  estado confirmado.
- Crear, editar y borrar un borrador: empresa (FOR SHARE) -> factura (FOR NO KEY UPDATE
  al editar, FOR UPDATE al borrar). La empresa va primero, como al emitir, para esperar a
  un cambio de moneda base en curso (que la bloquea en exclusiva) y leer después la
  moneda confirmada; el trigger de la factura también la lee FOR SHARE.
- El trigger de líneas (``invoicing_line_guard``) bloquea la factura FOR SHARE en cada
  INSERT o DELETE de una línea: al editar o borrar ya la tiene este servicio (FOR NO KEY
  UPDATE / FOR UPDATE, la misma transacción); al crear es la fila recién insertada. Así
  una emisión y un cambio de líneas de la misma factura se esperan.
- Datos fiscales: la emisión los lee al final (trigger, FOR SHARE); quien los edita
  bloquea antes la empresa en exclusiva, así que nunca tiene los datos fiscales mientras
  espera a una emisión.
- Configuración de facturación: quien la edita solo bloquea su fila (FOR NO KEY UPDATE)
  y lee cuentas y diarios sin bloquearlos: no hay ciclo con la emisión.
- Editar los datos fiscales bloquea la empresa (FOR NO KEY UPDATE, porque también cambia
  el NIF de ``core_company``): espera a las emisiones en curso (FOR SHARE) y estas leen
  después los datos ya confirmados. Nunca se hace en una transacción que contabiliza.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, Inexact, Rounded, localcontext

from django.db import connection, transaction
from django.db.models import Max
from django.db.models.functions import Now

from apps.accounting import services as accounting
from apps.accounting.models import ZERO, Account, FiscalYear, Journal, PeriodStatus
from apps.core import audit
from apps.core.exceptions import ConflictError, DomainError
from apps.core.models import AuditAction, Company, Currency, User
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id
from apps.core.text import has_control_chars, is_visually_blank
from apps.parties.countries import ISO_3166_ALPHA2
from apps.parties.models import TAX_ID_MAX_LENGTH, Party, PartyKind
from apps.parties.services import normalize_tax_id

from . import edit_locks, permissions
from .models import (
    CUSTOMER_SNAPSHOT_FIELDS,
    DEFAULT_INVOICE_LANGUAGE,
    DISCOUNT_DECIMALS,
    HUNDRED,
    ISSUER_SNAPSHOT_FIELDS,
    LINE_DESCRIPTION_MAX_LENGTH,
    MAX_EXTRA_REVENUE_PREFIXES,
    MAX_INVOICE_LINES,
    NOTES_MAX_LENGTH,
    PRICE_DECIMALS,
    QUANTITY_DECIMALS,
    RECEIVABLE_ACCOUNT_PREFIX,
    REVENUE_CLASS_PREFIX,
    CompanyFiscalProfile,
    Invoice,
    InvoiceLanguage,
    InvoiceLine,
    InvoiceStatus,
    InvoicingSettings,
    IssuerType,
    format_invoice_number,
    invoice_series_year,
    revenue_account_allowed,
    revenue_prefix_problem,
    revenue_rule_text,
)

# Moneda admitida en la 6a (decisión del usuario; multimoneda en la función 8b).
INVOICE_CURRENCY = Currency.XAF
# Cifras del coeficiente de un Decimal de entrada (la columna más ancha, NUMERIC(20, 4),
# tiene 20; se deja margen para ceros finales escritos de más, como "5000.00" en XAF).
MAX_DECIMAL_DIGITS = 30
MAX_QUANTITY = Decimal("1e14") - Decimal("0.0001")  # NUMERIC(18, 4)
MAX_UNIT_PRICE = Decimal("1e16") - Decimal("0.0001")  # NUMERIC(20, 4)
# Restricción diferida de la serie de facturas (migración invoicing 0002).
SEQUENCE_DEFERRED_CHECKS = "invoicing_sequence_used"
# Comprobaciones diferidas que la emisión adelanta (falla en la emisión, no al confirmar):
# número sin huecos y justificante FV reservado a la factura (accounting 0019).
ISSUE_DEFERRED_CHECKS = f"{SEQUENCE_DEFERRED_CHECKS}, accounting_invoice_reference_reserved"
# Aviso (no bloquea) al emitir a una persona jurídica sin NIF: POR VERIFICAR (FA5-FA7,
# pregunta B20) si el NIF del cliente es obligatorio.
# Aviso FIJO de toda emisión (decisión del usuario): la factura no lleva IVA (VERIFICADO
# que la Orden Ministerial 04/2025 obliga a reflejarlo, FA1; alcance de la nulidad POR
# VERIFICAR, FA2). Siempre es el primero de ``warnings``.
VAT_NOT_INCLUDED_WARNING = (
    "Esta factura no incluye el IVA, que la Orden Ministerial 04/2025 obliga a reflejar en "
    "las facturas de venta si la empresa está sujeta al IVA: no es apta para uso real hasta "
    "que el sistema incorpore el IVA (función 7)."
)
# Aviso (no bloquea) al guardar un borrador sin fecha de emisión cuyo vencimiento ya
# pasó (revisión contable): al emitirlo hoy, el vencimiento sería anterior a la emisión
# y la emisión se rechazaría.
DRAFT_DUE_DATE_PAST_WARNING = (
    "El vencimiento ({due}) ya es anterior a hoy y el borrador no tiene fecha de emisión: "
    "si se emite hoy, la emisión se rechazará. Revisa el vencimiento o indica la fecha de "
    "emisión."
)
MISSING_CUSTOMER_TAX_ID_WARNING = (
    "El cliente {name} es una persona jurídica sin NIF. La factura se ha emitido, pero "
    "puede que el NIF del cliente sea obligatorio (POR VERIFICAR con el contador)."
)
# Plazo máximo entre la entrega (o el fin del servicio) y la factura, según el contador
# (P30). POR VERIFICAR: la norma que fija los 15 días no está identificada (pregunta 8.1
# de la segunda consulta). Por eso solo AVISA (``late_invoice``), nunca bloquea.
MAX_DAYS_DELIVERY_TO_INVOICE = 15
LATE_INVOICE_WARNING = (
    "La factura tiene fecha {issue} y la entrega fue el {delivery}: han pasado {days} días, "
    "más de los {max_days} que indica el contador como plazo máximo (POR VERIFICAR la "
    "norma). La factura no se bloquea."
)
DELIVERY_DATE_MISSING_WARNING = (
    "La factura no indica la fecha de entrega del bien o de fin del servicio, que el "
    "contador indica que debe figurar junto a la fecha de emisión (POR VERIFICAR la norma)."
)

# Códigos estables de los avisos (``warning_codes`` en la API, paralelos a ``warnings``;
# el mismo patrón que las compras).
VAT_NOT_INCLUDED_CODE = "vat_not_included"
DRAFT_DUE_DATE_PAST_CODE = "draft_due_date_past"
MISSING_CUSTOMER_TAX_ID_CODE = "missing_customer_tax_id"
LATE_INVOICE_CODE = "late_invoice"
DELIVERY_DATE_MISSING_CODE = "delivery_date_missing"


@dataclass(frozen=True)
class InvoiceWarning:
    """Aviso que no bloquea: ``code`` estable y ``message`` para el usuario. ``days``
    solo en ``late_invoice`` (días entre la entrega y la fecha de la factura)."""

    code: str
    message: str
    days: int | None = None


def delivery_notice(invoice: Invoice) -> InvoiceWarning | None:
    """Aviso de la fecha de entrega (P30; plazo POR VERIFICAR, pregunta 8.1), o None.

    - Sin ``delivery_date``: ``delivery_date_missing``.
    - Con ella, si la fecha de la factura es más de ``MAX_DAYS_DELIVERY_TO_INVOICE`` días
      posterior: ``late_invoice`` con los días (15 no avisa; 16 sí).
    Fecha de la factura: la de emisión; en un borrador sin ella, hoy (Africa/Malabo), la
    que tendría si se emitiera ahora. No consulta la base."""
    if invoice.delivery_date is None:
        return InvoiceWarning(DELIVERY_DATE_MISSING_CODE, DELIVERY_DATE_MISSING_WARNING)
    issue_date = invoice.issue_date or accounting.today()
    days = (issue_date - invoice.delivery_date).days
    if days > MAX_DAYS_DELIVERY_TO_INVOICE:
        return InvoiceWarning(
            LATE_INVOICE_CODE,
            LATE_INVOICE_WARNING.format(
                issue=issue_date.isoformat(),
                delivery=invoice.delivery_date.isoformat(),
                days=days,
                max_days=MAX_DAYS_DELIVERY_TO_INVOICE,
            ),
            days=days,
        )
    return None


class InvoicingError(DomainError):
    """Violación de una regla de facturación. El mensaje está pensado para el usuario."""


VERSION_CONFLICT_CODE = "version_conflict"


class VersionConflictError(InvoicingError, ConflictError):
    """La factura cambió desde que el cliente la leyó (``expected_version`` distinta de
    la versión actual). La API responde 409 con ``code="version_conflict"``,
    ``field="expected_version"`` y ``current_version``; no se aplica nada."""


def check_version(invoice, expected_version: int | None) -> None:
    """Control de concurrencia optimista (hallazgo menor 5 de la F6). ``invoice`` debe
    estar ya bloqueada (``FOR NO KEY UPDATE`` o ``FOR UPDATE``) y releída en esta
    transacción: así la comparación y el incremento posterior son atómicos frente a
    peticiones simultáneas (la segunda espera al bloqueo y lee la versión confirmada).

    ``expected_version`` None = sin comprobación: solo para llamadas internas (pruebas,
    comandos). La API la exige al editar, emitir y registrar."""
    if expected_version is None:
        return
    if isinstance(expected_version, bool) or not isinstance(expected_version, int):
        raise TypeError("expected_version debe ser un entero.")
    if expected_version != invoice.version:
        raise VersionConflictError(
            "La factura ha cambiado desde que la abriste (otra persona la ha modificado). "
            "Vuelve a cargarla, revisa los cambios e inténtalo de nuevo.",
            code=VERSION_CONFLICT_CODE,
            field="expected_version",
            extra={"current_version": invoice.version},
        )


def _check_text(
    label: str, value, *, max_length: int, required: bool = False, field: str | None = None
) -> str:
    if not isinstance(value, str):
        raise InvoicingError(f"{label} debe ser un texto.", code="invalid", field=field)
    value = value.strip()
    if required and is_visually_blank(value):
        raise InvoicingError(f"{label} es obligatorio.", code="required", field=field)
    if len(value) > max_length:
        raise InvoicingError(
            f"{label} admite como máximo {max_length} caracteres.", code="max_length", field=field
        )
    if has_control_chars(value):
        raise InvoicingError(
            f"{label} no puede contener caracteres de control ni invisibles.",
            code="control_chars",
            field=field,
        )
    return value


def _check_language(value) -> str:
    """Idioma del documento de la factura: ``es``, ``fr`` o ``en`` (también CHECK en la base)."""
    if not isinstance(value, str) or value not in InvoiceLanguage.values:
        raise InvoicingError(
            "El idioma de la factura no es válido: usa "
            + ", ".join(f"{v} ({label})" for v, label in InvoiceLanguage.choices)
            + ".",
            code="invalid_choice",
            field="language",
        )
    return value


def _is_plain_date(value) -> bool:
    return isinstance(value, datetime.date) and not isinstance(value, datetime.datetime)


def _check_company_currency(company: Company) -> None:
    if company.base_currency != INVOICE_CURRENCY:
        raise InvoicingError(
            f"La facturación solo admite por ahora empresas con moneda base {INVOICE_CURRENCY} "
            f"(esta empresa usa {company.base_currency}); la multimoneda llegará más adelante.",
            code="unsupported_currency",
            field="currency",
        )


def _lock_company_shared(company_id: int) -> Company:
    """Empresa FOR SHARE (primer bloqueo del orden, como al contabilizar) y releída."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT id FROM core_company WHERE id = %s FOR SHARE", [company_id])
    return Company.objects.get(pk=company_id)


# --------------------------------------------------------------------------- importes


def _check_decimal(
    label: str, value, *, decimals: int, maximum: Decimal, field: str | None = None
) -> Decimal:
    """Decimal finito (nunca float, regla 1), en [-maximum, maximum] y con como mucho
    ``decimals`` decimales. Devuelve el valor con exactamente ``decimals`` decimales: la
    comprobación no depende de ceros finales ni del exponente (``1.000…0`` con 40 ceros
    o ``2E+1``) y lo que sigue (``line_amount``) trabaja con coeficientes acotados."""
    if isinstance(value, bool) or not isinstance(value, Decimal) or not value.is_finite():
        raise InvoicingError(
            f"{label} debe ser un número decimal.", code="invalid_decimal", field=field
        )
    if len(value.as_tuple().digits) > MAX_DECIMAL_DIGITS:
        # P. ej. ``1.000…0`` con 40 ceros: vale 1, pero así escrito no lo admite la API
        # (expresión regular) ni lo admite el servicio.
        raise InvoicingError(
            f"{label} tiene demasiadas cifras (como máximo {MAX_DECIMAL_DIGITS}).",
            code="too_many_digits",
            field=field,
        )
    if value > maximum or value < -maximum:  # comparación exacta, sin contexto
        raise InvoicingError(
            f"{label} supera el máximo admitido.", code="amount_limit", field=field
        )
    try:
        # Contexto amplio que falla en vez de redondear.
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.traps[Inexact] = True
            return value.quantize(Decimal(1).scaleb(-decimals))
    except Inexact:
        raise InvoicingError(
            f"{label} admite como máximo {decimals} decimales.", code="precision", field=field
        ) from None


def _fits_currency(value: Decimal, currency: str) -> bool:
    """¿Tiene ``value`` como mucho los decimales de la moneda?"""
    places = Decimal(1).scaleb(-accounting.CURRENCY_DECIMALS[currency])
    with localcontext() as ctx:
        ctx.prec = 60
        return value == value.quantize(places, rounding=ROUND_DOWN)


def _num(value: Decimal) -> str:
    """Texto de un Decimal sin ceros finales ni exponente ("2", "1000.5"), para que la
    auditoría no dependa de cómo se escribió el número ni de la escala de la columna."""
    text = f"{value:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def line_amount(
    quantity: Decimal, unit_price: Decimal, discount_percent: Decimal, currency: str
) -> Decimal:
    """Importe de una línea: cantidad × precio × (1 − descuento/100), redondeado a los
    decimales de la moneda (ISO 4217; XAF 0) con ROUND_HALF_UP.

    El producto se calcula exacto (contexto de 60 dígitos que falla antes que redondear)
    y solo se redondea una vez, al final. Regla de redondeo (por línea, a francos enteros,
    mitad hacia arriba): POR VERIFICAR (FA13). La base comprueba el mismo cálculo
    (``invoicing_line_guard``: ``round(...)`` de NUMERIC, que para importes no negativos
    también redondea la mitad hacia arriba).

    Con valores que no caben en el contexto exacto (no pasan por ``_check_decimal``) da
    ``InvoicingError``, nunca una excepción de ``decimal``."""
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.traps[Inexact] = True
            ctx.traps[Rounded] = True
            exact = quantity * unit_price * (HUNDRED - discount_percent) * Decimal("0.01")
        with localcontext() as ctx:
            ctx.prec = 60
            places = Decimal(1).scaleb(-accounting.CURRENCY_DECIMALS[currency])
            return exact.quantize(places, rounding=ROUND_HALF_UP)
    except ArithmeticError:
        raise InvoicingError(
            "El importe de la línea no se puede calcular: revisa la cantidad, el precio y el "
            "descuento.",
            code="calculation_error",
        ) from None


# --------------------------------------------------------------------------- líneas


@dataclass(frozen=True)
class InvoiceLineInput:
    """Línea de un borrador. ``account`` None = cuenta de ingresos por defecto de la
    configuración de facturación."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    discount_percent: Decimal = ZERO
    account: Account | None = None


@dataclass
class _CleanLine:
    description: str
    quantity: Decimal
    unit_price: Decimal
    discount_percent: Decimal
    account: Account
    amount: Decimal = field(default=ZERO)


def check_revenue_accounts(candidates, extra_prefixes) -> dict[int, Account]:
    """Valida, en lote, las cuentas de ingresos de una factura (también en la base,
    ``invoicing_line_guard`` e ``invoicing_invoice_guard``): de la empresa activa,
    admitidas por la regla de ingresos (prefijo 70 salvo 709 y 70x9, o un prefijo adicional de
    la configuración; ``apps.invoicing.models``), activas, que admiten movimientos, sin
    subcuentas y sin tercero obligatorio.

    ``candidates``: pares (cuenta, etiqueta para el mensaje). Cada cuenta distinta se
    comprueba una sola vez (con la etiqueta de su primera aparición) en dos consultas.
    Devuelve el estado actual de cada cuenta por id."""
    company_id = require_current_company_id()
    labels: dict[int, str] = {}
    for account, label in candidates:
        if not isinstance(account, Account) or account.company_id != company_id:
            raise InvoicingError(
                f"{label} no existe en esta empresa.", code="not_found", field="account"
            )
        labels.setdefault(account.pk, label)
    if not labels:
        return {}
    fresh = Account.objects.in_bulk(list(labels))  # estado actual (y de la empresa activa)
    with_children = set(
        Account.objects.filter(parent_id__in=list(labels)).values_list("parent_id", flat=True)
    )
    for pk, label in labels.items():
        account = fresh.get(pk)
        if account is None:
            raise InvoicingError(
                f"{label} no existe en esta empresa.", code="not_found", field="account"
            )
        if not account.code.startswith(REVENUE_CLASS_PREFIX):
            raise InvoicingError(
                f"{label} ({account.code}) debe ser de la clase {REVENUE_CLASS_PREFIX} (ingresos).",
                code="revenue_class",
                field="account",
            )
        if not revenue_account_allowed(account.code, extra_prefixes):
            raise InvoicingError(
                f"{label} ({account.code}) no está admitida en las facturas: usa una cuenta "
                f"{revenue_rule_text(extra_prefixes)}, o pide que se admita su prefijo en la "
                "configuración de facturación.",
                code="revenue_not_allowed",
                field="account",
            )
        if not account.is_active:
            raise InvoicingError(
                f"{label} ({account.code}) está desactivada.",
                code="inactive_account",
                field="account",
            )
        if not account.allows_posting or pk in with_children:
            raise InvoicingError(
                f"{label} ({account.code}) es de agrupación o tiene subcuentas: usa una "
                "subcuenta que admita movimientos.",
                code="not_postable",
                field="account",
            )
        if account.requires_party:
            raise InvoicingError(
                f"{label} ({account.code}) exige tercero: no sirve para ingresos.",
                code="party_required",
                field="account",
            )
    return fresh


def check_revenue_account(
    account, label: str = "La cuenta de ingresos", extra_prefixes=()
) -> Account:
    """Una sola cuenta de ingresos (ver ``check_revenue_accounts``)."""
    return check_revenue_accounts([(account, label)], extra_prefixes)[account.pk]


def _clean_lines(lines, *, currency: str) -> list[_CleanLine]:
    if not isinstance(lines, list | tuple):
        raise InvoicingError("Las líneas deben ser una lista.", code="invalid", field="lines")
    if len(lines) > MAX_INVOICE_LINES:
        raise InvoicingError(
            f"Una factura admite como máximo {MAX_INVOICE_LINES} líneas.",
            code="too_many_lines",
            field="lines",
        )
    settings = InvoicingSettings.objects.select_related("default_revenue_account").first()
    default_account = settings.default_revenue_account if settings else None
    extra_prefixes = list(settings.extra_revenue_prefixes) if settings else []
    clean = []
    for n, line in enumerate(lines, start=1):
        if not isinstance(line, InvoiceLineInput):
            raise TypeError("Cada línea debe ser un InvoiceLineInput.")
        description = _check_text(
            f"Línea {n}: la descripción",
            line.description,
            max_length=LINE_DESCRIPTION_MAX_LENGTH,
            required=True,
        )
        quantity = _check_decimal(
            f"Línea {n}: la cantidad",
            line.quantity,
            decimals=QUANTITY_DECIMALS,
            maximum=MAX_QUANTITY,
        )
        if quantity <= 0:
            raise InvoicingError(
                f"Línea {n}: la cantidad debe ser mayor que cero.",
                code="positive_required",
                field=f"lines.{n - 1}.quantity",
            )
        unit_price = _check_decimal(
            f"Línea {n}: el precio unitario",
            line.unit_price,
            decimals=PRICE_DECIMALS,
            maximum=MAX_UNIT_PRICE,
        )
        if unit_price < 0:
            raise InvoicingError(
                f"Línea {n}: el precio unitario no puede ser negativo.",
                code="negative",
                field=f"lines.{n - 1}.unit_price",
            )
        discount = _check_decimal(
            f"Línea {n}: el descuento",
            line.discount_percent,
            decimals=DISCOUNT_DECIMALS,
            maximum=HUNDRED,
        )
        if discount < 0:
            raise InvoicingError(
                f"Línea {n}: el descuento no puede ser negativo.",
                code="negative",
                field=f"lines.{n - 1}.discount_percent",
            )
        account = line.account if line.account is not None else default_account
        if account is None:
            raise InvoicingError(
                f"Línea {n}: indica la cuenta de ingresos o configura una cuenta de ingresos "
                "por defecto en la configuración de facturación.",
                code="revenue_required",
                field=f"lines.{n - 1}.account",
            )
        amount = line_amount(quantity, unit_price, discount, currency)
        if amount > accounting.MAX_AMOUNT:
            raise InvoicingError(
                f"Línea {n}: el importe supera el máximo admitido.",
                code="amount_limit",
                field=f"lines.{n - 1}",
            )
        clean.append(_CleanLine(description, quantity, unit_price, discount, account, amount))
    fresh = check_revenue_accounts(
        [(line.account, f"Línea {n}: la cuenta") for n, line in enumerate(clean, start=1)],
        extra_prefixes,
    )
    for line in clean:
        line.account = fresh[line.account.pk]
    total = sum((line.amount for line in clean), ZERO)
    if total > accounting.MAX_AMOUNT:
        raise InvoicingError(
            "El total de la factura supera el importe máximo admitido.",
            code="amount_limit",
            field="lines",
        )
    return clean


def _check_customer(customer) -> Party:
    """Cliente: tercero de la empresa activa, activo y marcado como cliente."""
    if not isinstance(customer, Party) or customer.company_id != require_current_company_id():
        raise InvoicingError(
            "El cliente no existe en esta empresa.", code="not_found", field="customer"
        )
    customer = Party.objects.get(pk=customer.pk)  # estado actual
    if not customer.is_active:
        raise InvoicingError(
            f"El cliente {customer} está desactivado.", code="inactive_customer", field="customer"
        )
    if not customer.is_customer:
        raise InvoicingError(
            f"El tercero {customer} no está marcado como cliente: márcalo antes de facturarle.",
            code="not_customer",
            field="customer",
        )
    return customer


def _lock_customer(customer) -> Party:
    """Cliente de la empresa activa bloqueado FOR SHARE (espera a una edición o
    desactivación en curso) y validado con su estado confirmado: activo y marcado como
    cliente (error de negocio, no el genérico del trigger)."""
    if not isinstance(customer, Party) or customer.company_id != require_current_company_id():
        raise InvoicingError(
            "El cliente no existe en esta empresa.", code="not_found", field="customer"
        )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM parties_party WHERE id = %s AND company_id = %s FOR SHARE",
            [customer.pk, customer.company_id],
        )
    return _check_customer(customer)


def _check_dates(issue_date, due_date) -> None:
    if issue_date is not None and not _is_plain_date(issue_date):
        raise InvoicingError(
            "La fecha de emisión no es válida.", code="invalid_date", field="issue_date"
        )
    if due_date is not None and not _is_plain_date(due_date):
        raise InvoicingError(
            "La fecha de vencimiento no es válida.", code="invalid_date", field="due_date"
        )
    if issue_date is not None and due_date is not None and due_date < issue_date:
        raise InvoicingError(
            f"El vencimiento ({due_date.isoformat()}) no puede ser anterior a la fecha de "
            f"emisión ({issue_date.isoformat()}).",
            code="before_issue",
            field="due_date",
        )


def _check_delivery_date(value):
    """Fecha de entrega (P30): solo se valida que sea una fecha (o None). Puede ser
    anterior o posterior a la de emisión; el plazo solo avisa (``delivery_notice``)."""
    if value is not None and not _is_plain_date(value):
        raise InvoicingError(
            "La fecha de entrega no es válida.", code="invalid_date", field="delivery_date"
        )
    return value


def _write_lines(invoice: Invoice, lines: list[_CleanLine]) -> None:
    InvoiceLine.objects.bulk_create(
        InvoiceLine(
            company_id=invoice.company_id,
            invoice=invoice,
            line_no=n,
            description=line.description,
            quantity=line.quantity,
            unit_price=line.unit_price,
            discount_percent=line.discount_percent,
            account=line.account,
            amount=line.amount,
        )
        for n, line in enumerate(lines, start=1)
    )


def _audit_line(line) -> dict:
    return {
        "description": line.description,
        "quantity": _num(line.quantity),
        "unit_price": _num(line.unit_price),
        "discount_percent": _num(line.discount_percent),
        "account": line.account.code,
        "amount": _num(line.amount),
    }


def _audit_lines(lines) -> list[dict]:
    """Contenido completo de las líneas (crear y borrar un borrador; como mucho
    ``MAX_INVOICE_LINES``, con importes normalizados)."""
    return [_audit_line(line) for line in lines]


def _line_key(line) -> tuple:
    """Lo que define una línea, comparado por VALOR (Decimal compara numéricamente:
    ``Decimal("2.0000") == Decimal("2")``), no por su texto."""
    return (
        line.description,
        line.quantity,
        line.unit_price,
        line.discount_percent,
        line.account.pk,
        line.amount,
    )


def _lines_diff(old: list, new: list) -> tuple[list[dict], list[dict]]:
    """Solo las líneas que cambian, por posición: (antes, después), cada una con su
    ``line_no``. Una línea que desaparece solo está en "antes"; una nueva, en "después".
    Ambas listas vacías: las líneas no cambian."""
    before, after = [], []
    for n in range(max(len(old), len(new))):
        o = old[n] if n < len(old) else None
        w = new[n] if n < len(new) else None
        if o is not None and w is not None and _line_key(o) == _line_key(w):
            continue
        if o is not None:
            before.append({"line_no": n + 1, **_audit_line(o)})
        if w is not None:
            after.append({"line_no": n + 1, **_audit_line(w)})
    return before, after


def _header(invoice: Invoice) -> dict:
    return {
        "customer": invoice.customer_id,
        "issue_date": invoice.issue_date.isoformat() if invoice.issue_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "delivery_date": invoice.delivery_date.isoformat() if invoice.delivery_date else None,
        "notes": invoice.notes,
        "language": invoice.language,
        "currency": invoice.currency,
        "total": _num(invoice.total),
    }


# --------------------------------------------------------------------------- borradores


@transaction.atomic
def create_draft(
    *,
    user: User,
    customer: Party,
    lines: list[InvoiceLineInput] = (),
    issue_date: datetime.date | None = None,
    due_date: datetime.date | None = None,
    delivery_date: datetime.date | None = None,
    notes: str = "",
    language: str | None = None,
) -> Invoice:
    """Crea una factura en borrador (sin número). Las líneas pueden faltar todavía; para
    emitirla hará falta al menos una y un total positivo.

    ``language`` (idioma del PDF, ``es``/``fr``/``en``): sin indicarlo, ``DEFAULT_INVOICE_LANGUAGE``
    (el tercero no tiene idioma preferido; decisión técnica).

    Bloquea la empresa FOR SHARE (ver la cabecera): espera a un cambio de moneda base en
    curso y comprueba la moneda ya confirmada."""
    require_company_role(user, permissions.MANAGE_INVOICE_ROLES)
    company = _lock_company_shared(require_current_company_id())
    _check_company_currency(company)
    customer = _check_customer(customer)
    _check_dates(issue_date, due_date)
    delivery_date = _check_delivery_date(delivery_date)
    notes = _check_text("Las observaciones", notes, max_length=NOTES_MAX_LENGTH)
    language = _check_language(DEFAULT_INVOICE_LANGUAGE if language is None else language)
    clean = _clean_lines(list(lines), currency=company.base_currency)
    invoice = Invoice.objects.create(
        customer=customer,
        currency=company.base_currency,
        issue_date=issue_date,
        due_date=due_date,
        delivery_date=delivery_date,
        notes=notes,
        language=language,
        total=sum((line.amount for line in clean), ZERO),
        created_by=user,
    )
    _write_lines(invoice, clean)
    audit.record(
        action=AuditAction.CREATE,
        obj=invoice,
        user=user,
        changes={**_header(invoice), "status": invoice.status, "lines": _audit_lines(clean)},
    )
    return invoice


def draft_warnings(invoice: Invoice) -> list[str]:
    return [item.message for item in draft_notices(invoice)]


def draft_notices(invoice: Invoice) -> list[InvoiceWarning]:
    """Avisos que no bloquean al guardar un borrador (los devuelve la API al crear y al
    editar): vencimiento ya pasado sin fecha de emisión. El aviso de la fecha de entrega
    no va aquí: está en el detalle (``delivery_notice``) y en la emisión."""
    if invoice.status != InvoiceStatus.DRAFT:
        return []
    if (
        invoice.issue_date is None
        and invoice.due_date is not None
        and invoice.due_date < accounting.today()
    ):
        return [
            InvoiceWarning(
                DRAFT_DUE_DATE_PAST_CODE,
                DRAFT_DUE_DATE_PAST_WARNING.format(due=invoice.due_date.isoformat()),
            )
        ]
    return []


def _lock_invoice(invoice: Invoice, *, for_delete: bool = False) -> Invoice:
    if not isinstance(invoice, Invoice) or invoice.company_id != require_current_company_id():
        raise InvoicingError("La factura no existe en esta empresa.", code="invoice_not_found")
    # FOR NO KEY UPDATE: espera a la emisión o edición en curso (y estas a esta); no
    # bloquea las comprobaciones de claves foráneas. Borrar necesita FOR UPDATE.
    locked = Invoice.objects.select_for_update(no_key=not for_delete).filter(pk=invoice.pk).first()
    if locked is None:
        raise InvoicingError("La factura no existe en esta empresa.", code="invoice_not_found")
    return locked


def _require_draft(invoice: Invoice, action: str) -> None:
    if invoice.status != InvoiceStatus.DRAFT:
        raise InvoicingError(
            f"La factura {invoice.number} está emitida: no se puede {action}. Una factura "
            "emitida solo se corrige con un abono.",
            code="already_issued",
        )


EDITABLE_FIELDS = (
    "customer",
    "issue_date",
    "due_date",
    "delivery_date",
    "notes",
    "language",
    "lines",
)


@transaction.atomic
def edit_draft(
    invoice: Invoice,
    *,
    user: User,
    expected_version: int | None = None,
    edit_token: str | None = None,
    **changes,
) -> Invoice:
    """Cambia los campos indicados de un borrador (``EDITABLE_FIELDS``; al menos uno).
    ``lines``, si se indica, sustituye todas las líneas (si son iguales en valor a las
    actuales, no se tocan). Auditoría con el valor anterior y el nuevo de lo que cambia
    (de las líneas, solo las que cambian); si nada cambia, no hace nada.

    ``expected_version``: versión que el cliente leyó (``check_version``); si no
    coincide, ``VersionConflictError`` sin cambiar nada. Si algo cambia, la versión sube
    en 1 en el mismo UPDATE.

    Bloquea la empresa FOR SHARE y después la factura (ver la cabecera)."""
    require_company_role(user, permissions.MANAGE_INVOICE_ROLES)
    if not changes:
        raise InvoicingError("Indica al menos un campo que cambiar.", code="no_changes")
    unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
    if unknown:
        raise TypeError(f"Campos de factura no admitidos: {', '.join(unknown)}.")
    company = _lock_company_shared(require_current_company_id())
    invoice = _lock_invoice(invoice)
    _require_draft(invoice, "modificar")
    edit_locks.check_write(invoice, user, edit_token)
    check_version(invoice, expected_version)
    _check_company_currency(company)
    before = _header(invoice)
    old_lines = list(invoice.lines.select_related("account").order_by("line_no"))

    if "customer" in changes:
        invoice.customer = _check_customer(changes["customer"])
    if "issue_date" in changes:
        invoice.issue_date = changes["issue_date"]
    if "due_date" in changes:
        invoice.due_date = changes["due_date"]
    _check_dates(invoice.issue_date, invoice.due_date)
    if "delivery_date" in changes:
        invoice.delivery_date = _check_delivery_date(changes["delivery_date"])
    if "notes" in changes:
        invoice.notes = _check_text(
            "Las observaciones", changes["notes"], max_length=NOTES_MAX_LENGTH
        )
    if "language" in changes:
        invoice.language = _check_language(changes["language"])
    new_lines = None
    if "lines" in changes:
        new_lines = _clean_lines(list(changes["lines"]), currency=invoice.currency)
        invoice.total = sum((line.amount for line in new_lines), ZERO)

    after = _header(invoice)
    diff = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
    lines_before, lines_after = ([], []) if new_lines is None else _lines_diff(old_lines, new_lines)
    lines_changed = bool(lines_before or lines_after)
    if not diff and not lines_changed:
        return invoice
    # update_fields: la aplicación no puede escribir id, empresa ni creación (permisos de
    # columna); un save() completo fallaría. La versión sube aquí también cuando solo
    # cambian las líneas (este UPDATE va siempre antes de sustituirlas).
    invoice.version += 1
    invoice.save(
        update_fields=[
            "customer",
            "issue_date",
            "due_date",
            "delivery_date",
            "notes",
            "language",
            "total",
            "version",
            "updated_at",
        ]
    )
    if lines_changed:
        InvoiceLine.objects.filter(invoice=invoice).delete()
        _write_lines(invoice, new_lines)
        diff["lines"] = [lines_before, lines_after]
    audit.record(action=AuditAction.UPDATE, obj=invoice, user=user, changes=diff)
    return invoice


@transaction.atomic
def delete_draft(invoice: Invoice, *, user: User, expected_version: int | None = None) -> None:
    """Borra un borrador y sus líneas (decisión del usuario: borrado libre y auditado, con
    el contenido completo en la auditoría). Una factura emitida no se borra.

    ``expected_version`` (la API la exige; None solo en llamadas internas): si no coincide,
    ``VersionConflictError`` sin borrar.

    Bloquea la empresa FOR SHARE y después la factura FOR UPDATE (ver la cabecera)."""
    require_company_role(user, permissions.MANAGE_INVOICE_ROLES)
    _lock_company_shared(require_current_company_id())
    invoice = _lock_invoice(invoice, for_delete=True)
    _require_draft(invoice, "borrar")
    edit_locks.check_write(invoice, user)
    check_version(invoice, expected_version)
    lines = list(invoice.lines.select_related("account").order_by("line_no"))
    changes = {**_header(invoice), "status": invoice.status, "lines": _audit_lines(lines)}
    pk = invoice.pk
    audit.record(action=AuditAction.DELETE, obj=invoice, user=user, changes=changes)
    InvoiceLine.objects.filter(invoice=invoice).delete()
    Invoice.objects.filter(pk=pk).delete()


# --------------------------------------------------------------------------- emisión


@dataclass(frozen=True)
class IssueResult:
    invoice: Invoice
    # Avisos que no bloquean la emisión: siempre el del IVA (el primero) y, si procede,
    # otros (persona jurídica sin NIF, fecha de entrega que falta o factura tardía).
    notices: list[InvoiceWarning]

    @property
    def warnings(self) -> list[str]:
        return [item.message for item in self.notices]


def _next_invoice_number(fiscal_year: FiscalYear) -> int:
    """Siguiente número de la serie del ejercicio, sin huecos: un único INSERT ... ON
    CONFLICT DO UPDATE, que deja la fila bloqueada hasta el final de la transacción (las
    emisiones concurrentes del mismo ejercicio esperan; si la transacción se deshace, el
    número vuelve a quedar libre)."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO invoicing_invoicesequence (company_id, fiscal_year_id, last_value)
            VALUES (%s, %s, 1)
            ON CONFLICT (company_id, fiscal_year_id)
            DO UPDATE SET last_value = invoicing_invoicesequence.last_value + 1
            RETURNING last_value
            """,
            [fiscal_year.company_id, fiscal_year.pk],
        )
        return cursor.fetchone()[0]


def _missing_issuer_data(company: Company, profile: CompanyFiscalProfile | None) -> list[str]:
    missing = []
    if profile is None or is_visually_blank(profile.legal_name):
        missing.append("razón social")
    if is_visually_blank(company.tax_id or ""):
        missing.append("NIF")
    if profile is None or is_visually_blank(profile.street_address):
        missing.append("domicilio (calle)")
    if profile is None or is_visually_blank(profile.city):
        missing.append("ciudad")
    return missing


def _settings_for_issue(company_id: int) -> InvoicingSettings:
    """Configuración bloqueada FOR SHARE (quien la edita espera a la emisión, y la emisión
    usa y la base comprueba los mismos diario y cuenta de clientes) y releída."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM invoicing_invoicingsettings WHERE company_id = %s FOR SHARE",
            [company_id],
        )
    settings = InvoicingSettings.objects.select_related(
        "sales_journal", "receivable_account"
    ).first()
    if settings is None or settings.sales_journal is None:
        raise InvoicingError(
            "Falta configurar el diario de ventas en la configuración de facturación.",
            code="journal_required",
            field="sales_journal",
        )
    if settings.receivable_account is None:
        raise InvoicingError(
            "Falta configurar la cuenta de clientes en la configuración de facturación.",
            code="receivable_required",
            field="receivable_account",
        )
    if not settings.receivable_account.code.startswith(RECEIVABLE_ACCOUNT_PREFIX):
        raise InvoicingError(
            f"La cuenta de clientes {settings.receivable_account.code} debe empezar por "
            f"{RECEIVABLE_ACCOUNT_PREFIX}: configura otra en la configuración de facturación.",
            code="invalid_receivable",
            field="receivable_account",
        )
    if not settings.receivable_account.requires_party:
        raise InvoicingError(
            f"La cuenta de clientes {settings.receivable_account.code} debe exigir tercero: "
            "un administrador debe marcarla (o configurar otra).",
            code="receivable_requires_party",
            field="receivable_account",
        )
    return settings


ISSUE_UPDATE_FIELDS = [
    "status",
    "issue_date",
    "due_date",
    "fiscal_year",
    "sequence_number",
    "number",
    "journal_entry",
    "issued_by",
    "issued_at",
    *ISSUER_SNAPSHOT_FIELDS,
    *CUSTOMER_SNAPSHOT_FIELDS,
    "version",
    "updated_at",
]


@transaction.atomic
def issue_invoice(
    invoice: Invoice,
    *,
    user: User,
    expected_version: int | None = None,
    confirmed_issue_date: datetime.date | None = None,
) -> IssueResult:
    """Emite un borrador: le da el siguiente número de la serie de su ejercicio, guarda la
    copia fija del emisor y del cliente, contabiliza el asiento y la deja inmutable.

    Reglas (decisiones del usuario; también en la base, ``invoicing_invoice_guard``):
    - Fecha de emisión: la del borrador o, si no tiene, hoy (Africa/Malabo). No futura,
      en un periodo abierto (reglas de los asientos) y no anterior a la de la última
      factura emitida de la serie (se comprueba bajo el bloqueo de la serie).
    - Borrador con fecha de un periodo cerrado definitivamente (4a-bis, POR VERIFICAR con
      asesor): no se emite con esa fecha ni se traslada en silencio. El usuario confirma
      emitir con la fecha de hoy (``confirmed_issue_date``, que debe ser hoy) dentro del
      mismo ejercicio; si no, ``issue_period_closed``. Un periodo bloqueado (no cerrado) o
      un cambio de ejercicio siguen rechazándose como antes.
    - Vencimiento: el del borrador o fecha + plazo de pago del cliente; sin ninguno de los
      dos, la propia fecha de emisión (decisión del usuario).
    - Al menos una línea y total > 0.
    - Emisor con razón social, NIF y domicilio (calle y ciudad); RCCM, forma jurídica y
      capital se copian si existen (AUSCGIE art. 17, POR VERIFICAR).
    - Cliente activo y marcado como cliente; si es persona jurídica sin NIF se emite con
      un aviso (``warnings``, POR VERIFICAR).
    - ``warnings`` lleva SIEMPRE primero el aviso de que la factura no incluye el IVA
      (``VAT_NOT_INCLUDED_WARNING``, decisión del usuario).
    - Cuentas de ingresos de las líneas admitidas por la configuración actual; cuenta de
      clientes que empieza por 41; capital social con los decimales de la moneda.
    - Asiento en el diario de ventas configurado: cargo a la cuenta de clientes con el
      cliente como tercero por el total y abono a cada cuenta de ingresos por la suma de
      sus líneas; justificante = número de la factura. Usa ``post_invoice_entry``: periodo
      abierto, partida doble, numeración y auditoría del asiento.
    - ``expected_version``: la versión del borrador que el usuario revisó; si cambió,
      ``VersionConflictError`` y no se emite (la API la exige). La emisión sube la
      versión en 1. Un reintento con la misma ``Idempotency-Key`` y el mismo cuerpo
      repite la respuesta guardada sin llegar aquí, así que no da 409.

    Orden de bloqueos: ver la cabecera del módulo."""
    require_company_role(user, permissions.ISSUE_INVOICE_ROLES)
    company = _lock_company_shared(require_current_company_id())
    invoice = _lock_invoice(invoice)
    _require_draft(invoice, "volver a emitir")
    edit_locks.check_write(invoice, user)
    check_version(invoice, expected_version)
    _check_company_currency(company)
    customer = _lock_customer(invoice.customer)
    if invoice.currency != company.base_currency:
        raise InvoicingError(
            "La moneda de la factura no es la moneda base de la empresa.",
            code="currency_mismatch",
            field="currency",
        )

    profile = CompanyFiscalProfile.objects.first()
    missing = _missing_issuer_data(company, profile)
    if missing:
        raise InvoicingError(
            "Faltan datos fiscales de la empresa para emitir facturas: "
            f"{', '.join(missing)}. Un administrador debe completarlos.",
            code="missing_profile",
        )
    if profile.share_capital is not None and not _fits_currency(
        profile.share_capital, company.base_currency
    ):
        raise InvoicingError(
            f"El capital social ({_num(profile.share_capital)}) tiene más decimales de los "
            f"que admite la moneda {company.base_currency}: un administrador debe "
            "corregirlo en los datos fiscales.",
            code="precision",
            field="share_capital",
        )
    settings = _settings_for_issue(company.pk)

    lines = list(invoice.lines.select_related("account").order_by("line_no"))
    if not lines:
        raise InvoicingError(
            "La factura no tiene líneas: no se puede emitir.", code="required", field="lines"
        )
    total = sum((line.amount for line in lines), ZERO)
    if total != invoice.total:  # el trigger lo impide; por si acaso, fallar cerrado
        raise InvoicingError(
            "El total de la factura no coincide con sus líneas.",
            code="inconsistent_total",
            field="lines",
        )
    if total <= 0:
        raise InvoicingError(
            "El total de la factura debe ser mayor que cero para emitirla.",
            code="positive_required",
            field="lines",
        )
    check_revenue_accounts(
        [(line.account, f"Línea {line.line_no}: la cuenta") for line in lines],
        list(settings.extra_revenue_prefixes),
    )

    current = accounting.today()
    draft_date = invoice.issue_date
    # Estabilizar el estado del periodo de origen hasta emitir (como en compras).
    late_year_id = None
    if draft_date is not None and draft_date <= current:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT status, fiscal_year_id FROM accounting_accountingperiod "
                "WHERE company_id = %s AND %s BETWEEN start_date AND end_date FOR SHARE",
                [invoice.company_id, draft_date],
            )
            source = cursor.fetchone()
        if source and source[0] == PeriodStatus.CLOSED:
            late_year_id = source[1]
    late = late_year_id is not None
    if late and confirmed_issue_date is None:
        raise InvoicingError(
            f"El periodo de la fecha de emisión del borrador ({draft_date.isoformat()}) está "
            "cerrado. Confirma emitir con la fecha de hoy o cambia la fecha del borrador.",
            code="issue_period_closed",
            field="issue_date",
        )
    if confirmed_issue_date is not None and (
        not late or not _is_plain_date(confirmed_issue_date) or confirmed_issue_date != current
    ):
        raise InvoicingError(
            "La fecha propuesta ya no es válida. Revisa la fecha de emisión.",
            code="invalid_date",
            field="issue_date",
        )
    issue_date = confirmed_issue_date or draft_date or current
    if issue_date > current:
        raise InvoicingError(
            f"La fecha de emisión ({issue_date.isoformat()}) no puede ser posterior a hoy "
            f"({current.isoformat()}).",
            code="future_date",
            field="issue_date",
        )
    fiscal_year = FiscalYear.objects.filter(
        start_date__lte=issue_date, end_date__gte=issue_date
    ).first()
    if fiscal_year is None:
        raise InvoicingError(
            f"No se puede emitir con fecha {issue_date.isoformat()}: ningún ejercicio contable "
            "de la empresa cubre esa fecha. Un administrador debe crear el ejercicio antes.",
            code="missing_fiscal_year",
            field="issue_date",
        )
    try:
        target_year_id = accounting._lock_open_period(issue_date)  # FOR SHARE, con sus mensajes
    except accounting.AccountingError as exc:
        raise InvoicingError(
            str(exc).replace("contabilizar", "emitir la factura"),
            code="period_unavailable",
            field="issue_date",
        ) from exc
    if late and target_year_id != late_year_id:
        raise InvoicingError(
            f"La fecha del borrador ({draft_date.isoformat()}) pertenece a un ejercicio "
            "distinto del de hoy: no se cambia de ejercicio automáticamente. Revisa la fecha "
            "de emisión del borrador.",
            code="period_unavailable",
            field="issue_date",
        )

    due_date = invoice.due_date
    if due_date is None:
        # POR VERIFICAR: con fecha confirmada, el plazo cuenta desde hoy, no desde la entrega.
        term = customer.payment_term_days or 0
        due_date = issue_date + datetime.timedelta(days=term)
    if due_date < issue_date:
        raise InvoicingError(
            f"El vencimiento ({due_date.isoformat()}) no puede ser anterior a la fecha de "
            f"emisión ({issue_date.isoformat()}).",
            code="before_issue",
            field="due_date",
        )

    # Serie del ejercicio (bloqueo exclusivo hasta el final) y, bajo ese bloqueo, el orden
    # de las fechas: así número y fecha van siempre en el mismo orden.
    sequence_number = _next_invoice_number(fiscal_year)
    last = (
        Invoice.objects.filter(fiscal_year=fiscal_year, status=InvoiceStatus.ISSUED)
        .exclude(pk=invoice.pk)
        .aggregate(last_date=Max("issue_date"))["last_date"]
    )
    if last is not None and issue_date < last:
        raise InvoicingError(
            f"La fecha de emisión ({issue_date.isoformat()}) no puede ser anterior a la de la "
            f"última factura emitida de la serie ({last.isoformat()}): número y fecha deben "
            "ir en el mismo orden.",
            code="out_of_order",
            field="issue_date",
        )
    number = format_invoice_number(invoice_series_year(fiscal_year.start_date), sequence_number)

    # Asiento: cargo al cliente por el total; abono por cuenta de ingresos (por código).
    by_account: dict[int, Decimal] = defaultdict(lambda: ZERO)
    accounts: dict[int, Account] = {}
    for line in lines:
        by_account[line.account_id] += line.amount
        accounts[line.account_id] = line.account
    description = f"Factura {number} - {customer.name}"[:255]
    entry_lines = [
        accounting.LineInput(
            account=settings.receivable_account, debit=total, party=customer, description=number
        )
    ]
    entry_lines += [
        accounting.LineInput(account=accounts[pk], credit=amount, description=number)
        for pk, amount in sorted(by_account.items(), key=lambda item: accounts[item[0]].code)
        if amount > 0
    ]
    # POR VERIFICAR con asesor (4a-bis): una venta de un periodo cerrado se contabiliza en la
    # fecha de emisión (hoy), no el primer día abierto (AUDCIF art. 22, 4.º), y la fecha de
    # entrega no pasa a ``operation_date`` (el trigger de 0022 exige el primer día abierto).
    entry = accounting.post_invoice_entry(
        journal=settings.sales_journal,
        date=issue_date,
        description=description,
        document_reference=number,
        document_date=issue_date,
        lines=entry_lines,
        user=user,
    )

    # Copia fija: el cliente está bloqueado FOR SHARE desde el principio (``customer`` es
    # su estado confirmado, el mismo de la descripción del asiento) y el emisor por el
    # bloqueo de la empresa; el perfil se relee para copiar los datos confirmados.
    profile = CompanyFiscalProfile.objects.get(pk=profile.pk)
    invoice.status = InvoiceStatus.ISSUED
    invoice.issue_date = issue_date
    invoice.due_date = due_date
    invoice.fiscal_year = fiscal_year
    invoice.sequence_number = sequence_number
    invoice.number = number
    invoice.journal_entry = entry
    invoice.issued_by = user
    invoice.issued_at = Now()
    invoice.issuer_legal_name = profile.legal_name
    invoice.issuer_tax_id = company.tax_id  # la base exige que sea igual
    invoice.issuer_street_address = profile.street_address
    invoice.issuer_city = profile.city
    invoice.issuer_region = profile.region
    invoice.issuer_country = profile.country
    invoice.issuer_type = profile.issuer_type
    invoice.issuer_legal_form = profile.legal_form
    invoice.issuer_share_capital = profile.share_capital
    invoice.issuer_trade_register_number = profile.trade_register_number
    invoice.issuer_trade_register_place = profile.trade_register_place
    invoice.customer_name = customer.name
    invoice.customer_tax_id = customer.tax_id
    invoice.customer_address = customer.address
    invoice.customer_city = customer.city
    invoice.customer_country = customer.country
    invoice.customer_kind = customer.kind
    invoice.version += 1
    invoice.save(update_fields=ISSUE_UPDATE_FIELDS)
    with connection.cursor() as cursor:
        cursor.execute(f"SET CONSTRAINTS {ISSUE_DEFERRED_CHECKS} IMMEDIATE")
        cursor.execute(f"SET CONSTRAINTS {ISSUE_DEFERRED_CHECKS} DEFERRED")
    invoice.refresh_from_db()

    notices = [InvoiceWarning(VAT_NOT_INCLUDED_CODE, VAT_NOT_INCLUDED_WARNING)]
    if customer.kind == PartyKind.COMPANY and not customer.tax_id:
        notices.append(
            InvoiceWarning(
                MISSING_CUSTOMER_TAX_ID_CODE,
                MISSING_CUSTOMER_TAX_ID_WARNING.format(name=customer.name),
            )
        )
    delivery = delivery_notice(invoice)  # P30, POR VERIFICAR (8.1); no bloquea
    if delivery is not None:
        notices.append(delivery)
    audit.record(
        action=AuditAction.ISSUE,
        obj=invoice,
        user=user,
        changes={
            "status": [InvoiceStatus.DRAFT, InvoiceStatus.ISSUED],
            "number": number,
            "issue_date": issue_date.isoformat(),
            **({"draft_issue_date": draft_date.isoformat()} if late else {}),
            "due_date": due_date.isoformat(),
            "delivery_date": (invoice.delivery_date.isoformat() if invoice.delivery_date else None),
            "total": str(total),
            "journal_entry": entry.number,
            "customer": {"id": customer.pk, "name": customer.name, "tax_id": customer.tax_id},
            # La dirección del cliente no va a la auditoría (datos de contacto, D-064).
            "issuer": {
                "legal_name": invoice.issuer_legal_name,
                "tax_id": invoice.issuer_tax_id,
                "street_address": invoice.issuer_street_address,
                "city": invoice.issuer_city,
                "trade_register_number": invoice.issuer_trade_register_number,
            },
            "warnings": [item.message for item in notices],
            "warning_codes": [item.code for item in notices],
        },
    )
    return IssueResult(invoice=invoice, notices=notices)


# --------------------------------------------------------------- datos de la empresa

PROFILE_FIELDS = (
    "legal_name",
    "tax_id",
    "street_address",
    "city",
    "region",
    "country",
    "issuer_type",
    "legal_form",
    "share_capital",
    "trade_register_number",
    "trade_register_place",
)
_PROFILE_TEXT_LABELS = {
    "legal_name": "La razón social",
    "street_address": "El domicilio",
    "city": "La ciudad",
    "region": "La región",
    "legal_form": "La forma jurídica",
    "trade_register_number": "El número RCCM",
    "trade_register_place": "El lugar de inscripción en el RCCM",
}


def profile_values(company: Company, profile: CompanyFiscalProfile | None) -> dict:
    """Valores actuales de los datos fiscales (vacíos si aún no hay perfil)."""
    values = {"tax_id": company.tax_id}
    for name in PROFILE_FIELDS:
        if name == "tax_id":
            continue
        values[name] = (
            getattr(profile, name)
            if profile is not None
            else CompanyFiscalProfile._meta.get_field(name).get_default()
        )
    return values


def _clean_profile_value(name: str, value, base_currency: str):
    if name == "issuer_type":
        if not isinstance(value, str) or value not in ["", *IssuerType.values]:
            raise InvoicingError(
                "Tipo de emisor no válido.", code="invalid_choice", field="issuer_type"
            )
        return value
    if name == "tax_id":
        if not isinstance(value, str):
            raise InvoicingError("El NIF debe ser un texto.", code="invalid", field="tax_id")
        value = normalize_tax_id(value)
        if value and (not value.isascii() or not value.isprintable()):
            raise InvoicingError(
                "El NIF solo puede contener letras sin acentos, dígitos y signos ASCII "
                "(los espacios se quitan).",
                code="invalid",
                field="tax_id",
            )
        if len(value) > TAX_ID_MAX_LENGTH:
            raise InvoicingError(
                f"El NIF admite como máximo {TAX_ID_MAX_LENGTH} caracteres.",
                code="max_length",
                field="tax_id",
            )
        return value
    if name == "country":
        if not isinstance(value, str):
            raise InvoicingError(
                "El país debe ser un código ISO 3166-1 de 2 letras (p. ej. GQ).",
                code="invalid",
                field="country",
            )
        value = value.strip()
        value = value.upper() if value.isascii() else value
        if value not in ISO_3166_ALPHA2:
            raise InvoicingError(
                "El país debe ser un código ISO 3166-1 de 2 letras (p. ej. GQ).",
                code="invalid",
                field="country",
            )
        return value
    if name == "share_capital":
        if value is None:
            return None
        value = _check_decimal(
            "El capital social",
            value,
            decimals=accounting.CURRENCY_DECIMALS[base_currency],
            maximum=accounting.MAX_AMOUNT,
        )
        if value < 0:
            raise InvoicingError(
                "El capital social no puede ser negativo.", code="negative", field="share_capital"
            )
        return value
    max_length = CompanyFiscalProfile._meta.get_field(name).max_length
    return _check_text(_PROFILE_TEXT_LABELS[name], value, max_length=max_length, field=name)


def _json(value):
    return _num(value) if isinstance(value, Decimal) else value


@transaction.atomic
def update_fiscal_profile(*, user: User, **changes) -> tuple[Company, CompanyFiscalProfile]:
    """Cambia los datos fiscales y mercantiles de la empresa activa (``PROFILE_FIELDS``;
    al menos uno). Solo el administrador (decisión del usuario). Auditoría con el valor
    anterior y el nuevo de cada campo que cambia (son datos de una persona jurídica, no
    datos personales de contacto). El NIF se guarda en ``Company.tax_id``, normalizado
    como el de los terceros (sin espacios y en mayúsculas; formato POR VERIFICAR).

    Bloquea la empresa FOR NO KEY UPDATE (espera a las emisiones en curso, que la bloquean
    FOR SHARE): no llamar en una transacción que contabiliza."""
    require_company_role(user, permissions.MANAGE_FISCAL_PROFILE_ROLES)
    if not changes:
        raise InvoicingError("Indica al menos un campo que cambiar.", code="no_changes")
    unknown = sorted(set(changes) - set(PROFILE_FIELDS))
    if unknown:
        raise TypeError(f"Campos de datos fiscales no admitidos: {', '.join(unknown)}.")
    company = Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    profile = CompanyFiscalProfile.objects.first()
    before = profile_values(company, profile)
    clean = {
        name: _clean_profile_value(name, value, company.base_currency)
        for name, value in changes.items()
    }
    diff = {name: [before[name], value] for name, value in clean.items() if before[name] != value}
    if not diff:
        return company, profile
    if "tax_id" in diff:
        company.tax_id = clean["tax_id"]
        company.save(update_fields=["tax_id"])
    profile_changes = {k: v for k, v in clean.items() if k != "tax_id" and k in diff}
    if profile is None:
        profile = CompanyFiscalProfile.objects.create(updated_by=user, **profile_changes)
    elif profile_changes:
        for name, value in profile_changes.items():
            setattr(profile, name, value)
        profile.updated_by = user
        profile.save(update_fields=[*profile_changes, "updated_by", "updated_at"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=profile if profile is not None else company,
        user=user,
        changes={name: [_json(old), _json(new)] for name, (old, new) in diff.items()},
    )
    return company, profile


SETTINGS_FIELDS = (
    "sales_journal",
    "receivable_account",
    "default_revenue_account",
    "extra_revenue_prefixes",
)


def _clean_prefixes(value) -> list[str]:
    """Prefijos de ingresos adicionales (además de 70; 709 y 70x9 siempre excluidas):
    lista de textos; se quitan espacios y repetidos y se ordenan. Cada uno, de la clase 7
    con 2 a 10 cifras y sin empezar por 72, 73, 78, 79, 709 ni 70x9 (decisión del usuario)."""
    if not isinstance(value, list | tuple):
        raise InvoicingError(
            "Los prefijos de ingresos deben ser una lista de textos.",
            code="invalid",
            field="extra_revenue_prefixes",
        )
    clean = set()
    for prefix in value:
        if not isinstance(prefix, str):
            raise InvoicingError(
                "Los prefijos de ingresos deben ser una lista de textos.",
                code="invalid",
                field="extra_revenue_prefixes",
            )
        prefix = prefix.strip()
        problem = revenue_prefix_problem(prefix)
        if problem:
            raise InvoicingError(
                f"El prefijo «{prefix[:20]}» no es válido: {problem}.",
                code="invalid_prefix",
                field="extra_revenue_prefixes",
            )
        clean.add(prefix)
    if len(clean) > MAX_EXTRA_REVENUE_PREFIXES:
        raise InvoicingError(
            f"Se admiten como máximo {MAX_EXTRA_REVENUE_PREFIXES} prefijos de ingresos "
            "adicionales.",
            code="too_many_prefixes",
            field="extra_revenue_prefixes",
        )
    return sorted(clean)


def _check_settings_value(name: str, value, extra_prefixes):
    if value is None:
        return None
    company_id = require_current_company_id()
    if name == "sales_journal":
        if not isinstance(value, Journal) or value.company_id != company_id:
            raise InvoicingError(
                "El diario no existe en esta empresa.", code="not_found", field="sales_journal"
            )
        value = Journal.objects.get(pk=value.pk)
        if not value.is_active:
            raise InvoicingError(
                f"El diario {value.code} está desactivado.",
                code="inactive_journal",
                field="sales_journal",
            )
        return value
    if name == "default_revenue_account":
        return check_revenue_account(value, "La cuenta de ingresos por defecto", extra_prefixes)
    # receivable_account
    if not isinstance(value, Account) or value.company_id != company_id:
        raise InvoicingError(
            "La cuenta de clientes no existe en esta empresa.",
            code="not_found",
            field="receivable_account",
        )
    value = Account.objects.get(pk=value.pk)
    if not value.code.startswith(RECEIVABLE_ACCOUNT_PREFIX):
        raise InvoicingError(
            f"La cuenta de clientes ({value.code}) debe empezar por {RECEIVABLE_ACCOUNT_PREFIX} "
            "(decisión del usuario).",
            code="invalid_receivable",
            field="receivable_account",
        )
    if not value.is_active:
        raise InvoicingError(
            f"La cuenta de clientes {value.code} está desactivada.",
            code="inactive_account",
            field="receivable_account",
        )
    if not value.allows_posting or Account.objects.filter(parent=value).exists():
        raise InvoicingError(
            f"La cuenta de clientes {value.code} es de agrupación o tiene subcuentas: usa una "
            "subcuenta que admita movimientos.",
            code="not_postable",
            field="receivable_account",
        )
    if not value.requires_party:
        raise InvoicingError(
            f"La cuenta de clientes {value.code} debe exigir tercero (cuenta colectiva con el "
            "cliente en cada línea); un administrador puede marcarla.",
            code="receivable_requires_party",
            field="receivable_account",
        )
    return value


def _code(obj) -> str | None:
    return None if obj is None else obj.code


def _audit_value(name: str, value):
    if name == "extra_revenue_prefixes":
        return list(value or [])
    return _code(value)


def _same(name: str, old, new) -> bool:
    if name == "extra_revenue_prefixes":
        return list(old or []) == list(new or [])
    return (old.pk if old else None) == (new.pk if new else None)


@transaction.atomic
def update_invoicing_settings(*, user: User, **changes) -> InvoicingSettings:
    """Cambia el diario de ventas, la cuenta de clientes, la cuenta de ingresos por
    defecto o los prefijos de ingresos adicionales (al menos uno; ``None`` quita una
    cuenta o el diario). Administrador y contador (decisión del usuario). Auditoría con
    los códigos (o prefijos) anterior y nuevo.

    Reglas (decisiones del usuario; también en la base, ``invoicing_settings_rules``;
    plan SYSCOHADA POR VERIFICAR, SY1 y SY2): la cuenta de clientes empieza por 41; la de
    ingresos por defecto debe estar admitida (70 salvo 709 y 70x9, o un prefijo adicional) con
    los prefijos que queden; los prefijos adicionales son de la clase 7."""
    require_company_role(user, permissions.MANAGE_INVOICING_SETTINGS_ROLES)
    if not changes:
        raise InvoicingError("Indica al menos un campo que cambiar.", code="no_changes")
    unknown = sorted(set(changes) - set(SETTINGS_FIELDS))
    if unknown:
        raise TypeError(f"Campos de configuración no admitidos: {', '.join(unknown)}.")
    settings = InvoicingSettings.objects.select_for_update(no_key=True).first()
    clean = {}
    if "extra_revenue_prefixes" in changes:
        clean["extra_revenue_prefixes"] = _clean_prefixes(changes["extra_revenue_prefixes"])
    prefixes = clean.get(
        "extra_revenue_prefixes", list(settings.extra_revenue_prefixes) if settings else []
    )
    for name in ("sales_journal", "receivable_account", "default_revenue_account"):
        if name in changes:
            clean[name] = _check_settings_value(name, changes[name], prefixes)
    # Si cambian los prefijos, la cuenta por defecto que se queda debe seguir admitida.
    if (
        "extra_revenue_prefixes" in clean
        and "default_revenue_account" not in clean
        and settings is not None
        and settings.default_revenue_account_id is not None
    ):
        check_revenue_account(
            settings.default_revenue_account,
            "La cuenta de ingresos por defecto (cámbiala antes de quitar su prefijo)",
            prefixes,
        )
    before = {name: getattr(settings, name) if settings else None for name in SETTINGS_FIELDS}
    diff = {
        name: [_audit_value(name, before[name]), _audit_value(name, value)]
        for name, value in clean.items()
        if not _same(name, before[name], value)
    }
    if not diff:
        return settings
    if settings is None:
        # Primera configuración: alta (CREATE), con los valores iniciales como cambio.
        settings = InvoicingSettings.objects.create(updated_by=user, **clean)
        action = AuditAction.CREATE
    else:
        for name, value in clean.items():
            setattr(settings, name, value)
        settings.updated_by = user
        settings.save(update_fields=[*clean, "updated_by", "updated_at"])
        action = AuditAction.UPDATE
    audit.record(action=action, obj=settings, user=user, changes=diff)
    return settings
