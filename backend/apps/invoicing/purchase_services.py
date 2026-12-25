"""Servicios de las facturas de compra (función 6b). La lógica de negocio va aquí, no en
vistas ni serializers. Mismo esquema que ``apps.invoicing.services`` (6a): empresa activa
obligatoria, transacción, rol comprobado con ``require_company_role`` (tabla de
``apps.invoicing.permissions``) y auditoría de cada cambio.

AVISO: sin IVA soportado en la 6b (como D-069): cada registro devuelve siempre el aviso
fijo ``VAT_NOT_REGISTERED_WARNING`` (como D-083).

Base sin IVA de la factura del proveedor (columna ``supplier_total``, decisiones del
usuario): obligatoria; hasta la función 7 es la base (total sin IVA) que figura en la
factura del proveedor (en la función 7 pasará a ser el total con IVA). En borrador puede
no coincidir con la suma de las líneas (aviso ``SUPPLIER_TOTAL_MISMATCH_WARNING``); para
registrar debe coincidir exactamente (error con la diferencia; también lo exige la base).
Sin línea de ajuste por redondeo: se decide en la función 7.

Fecha de registro anterior a la de una factura ya registrada de la serie (decisión del
usuario): se admite, pero el registro devuelve el aviso ``OUT_OF_DATE_ORDER_WARNING`` (el
número FC queda fuera del orden de fechas y el libro de ese periodo cambia). POR
VERIFICAR con un contador local (FA10/FA16) si la numeración de las facturas recibidas
debe seguir el orden de fechas.

ORDEN DE BLOQUEOS AL REGISTRAR (el mismo que la emisión de la 6a, con las tablas de
compras): empresa (FOR SHARE) -> factura de compra (FOR NO KEY UPDATE) -> proveedor
(FOR SHARE) -> configuración de compras (FOR SHARE) -> periodo (FOR SHARE) -> serie de
facturas recibidas del ejercicio (fila de ``invoicing_purchaseinvoicesequence``,
exclusiva) -> [asiento: diario -> cuentas -> terceros -> número de registro -> serie del
diario] -> [trigger de la factura: empresa, proveedor y configuración FOR SHARE, ya
bloqueados].
- La serie de facturas recibidas es otra tabla, no ``accounting_sequence``; solo el
  registro la toma, siempre antes del número de registro de asientos. Una emisión de
  venta toma la serie de ventas, nunca la de compras: no hay ciclo entre ambas.
- El proveedor se bloquea FOR SHARE antes que el asiento (que lo vuelve a bloquear en el
  mismo modo): quien edita o desactiva un tercero solo bloquea el tercero.
- Borradores: empresa (FOR SHARE) -> factura (FOR NO KEY UPDATE al editar, FOR UPDATE al
  borrar). El trigger de líneas bloquea la factura FOR SHARE.
- Configuración de compras: quien la edita solo bloquea su fila (FOR NO KEY UPDATE).

Número del proveedor repetido (decisión del usuario): entre facturas REGISTRADAS del
mismo proveedor no se repite (forma normalizada, ``normalize_supplier_invoice_number``):
el registro lo comprueba con la serie ya bloqueada y, si dos registros de ejercicios
distintos compiten, el índice único parcial de la base hace fallar al segundo, que se
traduce en el mismo error. En borrador solo se avisa (``purchase_draft_warnings``).
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, connection, transaction
from django.db.models.functions import Now

from apps.accounting import services as accounting
from apps.accounting.models import (
    LEGACY_DOCUMENT_REFERENCE,
    ZERO,
    Account,
    FiscalYear,
    Journal,
    PeriodStatus,
)
from apps.core import audit
from apps.core.models import AuditAction, Company, User
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id
from apps.parties.models import Party, PartyKind

from . import edit_locks, permissions
from .models import (
    DISCOUNT_DECIMALS,
    HUNDRED,
    LINE_DESCRIPTION_MAX_LENGTH,
    NOTES_MAX_LENGTH,
    PRICE_DECIMALS,
    QUANTITY_DECIMALS,
)
from .purchase_models import (
    EXPENSE_CLASS_PREFIX,
    MAX_EXTRA_EXPENSE_PREFIXES,
    MAX_PURCHASE_INVOICE_LINES,
    SUPPLIER_NUMBER_MAX_LENGTH,
    SUPPLIER_SNAPSHOT_FIELDS,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseInvoiceStatus,
    PurchasingSettings,
    expense_account_allowed,
    expense_prefix_problem,
    expense_rule_text,
    format_purchase_number,
    normalize_supplier_invoice_number,
    payable_account_allowed,
    payable_rule_text,
    purchase_series_year,
)
from .services import (
    MAX_QUANTITY,
    MAX_UNIT_PRICE,
    InvoiceLineInput,
    InvoicingError,
    _audit_lines,
    _check_company_currency,
    _check_decimal,
    _check_text,
    _CleanLine,
    _is_plain_date,
    _lines_diff,
    _lock_company_shared,
    _num,
    check_version,
    line_amount,
)

# Línea de un borrador de compra: la misma forma que la de venta (``account`` None = cuenta
# de gasto por defecto de la configuración de compras).
PurchaseLineInput = InvoiceLineInput

# Comprobaciones diferidas que el registro adelanta: número sin huecos y justificante con
# forma de factura de venta solo si es el de esta factura de compra (accounting 0020).
SEQUENCE_DEFERRED_CHECKS = "invoicing_purchase_sequence_used"
REGISTER_DEFERRED_CHECKS = f"{SEQUENCE_DEFERRED_CHECKS}, accounting_invoice_reference_reserved"
SUPPLIER_NUMBER_CONSTRAINT = "purchase_invoice_unique_supplier_number"
MAX_NORMALIZED_LENGTH = SUPPLIER_NUMBER_MAX_LENGTH * 3

# Aviso FIJO de todo registro (decisiones del usuario, como D-083): sin IVA soportado.
VAT_NOT_REGISTERED_WARNING = (
    "Esta factura de compra se ha registrado sin el IVA soportado: el sistema aún no "
    "gestiona el IVA (función 7), así que el registro no es apto para uso real hasta "
    "entonces. Indica como importe de la factura la base sin IVA de la factura del "
    "proveedor y no metas el IVA como una línea de gasto. Las facturas de compra no deben "
    "usarse en producción hasta la función 7."
)
OUT_OF_DATE_ORDER_WARNING = (
    "La fecha de registro ({date}) es anterior a la de la factura de compra {last_number} "
    "({last_date}), ya registrada: el número {number} queda fuera del orden de fechas de la "
    "serie y el libro de facturas recibidas de ese periodo cambia (puede que ya se hubiera "
    "consultado o presentado). Cierra los periodos en cuanto estén revisados para evitarlo."
)
MISSING_SUPPLIER_TAX_ID_WARNING = (
    "El proveedor {name} es una persona jurídica sin NIF. La factura se ha registrado, pero "
    "puede que el NIF del proveedor sea necesario (POR VERIFICAR con el contador)."
)
DUPLICATE_REGISTERED_WARNING = (
    "El proveedor ya tiene registrada la factura {number} con el número «{supplier_number}»: "
    "esta no se podrá registrar con el mismo número."
)
DUPLICATE_DRAFT_WARNING = (
    "Hay otro borrador (id {pk}) del mismo proveedor con el número «{supplier_number}»."
)
SUPPLIER_TOTAL_MISMATCH_WARNING = (
    "La base sin IVA de la factura del proveedor ({supplier_total}) no coincide con la suma "
    "de las líneas ({total}); diferencia: {difference}. No se podrá registrar hasta que "
    "coincidan."
)
UNCOMPARABLE_NUMBER_MESSAGE = (
    "El número de la factura del proveedor contiene caracteres que el sistema no puede "
    "comparar de forma fiable (letras muy recientes de Unicode): escríbelo con otras letras "
    "o cifras."
)


# --------------------------------------------------------------------------- comunes


def _check_supplier_number(value) -> tuple[str, str]:
    """Número de la factura del proveedor: texto obligatorio, sin controles ni
    invisibles, como mucho ``SUPPLIER_NUMBER_MAX_LENGTH`` caracteres, con al menos una
    letra o cifra. Devuelve (número recortado, forma normalizada)."""
    number = _check_text(
        "El número de la factura del proveedor",
        value,
        max_length=SUPPLIER_NUMBER_MAX_LENGTH,
        field="supplier_invoice_number",
        required=True,
    )
    if number == LEGACY_DOCUMENT_REFERENCE:
        raise InvoicingError(
            "Ese número de factura del proveedor no es válido.",
            code="invalid_number",
            field="supplier_invoice_number",
        )
    normalized = normalize_supplier_invoice_number(number)
    if not normalized:
        raise InvoicingError(
            "El número de la factura del proveedor debe contener al menos una letra o una cifra.",
            code="required",
            field="supplier_invoice_number",
        )
    if len(normalized) > MAX_NORMALIZED_LENGTH:
        raise InvoicingError(
            "El número de la factura del proveedor es demasiado largo.",
            code="max_length",
            field="supplier_invoice_number",
        )
    if not number.isascii():
        # La base exige que el normalizado sea el de su propio cálculo
        # (``invoicing_supplier_number_key``, invoicing 0005); con ASCII coinciden siempre.
        with connection.cursor() as cursor:
            cursor.execute("SELECT invoicing_supplier_number_key(%s)", [number])
            if cursor.fetchone()[0] != normalized:
                raise InvoicingError(
                    UNCOMPARABLE_NUMBER_MESSAGE,
                    code="invalid_number",
                    field="supplier_invoice_number",
                )
    return number, normalized


def _check_supplier_total(value, currency: str) -> Decimal:
    """Base sin IVA de la factura del proveedor: decimal positivo con los decimales de la
    moneda (XAF sin decimales) y no mayor que el importe máximo."""
    label = "La base sin IVA de la factura del proveedor"
    if value is None:
        raise InvoicingError(f"{label} es obligatoria.", code="required", field="supplier_total")
    value = _check_decimal(
        label,
        value,
        decimals=accounting.CURRENCY_DECIMALS[currency],
        maximum=accounting.MAX_AMOUNT,
        field="supplier_total",
    )
    if value <= 0:
        raise InvoicingError(
            f"{label} debe ser mayor que cero.", code="positive_required", field="supplier_total"
        )
    return value


def _check_supplier(supplier) -> Party:
    """Proveedor: tercero de la empresa activa, activo y marcado como proveedor."""
    if not isinstance(supplier, Party) or supplier.company_id != require_current_company_id():
        raise InvoicingError(
            "El proveedor no existe en esta empresa.", code="not_found", field="supplier"
        )
    supplier = Party.objects.get(pk=supplier.pk)  # estado actual
    if not supplier.is_active:
        raise InvoicingError(
            f"El proveedor {supplier} está desactivado.", code="inactive_supplier", field="supplier"
        )
    if not supplier.is_supplier:
        raise InvoicingError(
            f"El tercero {supplier} no está marcado como proveedor: márcalo antes de "
            "registrarle facturas.",
            code="not_supplier",
            field="supplier",
        )
    return supplier


def _lock_supplier(supplier) -> Party:
    """Proveedor bloqueado FOR SHARE y validado con su estado confirmado."""
    if not isinstance(supplier, Party) or supplier.company_id != require_current_company_id():
        raise InvoicingError(
            "El proveedor no existe en esta empresa.", code="not_found", field="supplier"
        )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM parties_party WHERE id = %s AND company_id = %s FOR SHARE",
            [supplier.pk, supplier.company_id],
        )
    return _check_supplier(supplier)


def _check_dates(supplier_invoice_date, registration_date, due_date) -> None:
    """Fechas de un borrador: la del proveedor es obligatoria y no futura; registro y
    vencimiento, si se indican, no anteriores a ella. La fecha de registro no futura y
    en periodo abierto se exige al registrar."""
    if not _is_plain_date(supplier_invoice_date):
        raise InvoicingError(
            "La fecha de la factura del proveedor es obligatoria.",
            code="required",
            field="supplier_invoice_date",
        )
    if registration_date is not None and not _is_plain_date(registration_date):
        raise InvoicingError(
            "La fecha de registro no es válida.", code="invalid_date", field="registration_date"
        )
    if due_date is not None and not _is_plain_date(due_date):
        raise InvoicingError(
            "La fecha de vencimiento no es válida.", code="invalid_date", field="due_date"
        )
    current = accounting.today()
    if supplier_invoice_date > current:
        raise InvoicingError(
            f"La fecha de la factura del proveedor ({supplier_invoice_date.isoformat()}) no "
            f"puede ser posterior a hoy ({current.isoformat()}).",
            code="future_date",
            field="supplier_invoice_date",
        )
    if registration_date is not None and registration_date < supplier_invoice_date:
        raise InvoicingError(
            f"La fecha de registro ({registration_date.isoformat()}) no puede ser anterior a "
            f"la de la factura del proveedor ({supplier_invoice_date.isoformat()}).",
            code="before_supplier_date",
            field="registration_date",
        )
    if due_date is not None and due_date < supplier_invoice_date:
        raise InvoicingError(
            f"El vencimiento ({due_date.isoformat()}) no puede ser anterior a la fecha de la "
            f"factura del proveedor ({supplier_invoice_date.isoformat()}).",
            code="before_supplier_date",
            field="due_date",
        )


# --------------------------------------------------------------------------- cuentas


def check_expense_accounts(candidates, extra_prefixes, *, line_fields=False) -> dict[int, Account]:
    """Valida en lote las cuentas de gasto de una factura de compra (también en la base,
    ``invoicing_purchase_line_guard`` e ``invoicing_purchase_invoice_guard``): de la
    empresa activa, de la clase 6, admitidas por la regla de gastos
    (``expense_account_allowed``), activas, que admiten movimientos, sin subcuentas y sin
    tercero obligatorio. Devuelve el estado actual de cada cuenta por id."""
    company_id = require_current_company_id()
    labels: dict[int, tuple[str, str]] = {}
    for index, (account, label) in enumerate(candidates):
        field = f"lines.{index}.account" if line_fields else "default_expense_account"
        if not isinstance(account, Account) or account.company_id != company_id:
            raise InvoicingError(
                f"{label} no existe en esta empresa.", code="account_not_found", field=field
            )
        labels.setdefault(account.pk, (label, field))
    if not labels:
        return {}
    fresh = Account.objects.in_bulk(list(labels))
    with_children = set(
        Account.objects.filter(parent_id__in=list(labels)).values_list("parent_id", flat=True)
    )
    for pk, (label, field) in labels.items():
        account = fresh.get(pk)
        if account is None:
            raise InvoicingError(
                f"{label} no existe en esta empresa.", code="account_not_found", field=field
            )
        if not account.code.startswith(EXPENSE_CLASS_PREFIX):
            raise InvoicingError(
                f"{label} ({account.code}) debe ser de la clase {EXPENSE_CLASS_PREFIX} (gastos).",
                code="expense_class",
                field=field,
            )
        if not expense_account_allowed(account.code, extra_prefixes):
            raise InvoicingError(
                f"{label} ({account.code}) no está admitida en las facturas de compra: usa "
                f"una cuenta {expense_rule_text(extra_prefixes)}, o pide que se admita su "
                "prefijo en la configuración de compras.",
                code="expense_not_allowed",
                field=field,
            )
        if not account.is_active:
            raise InvoicingError(
                f"{label} ({account.code}) está desactivada.", code="inactive_account", field=field
            )
        if not account.allows_posting or pk in with_children:
            raise InvoicingError(
                f"{label} ({account.code}) es de agrupación o tiene subcuentas: usa una "
                "subcuenta que admita movimientos.",
                code="not_postable",
                field=field,
            )
        if account.requires_party:
            raise InvoicingError(
                f"{label} ({account.code}) exige tercero: no sirve para gastos.",
                code="party_required",
                field=field,
            )
    return fresh


def check_expense_account(account, label: str = "La cuenta de gasto", extra_prefixes=()):
    return check_expense_accounts([(account, label)], extra_prefixes)[account.pk]


def _price_line(n, quantity, unit_price, discount_percent, currency):
    quantity = _check_decimal(
        f"Línea {n}: la cantidad",
        quantity,
        decimals=QUANTITY_DECIMALS,
        maximum=MAX_QUANTITY,
        field=f"lines.{n - 1}.quantity",
    )
    if quantity <= 0:
        raise InvoicingError(
            f"Línea {n}: la cantidad debe ser mayor que cero.",
            code="positive_required",
            field=f"lines.{n - 1}.quantity",
        )
    unit_price = _check_decimal(
        f"Línea {n}: el precio unitario",
        unit_price,
        decimals=PRICE_DECIMALS,
        maximum=MAX_UNIT_PRICE,
        field=f"lines.{n - 1}.unit_price",
    )
    if unit_price < 0:
        raise InvoicingError(
            f"Línea {n}: el precio unitario no puede ser negativo.",
            code="negative",
            field=f"lines.{n - 1}.unit_price",
        )
    discount = _check_decimal(
        f"Línea {n}: el descuento",
        discount_percent,
        decimals=DISCOUNT_DECIMALS,
        maximum=HUNDRED,
        field=f"lines.{n - 1}.discount_percent",
    )
    if discount < 0:
        raise InvoicingError(
            f"Línea {n}: el descuento no puede ser negativo.",
            code="negative",
            field=f"lines.{n - 1}.discount_percent",
        )
    amount = line_amount(quantity, unit_price, discount, currency)
    if amount > accounting.MAX_AMOUNT:
        raise InvoicingError(
            f"Línea {n}: el importe supera el máximo admitido.",
            code="amount_limit",
            field=f"lines.{n - 1}",
        )
    return quantity, unit_price, discount, amount


def _checked_total(amounts):
    total = sum(amounts, ZERO)
    if total > accounting.MAX_AMOUNT:
        raise InvoicingError(
            "El total de la factura supera el importe máximo admitido.",
            code="amount_limit",
            field="lines",
        )
    return total


def preview_purchase(lines, *, user):
    """Cálculo sin escritura, con las mismas escalas, redondeo y límites del borrador."""
    require_company_role(user, permissions.MANAGE_PURCHASE_INVOICE_ROLES)
    company = Company.objects.get(pk=require_current_company_id())
    _check_company_currency(company)
    currency = company.base_currency
    amounts = [
        _price_line(
            n, line["quantity"], line["unit_price"], line.get("discount_percent", ZERO), currency
        )[3]
        for n, line in enumerate(lines, start=1)
    ]
    return currency, amounts, _checked_total(amounts)


def _clean_lines(lines, *, currency: str) -> list[_CleanLine]:
    """Mismas comprobaciones que las líneas de venta (``services._clean_lines``), con la
    cuenta de gasto por defecto y la regla de gastos de la configuración de compras."""
    if not isinstance(lines, list | tuple):
        raise InvoicingError("Las líneas deben ser una lista.", code="invalid", field="lines")
    if len(lines) > MAX_PURCHASE_INVOICE_LINES:
        raise InvoicingError(
            f"Una factura de compra admite como máximo {MAX_PURCHASE_INVOICE_LINES} líneas.",
            code="too_many_lines",
            field="lines",
        )
    settings = PurchasingSettings.objects.select_related("default_expense_account").first()
    default_account = settings.default_expense_account if settings else None
    extra_prefixes = list(settings.extra_expense_prefixes) if settings else []
    clean = []
    for n, line in enumerate(lines, start=1):
        if not isinstance(line, InvoiceLineInput):
            raise TypeError("Cada línea debe ser un PurchaseLineInput.")
        description = _check_text(
            f"Línea {n}: la descripción",
            line.description,
            max_length=LINE_DESCRIPTION_MAX_LENGTH,
            field=f"lines.{n - 1}.description",
            required=True,
        )
        quantity, unit_price, discount, amount = _price_line(
            n, line.quantity, line.unit_price, line.discount_percent, currency
        )
        account = line.account if line.account is not None else default_account
        if account is None:
            raise InvoicingError(
                f"Línea {n}: indica la cuenta de gasto o configura una cuenta de gasto por "
                "defecto en la configuración de compras.",
                code="expense_required",
                field=f"lines.{n - 1}.account",
            )
        clean.append(_CleanLine(description, quantity, unit_price, discount, account, amount))
    fresh = check_expense_accounts(
        [(line.account, f"Línea {n}: la cuenta") for n, line in enumerate(clean, start=1)],
        extra_prefixes,
        line_fields=True,
    )
    for line in clean:
        line.account = fresh[line.account.pk]
    _checked_total(line.amount for line in clean)
    return clean


def _write_lines(invoice: PurchaseInvoice, lines: list[_CleanLine]) -> None:
    PurchaseInvoiceLine.objects.bulk_create(
        PurchaseInvoiceLine(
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


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _header(invoice: PurchaseInvoice) -> dict:
    return {
        "supplier": invoice.supplier_id,
        "supplier_invoice_number": invoice.supplier_invoice_number,
        "supplier_invoice_date": _iso(invoice.supplier_invoice_date),
        "registration_date": _iso(invoice.registration_date),
        "due_date": _iso(invoice.due_date),
        "notes": invoice.notes,
        "currency": invoice.currency,
        "total": _num(invoice.total),
        "supplier_total": _num(invoice.supplier_total),
    }


# --------------------------------------------------------------------------- borradores


@transaction.atomic
def create_purchase_draft(
    *,
    user: User,
    supplier: Party,
    supplier_invoice_number: str,
    supplier_invoice_date: datetime.date,
    supplier_total: Decimal,
    lines: list[InvoiceLineInput] = (),
    registration_date: datetime.date | None = None,
    due_date: datetime.date | None = None,
    notes: str = "",
) -> PurchaseInvoice:
    """Crea una factura de compra en borrador (sin número de registro). El número y la
    fecha de la factura del proveedor y su total son obligatorios desde el borrador; las
    líneas pueden faltar todavía. Si el número del proveedor ya existe o el total no
    coincide con las líneas, no bloquea: lo dice ``purchase_draft_warnings``."""
    require_company_role(user, permissions.MANAGE_PURCHASE_INVOICE_ROLES)
    company = _lock_company_shared(require_current_company_id())
    _check_company_currency(company)
    supplier = _check_supplier(supplier)
    number, normalized = _check_supplier_number(supplier_invoice_number)
    _check_dates(supplier_invoice_date, registration_date, due_date)
    supplier_total = _check_supplier_total(supplier_total, company.base_currency)
    notes = _check_text("Las observaciones", notes, max_length=NOTES_MAX_LENGTH)
    clean = _clean_lines(list(lines), currency=company.base_currency)
    invoice = PurchaseInvoice.objects.create(
        supplier=supplier,
        currency=company.base_currency,
        supplier_invoice_number=number,
        supplier_invoice_number_normalized=normalized,
        supplier_invoice_date=supplier_invoice_date,
        registration_date=registration_date,
        due_date=due_date,
        notes=notes,
        total=sum((line.amount for line in clean), ZERO),
        supplier_total=supplier_total,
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


def _total_mismatch(invoice: PurchaseInvoice) -> str | None:
    if invoice.supplier_total == invoice.total:
        return None
    return SUPPLIER_TOTAL_MISMATCH_WARNING.format(
        supplier_total=_num(invoice.supplier_total),
        total=_num(invoice.total),
        difference=_num(invoice.supplier_total - invoice.total),
    )


@dataclass(frozen=True)
class PurchaseWarning:
    code: str
    message: str


def purchase_draft_warnings(invoice: PurchaseInvoice) -> list[str]:
    return [item.message for item in draft_notices(invoice)]


def draft_notices(invoice: PurchaseInvoice) -> list[PurchaseWarning]:
    """Avisos que no bloquean al guardar un borrador: el mismo número del proveedor (en
    forma normalizada) ya está en una factura registrada o en otro borrador del mismo
    proveedor; la base sin IVA de la factura del proveedor no coincide con las líneas."""
    if invoice.status != PurchaseInvoiceStatus.DRAFT:
        return []
    others = (
        PurchaseInvoice.objects.filter(
            supplier_id=invoice.supplier_id,
            supplier_invoice_number_normalized=invoice.supplier_invoice_number_normalized,
        )
        .exclude(pk=invoice.pk)
        .order_by("status", "id")
        .values_list("pk", "status", "number", "supplier_invoice_number")
    )
    warnings = []
    for pk, status, number, supplier_number in others:
        if status == PurchaseInvoiceStatus.REGISTERED:
            warnings.append(
                PurchaseWarning(
                    "duplicate_registered",
                    DUPLICATE_REGISTERED_WARNING.format(
                        number=number, supplier_number=supplier_number
                    ),
                )
            )
        else:
            warnings.append(
                PurchaseWarning(
                    "duplicate_draft",
                    DUPLICATE_DRAFT_WARNING.format(pk=pk, supplier_number=supplier_number),
                )
            )
    mismatch = _total_mismatch(invoice)
    if mismatch:
        warnings.append(PurchaseWarning("supplier_total_mismatch", mismatch))
    return warnings


def _lock_invoice(invoice: PurchaseInvoice, *, for_delete: bool = False) -> PurchaseInvoice:
    if (
        not isinstance(invoice, PurchaseInvoice)
        or invoice.company_id != require_current_company_id()
    ):
        raise InvoicingError(
            "La factura de compra no existe en esta empresa.", code="purchase_not_found"
        )
    locked = (
        PurchaseInvoice.objects.select_for_update(no_key=not for_delete)
        .filter(pk=invoice.pk)
        .first()
    )
    if locked is None:
        raise InvoicingError(
            "La factura de compra no existe en esta empresa.", code="purchase_not_found"
        )
    return locked


def _require_draft(invoice: PurchaseInvoice, action: str) -> None:
    if invoice.status != PurchaseInvoiceStatus.DRAFT:
        raise InvoicingError(
            f"La factura de compra {invoice.number} está registrada: no se puede {action}. "
            "Una factura de compra registrada se corregirá con un documento rectificativo.",
            code="already_registered",
        )


EDITABLE_FIELDS = (
    "supplier",
    "supplier_invoice_number",
    "supplier_invoice_date",
    "registration_date",
    "due_date",
    "notes",
    "supplier_total",
    "lines",
)


@transaction.atomic
def edit_purchase_draft(
    invoice: PurchaseInvoice,
    *,
    user: User,
    expected_version: int | None = None,
    edit_token: str | None = None,
    **changes,
) -> PurchaseInvoice:
    """Cambia los campos indicados de un borrador (``EDITABLE_FIELDS``; al menos uno),
    como ``services.edit_draft``. Auditoría con el valor anterior y el nuevo de lo que
    cambia (de las líneas, solo las que cambian); si nada cambia, no hace nada.

    ``expected_version`` como en ``services.edit_draft``: si no coincide,
    ``VersionConflictError`` sin cambios; si algo cambia, la versión sube en 1."""
    require_company_role(user, permissions.MANAGE_PURCHASE_INVOICE_ROLES)
    if not changes:
        raise InvoicingError("Indica al menos un campo que cambiar.", code="no_changes")
    unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
    if unknown:
        raise TypeError(f"Campos de factura de compra no admitidos: {', '.join(unknown)}.")
    company = _lock_company_shared(require_current_company_id())
    invoice = _lock_invoice(invoice)
    _require_draft(invoice, "modificar")
    edit_locks.check_write(invoice, user, edit_token)
    check_version(invoice, expected_version)
    _check_company_currency(company)
    before = _header(invoice)
    old_lines = list(invoice.lines.select_related("account").order_by("line_no"))

    if "supplier" in changes:
        invoice.supplier = _check_supplier(changes["supplier"])
    if "supplier_invoice_number" in changes:
        number, normalized = _check_supplier_number(changes["supplier_invoice_number"])
        invoice.supplier_invoice_number = number
        invoice.supplier_invoice_number_normalized = normalized
    for name in ("supplier_invoice_date", "registration_date", "due_date"):
        if name in changes:
            setattr(invoice, name, changes[name])
    _check_dates(invoice.supplier_invoice_date, invoice.registration_date, invoice.due_date)
    if "notes" in changes:
        invoice.notes = _check_text(
            "Las observaciones", changes["notes"], max_length=NOTES_MAX_LENGTH
        )
    if "supplier_total" in changes:
        invoice.supplier_total = _check_supplier_total(changes["supplier_total"], invoice.currency)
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
    invoice.version += 1  # también si solo cambian las líneas (ver services.edit_draft)
    invoice.save(
        update_fields=[
            "supplier",
            "supplier_invoice_number",
            "supplier_invoice_number_normalized",
            "supplier_invoice_date",
            "registration_date",
            "due_date",
            "notes",
            "total",
            "supplier_total",
            "version",
            "updated_at",
        ]
    )
    if lines_changed:
        PurchaseInvoiceLine.objects.filter(invoice=invoice).delete()
        _write_lines(invoice, new_lines)
        diff["lines"] = [lines_before, lines_after]
    audit.record(action=AuditAction.UPDATE, obj=invoice, user=user, changes=diff)
    return invoice


@transaction.atomic
def delete_purchase_draft(
    invoice: PurchaseInvoice, *, user: User, expected_version: int | None = None
) -> None:
    """Borra un borrador y sus líneas (auditado con el contenido completo, como D-088).
    Una factura de compra registrada no se borra. ``expected_version`` (la API la exige;
    None solo en llamadas internas): si no coincide, ``VersionConflictError`` sin borrar."""
    require_company_role(user, permissions.MANAGE_PURCHASE_INVOICE_ROLES)
    _lock_company_shared(require_current_company_id())
    invoice = _lock_invoice(invoice, for_delete=True)
    _require_draft(invoice, "borrar")
    edit_locks.check_write(invoice, user)
    check_version(invoice, expected_version)
    from . import attachments

    for item in attachments.active(invoice):
        attachments.mark_deleted(item, user)
    lines = list(invoice.lines.select_related("account").order_by("line_no"))
    changes = {**_header(invoice), "status": invoice.status, "lines": _audit_lines(lines)}
    pk = invoice.pk
    audit.record(action=AuditAction.DELETE, obj=invoice, user=user, changes=changes)
    PurchaseInvoiceLine.objects.filter(invoice=invoice).delete()
    PurchaseInvoice.objects.filter(pk=pk).delete()


# --------------------------------------------------------------------------- registro


@dataclass(frozen=True)
class RegisterResult:
    invoice: PurchaseInvoice
    # Siempre el aviso del IVA (el primero) y, si procede, otros.
    notices: list[PurchaseWarning]

    @property
    def warnings(self) -> list[str]:
        return [item.message for item in self.notices]


def _next_purchase_number(fiscal_year: FiscalYear) -> int:
    """Siguiente número de la serie de facturas recibidas del ejercicio, sin huecos (un
    único INSERT ... ON CONFLICT DO UPDATE; la fila queda bloqueada hasta el final)."""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO invoicing_purchaseinvoicesequence (company_id, fiscal_year_id, last_value)
            VALUES (%s, %s, 1)
            ON CONFLICT (company_id, fiscal_year_id)
            DO UPDATE SET last_value = invoicing_purchaseinvoicesequence.last_value + 1
            RETURNING last_value
            """,
            [fiscal_year.company_id, fiscal_year.pk],
        )
        return cursor.fetchone()[0]


def _settings_for_register(company_id: int) -> PurchasingSettings:
    """Configuración de compras bloqueada FOR SHARE y releída."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM invoicing_purchasingsettings WHERE company_id = %s FOR SHARE",
            [company_id],
        )
    settings = PurchasingSettings.objects.select_related(
        "purchase_journal", "payable_account"
    ).first()
    if settings is None or settings.purchase_journal is None:
        raise InvoicingError(
            "Falta configurar el diario de compras en la configuración de compras.",
            code="journal_required",
            field="purchase_journal",
        )
    if settings.payable_account is None:
        raise InvoicingError(
            "Falta configurar la cuenta de proveedores en la configuración de compras.",
            code="payable_required",
            field="payable_account",
        )
    if not payable_account_allowed(settings.payable_account.code):
        raise InvoicingError(
            f"La cuenta de proveedores {settings.payable_account.code} debe empezar por "
            f"{payable_rule_text()}: configura otra en la configuración de compras.",
            code="invalid_payable",
            field="payable_account",
        )
    if not settings.payable_account.requires_party:
        raise InvoicingError(
            f"La cuenta de proveedores {settings.payable_account.code} debe exigir tercero: "
            "un administrador debe marcarla (o configurar otra).",
            code="payable_requires_party",
            field="payable_account",
        )
    return settings


def _registered_duplicate(invoice: PurchaseInvoice) -> PurchaseInvoice | None:
    return (
        PurchaseInvoice.objects.filter(
            supplier_id=invoice.supplier_id,
            supplier_invoice_number_normalized=invoice.supplier_invoice_number_normalized,
            status=PurchaseInvoiceStatus.REGISTERED,
        )
        .exclude(pk=invoice.pk)
        .first()
    )


def _duplicate_error(invoice: PurchaseInvoice, existing_number: str | None) -> InvoicingError:
    where = f" (factura {existing_number})" if existing_number else ""
    return InvoicingError(
        f"El proveedor ya tiene registrada una factura con el número "
        f"«{invoice.supplier_invoice_number}»{where}: no se registra dos veces la misma "
        "factura. Si es otra factura distinta, revisa el número del proveedor.",
        code="duplicate_supplier_number",
        field="supplier_invoice_number",
    )


REGISTER_UPDATE_FIELDS = [
    "status",
    "registration_date",
    "due_date",
    "fiscal_year",
    "sequence_number",
    "number",
    "journal_entry",
    "registered_by",
    "registered_at",
    *SUPPLIER_SNAPSHOT_FIELDS,
    "version",
    "updated_at",
]


@transaction.atomic
def register_purchase_invoice(
    invoice: PurchaseInvoice,
    *,
    user: User,
    expected_total: Decimal | None = None,
    expected_version: int | None = None,
    confirmed_posting_date: datetime.date | None = None,
) -> RegisterResult:
    """Registra un borrador: le da el siguiente número de registro interno de la serie de
    su ejercicio (``FC-AAAA-NNNNNN``), guarda la copia fija del proveedor, contabiliza el
    asiento y la deja inmutable.

    Reglas (decisiones del usuario; también en la base,
    ``invoicing_purchase_invoice_guard``):
    - Si el periodo de la factura está cerrado, el usuario debe confirmar el
      primer día abierto del mismo ejercicio, sin saltar bloqueos.
    - En los demás casos la fecha del asiento es la del registro del borrador o, si falta, hoy
      (Africa/Malabo). No futura, en un periodo abierto y no anterior a la de la factura
      del proveedor. Puede ser anterior a la de otras facturas ya registradas (decisión
      del usuario): el número FC sigue el orden de registro y se avisa
      (``OUT_OF_DATE_ORDER_WARNING``).
    - Vencimiento: el del borrador o fecha de la factura del proveedor + plazo de pago
      como proveedor del tercero (``supplier_payment_term_days``); sin ninguno, la propia
      fecha de la factura (contado).
    - Al menos una línea y total > 0, igual a la base sin IVA de la factura del proveedor;
      cuentas de gasto admitidas por la configuración.
    - Proveedor activo y marcado como proveedor.
    - El número del proveedor no está ya en otra factura REGISTRADA del mismo proveedor
      (forma normalizada).
    - Asiento en el diario de compras configurado: cargo a cada cuenta de gasto por la
      suma de sus líneas y abono a la cuenta de proveedores (40) con el proveedor como
      tercero por el total; justificante = número del proveedor; fecha del justificante =
      fecha de la factura del proveedor.
    - ``warnings`` lleva SIEMPRE primero el aviso del IVA.
    - ``expected_version``: la versión del borrador que el usuario revisó; si cambió,
      ``VersionConflictError`` y no se registra (la API la exige). El registro sube la
      versión en 1. ``expected_total`` (opcional) se mantiene por compatibilidad.
      Un reintento con la misma ``Idempotency-Key`` y el mismo cuerpo repite la
      respuesta guardada sin llegar aquí (sin 409)."""
    require_company_role(user, permissions.REGISTER_PURCHASE_INVOICE_ROLES)
    company = _lock_company_shared(require_current_company_id())
    invoice = _lock_invoice(invoice)
    _require_draft(invoice, "volver a registrar")
    edit_locks.check_write(invoice, user)
    check_version(invoice, expected_version)
    if expected_total is not None and expected_total != invoice.total:
        raise InvoicingError(
            "El total del borrador ha cambiado. Recarga la factura antes de registrar.",
            code="stale_total",
            field="expected_total",
        )
    _check_company_currency(company)
    supplier = _lock_supplier(invoice.supplier)
    if invoice.currency != company.base_currency:
        raise InvoicingError(
            "La moneda de la factura de compra no es la moneda base de la empresa.",
            code="currency_mismatch",
            field="currency",
        )
    settings = _settings_for_register(company.pk)

    lines = list(invoice.lines.select_related("account").order_by("line_no"))
    if not lines:
        raise InvoicingError(
            "La factura de compra no tiene líneas: no se puede registrar.",
            code="required",
            field="lines",
        )
    total = sum((line.amount for line in lines), ZERO)
    if total != invoice.total:  # el trigger lo impide; por si acaso, fallar cerrado
        raise InvoicingError(
            "El total de la factura de compra no coincide con sus líneas.",
            code="inconsistent_total",
            field="lines",
        )
    if total <= 0:
        raise InvoicingError(
            "El total de la factura de compra debe ser mayor que cero.",
            code="positive_required",
            field="lines",
        )
    if invoice.supplier_total != total:
        raise InvoicingError(
            f"La base sin IVA de la factura del proveedor ({_num(invoice.supplier_total)}) "
            f"no coincide con la suma de las líneas ({_num(total)}); diferencia: "
            f"{_num(invoice.supplier_total - total)}. Corrige las líneas o la base antes de "
            "registrar.",
            code="supplier_total_mismatch",
            field="supplier_total",
        )
    check_expense_accounts(
        [(line.account, f"Línea {line.line_no}: la cuenta") for line in lines],
        list(settings.extra_expense_prefixes),
        line_fields=True,
    )

    current = accounting.today()
    supplier_date = invoice.supplier_invoice_date
    if supplier_date > current:
        raise InvoicingError(
            f"La fecha de la factura del proveedor ({supplier_date.isoformat()}) no puede ser "
            f"posterior a hoy ({current.isoformat()}).",
            code="future_date",
            field="supplier_invoice_date",
        )
    # Estabilizar el estado de origen hasta confirmar. No se inventa un periodo
    # para facturas anteriores a la incorporación de la empresa al ERP.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT status FROM accounting_accountingperiod "
            "WHERE company_id = %s AND %s BETWEEN start_date AND end_date FOR SHARE",
            [invoice.company_id, supplier_date],
        )
        source = cursor.fetchone()
    late = bool(source and source[0] == PeriodStatus.CLOSED)
    if late and confirmed_posting_date is None:
        raise InvoicingError(
            "El periodo del proveedor está cerrado. Confirma el primer día abierto "
            "del mismo ejercicio o revisa los bloqueos y el cierre anual.",
            code="period_unavailable",
            field="registration_date",
        )
    if confirmed_posting_date is not None and (
        not late or not _is_plain_date(confirmed_posting_date)
    ):
        raise InvoicingError(
            "La fecha propuesta ya no es válida. Revisa la fecha de registro.",
            code="invalid_date",
            field="registration_date",
        )
    registration_date = confirmed_posting_date or invoice.registration_date or current
    if registration_date > current:
        raise InvoicingError(
            f"La fecha de registro ({registration_date.isoformat()}) no puede ser posterior "
            f"a hoy ({current.isoformat()}).",
            code="future_date",
            field="registration_date",
        )
    if registration_date < supplier_date:
        raise InvoicingError(
            f"La fecha de registro ({registration_date.isoformat()}) no puede ser anterior a "
            f"la de la factura del proveedor ({supplier_date.isoformat()}).",
            code="before_supplier_date",
            field="registration_date",
        )
    fiscal_year = FiscalYear.objects.filter(
        start_date__lte=registration_date, end_date__gte=registration_date
    ).first()
    if fiscal_year is None:
        raise InvoicingError(
            f"No se puede registrar con fecha {registration_date.isoformat()}: ningún "
            "ejercicio contable de la empresa cubre esa fecha. Un administrador debe crear "
            "el ejercicio antes.",
            code="missing_fiscal_year",
            field="registration_date",
        )
    try:
        target_year = accounting._lock_open_period(registration_date)
        if late:
            accounting._validate_late_operation(supplier_date, registration_date, target_year)
    except accounting.AccountingError as exc:
        raise InvoicingError(
            str(exc).replace("contabilizar", "registrar la factura de compra"),
            code="period_unavailable",
            field="registration_date",
        ) from exc

    due_date = invoice.due_date
    if due_date is None:
        term = supplier.supplier_payment_term_days or 0
        due_date = supplier_date + datetime.timedelta(days=term)
    if due_date < supplier_date:
        raise InvoicingError(
            f"El vencimiento ({due_date.isoformat()}) no puede ser anterior a la fecha de la "
            f"factura del proveedor ({supplier_date.isoformat()}).",
            code="before_supplier_date",
            field="due_date",
        )

    # Serie del ejercicio (bloqueo exclusivo hasta el final) y, bajo ese bloqueo, el
    # número del proveedor repetido (ya confirmado) y la última fecha registrada de la
    # serie. El número sigue el orden de registro, no el de las fechas (decisión del
    # usuario): una fecha anterior se admite con un aviso.
    sequence_number = _next_purchase_number(fiscal_year)
    duplicate = _registered_duplicate(invoice)
    if duplicate is not None:
        raise _duplicate_error(invoice, duplicate.number)
    number = format_purchase_number(purchase_series_year(fiscal_year.start_date), sequence_number)
    latest = (
        PurchaseInvoice.objects.filter(
            fiscal_year=fiscal_year,
            status=PurchaseInvoiceStatus.REGISTERED,
            registration_date__gt=registration_date,
        )
        .exclude(pk=invoice.pk)
        .order_by("-registration_date", "-sequence_number")
        .values("number", "registration_date")
        .first()
    )

    # Asiento: cargo por cuenta de gasto (por código) y abono al proveedor por el total.
    by_account: dict[int, Decimal] = defaultdict(lambda: ZERO)
    accounts: dict[int, Account] = {}
    for line in lines:
        by_account[line.account_id] += line.amount
        accounts[line.account_id] = line.account
    description = (
        f"Factura de compra {number} ({invoice.supplier_invoice_number}) - {supplier.name}"
    )[:255]
    entry_lines = [
        accounting.LineInput(account=accounts[pk], debit=amount, description=number)
        for pk, amount in sorted(by_account.items(), key=lambda item: accounts[item[0]].code)
        if amount > 0
    ]
    entry_lines.append(
        accounting.LineInput(
            account=settings.payable_account, credit=total, party=supplier, description=number
        )
    )
    entry = accounting.post_purchase_invoice_entry(
        journal=settings.purchase_journal,
        date=registration_date,
        description=description,
        document_reference=invoice.supplier_invoice_number,
        document_date=supplier_date,
        operation_date=supplier_date if late else None,
        lines=entry_lines,
        user=user,
    )

    invoice.status = PurchaseInvoiceStatus.REGISTERED
    invoice.registration_date = registration_date
    invoice.due_date = due_date
    invoice.fiscal_year = fiscal_year
    invoice.sequence_number = sequence_number
    invoice.number = number
    invoice.journal_entry = entry
    invoice.registered_by = user
    invoice.registered_at = Now()
    invoice.supplier_name = supplier.name
    invoice.supplier_tax_id = supplier.tax_id
    invoice.supplier_address = supplier.address
    invoice.supplier_city = supplier.city
    invoice.supplier_country = supplier.country
    invoice.supplier_kind = supplier.kind
    invoice.version += 1
    try:
        # Savepoint: si otro registro (de otro ejercicio) confirmó entretanto el mismo
        # número del proveedor, el índice único parcial falla aquí; se traduce en el
        # mismo error de negocio (y la transacción entera se deshace).
        with transaction.atomic():
            invoice.save(update_fields=REGISTER_UPDATE_FIELDS)
    except IntegrityError as exc:
        if accounting._constraint_name(exc) == SUPPLIER_NUMBER_CONSTRAINT:
            raise _duplicate_error(invoice, None) from exc
        raise
    with connection.cursor() as cursor:
        cursor.execute(f"SET CONSTRAINTS {REGISTER_DEFERRED_CHECKS} IMMEDIATE")
        cursor.execute(f"SET CONSTRAINTS {REGISTER_DEFERRED_CHECKS} DEFERRED")
    invoice.refresh_from_db()

    warnings = [PurchaseWarning("vat_not_registered", VAT_NOT_REGISTERED_WARNING)]
    if latest is not None:
        warnings.append(
            PurchaseWarning(
                "out_of_date_order",
                OUT_OF_DATE_ORDER_WARNING.format(
                    date=registration_date.isoformat(),
                    last_number=latest["number"],
                    last_date=latest["registration_date"].isoformat(),
                    number=number,
                ),
            )
        )
    if supplier.kind == PartyKind.COMPANY and not supplier.tax_id:
        warnings.append(
            PurchaseWarning(
                "missing_supplier_tax_id",
                MISSING_SUPPLIER_TAX_ID_WARNING.format(name=supplier.name),
            )
        )
    audit.record(
        action=AuditAction.REGISTER,
        obj=invoice,
        user=user,
        changes={
            "status": [PurchaseInvoiceStatus.DRAFT, PurchaseInvoiceStatus.REGISTERED],
            "number": number,
            "supplier_invoice_number": invoice.supplier_invoice_number,
            "supplier_invoice_date": supplier_date.isoformat(),
            "registration_date": registration_date.isoformat(),
            "due_date": due_date.isoformat(),
            "total": str(total),
            "supplier_total": _num(invoice.supplier_total),
            "journal_entry": entry.number,
            # Sin la dirección del proveedor (datos de contacto, D-064).
            "supplier": {"id": supplier.pk, "name": supplier.name, "tax_id": supplier.tax_id},
            "warnings": [item.message for item in warnings],
        },
    )
    return RegisterResult(invoice=invoice, notices=warnings)


# --------------------------------------------------------------- configuración

SETTINGS_FIELDS = (
    "purchase_journal",
    "payable_account",
    "default_expense_account",
    "extra_expense_prefixes",
)


def _clean_prefixes(value) -> list[str]:
    """Prefijos de gasto adicionales: lista de textos; se quitan espacios y repetidos y se
    ordenan. Cada uno de la clase 6, de 2 a 10 cifras, sin empezar por un prefijo
    excluido (``EXCLUDED_EXPENSE_PREFIXES`` y el patrón 60x9)."""
    if not isinstance(value, list | tuple):
        raise InvoicingError(
            "Los prefijos de gasto deben ser una lista de textos.",
            code="invalid",
            field="extra_expense_prefixes",
        )
    clean = set()
    for prefix in value:
        if not isinstance(prefix, str):
            raise InvoicingError(
                "Los prefijos de gasto deben ser una lista de textos.",
                code="invalid",
                field="extra_expense_prefixes",
            )
        prefix = prefix.strip()
        problem = expense_prefix_problem(prefix)
        if problem:
            raise InvoicingError(
                f"El prefijo «{prefix[:20]}» no es válido: {problem}.",
                code="invalid_prefix",
                field="extra_expense_prefixes",
            )
        clean.add(prefix)
    if len(clean) > MAX_EXTRA_EXPENSE_PREFIXES:
        raise InvoicingError(
            f"Se admiten como máximo {MAX_EXTRA_EXPENSE_PREFIXES} prefijos de gasto adicionales.",
            code="too_many_prefixes",
            field="extra_expense_prefixes",
        )
    return sorted(clean)


def _check_settings_value(name: str, value, extra_prefixes):
    if value is None:
        return None
    company_id = require_current_company_id()
    if name == "purchase_journal":
        if not isinstance(value, Journal) or value.company_id != company_id:
            raise InvoicingError(
                "El diario no existe en esta empresa.", code="not_found", field="purchase_journal"
            )
        value = Journal.objects.get(pk=value.pk)
        if not value.is_active:
            raise InvoicingError(
                f"El diario {value.code} está desactivado.",
                code="inactive_journal",
                field="purchase_journal",
            )
        return value
    if name == "default_expense_account":
        return check_expense_account(value, "La cuenta de gasto por defecto", extra_prefixes)
    # payable_account
    if not isinstance(value, Account) or value.company_id != company_id:
        raise InvoicingError(
            "La cuenta de proveedores no existe en esta empresa.",
            code="not_found",
            field="payable_account",
        )
    value = Account.objects.get(pk=value.pk)
    if not payable_account_allowed(value.code):
        raise InvoicingError(
            f"La cuenta de proveedores ({value.code}) debe empezar por {payable_rule_text()} "
            "(decisión del usuario; POR VERIFICAR con el plan SYSCOHADA).",
            code="invalid_payable",
            field="payable_account",
        )
    if not value.is_active:
        raise InvoicingError(
            f"La cuenta de proveedores {value.code} está desactivada.",
            code="inactive_account",
            field="payable_account",
        )
    if not value.allows_posting or Account.objects.filter(parent=value).exists():
        raise InvoicingError(
            f"La cuenta de proveedores {value.code} es de agrupación o tiene subcuentas: usa "
            "una subcuenta que admita movimientos.",
            code="not_postable",
            field="payable_account",
        )
    if not value.requires_party:
        raise InvoicingError(
            f"La cuenta de proveedores {value.code} debe exigir tercero (cuenta colectiva con "
            "el proveedor en cada línea); un administrador puede marcarla.",
            code="payable_requires_party",
            field="payable_account",
        )
    return value


def _audit_value(name: str, value):
    if name == "extra_expense_prefixes":
        return list(value or [])
    return None if value is None else value.code


def _same(name: str, old, new) -> bool:
    if name == "extra_expense_prefixes":
        return list(old or []) == list(new or [])
    return (old.pk if old else None) == (new.pk if new else None)


@transaction.atomic
def update_purchasing_settings(*, user: User, **changes) -> PurchasingSettings | None:
    """Cambia el diario de compras, la cuenta de proveedores, la cuenta de gasto por
    defecto o los prefijos de gasto adicionales (al menos uno; ``None`` quita una cuenta
    o el diario). Administrador y contador. Auditoría con los códigos (o prefijos)
    anterior y nuevo. Reglas en ``apps.invoicing.purchase_models`` (también en la base,
    ``invoicing_purchasing_settings_rules``)."""
    require_company_role(user, permissions.MANAGE_PURCHASING_SETTINGS_ROLES)
    if not changes:
        raise InvoicingError("Indica al menos un campo que cambiar.", code="no_changes")
    unknown = sorted(set(changes) - set(SETTINGS_FIELDS))
    if unknown:
        raise TypeError(f"Campos de configuración de compras no admitidos: {', '.join(unknown)}.")
    settings = PurchasingSettings.objects.select_for_update(no_key=True).first()
    clean = {}
    if "extra_expense_prefixes" in changes:
        clean["extra_expense_prefixes"] = _clean_prefixes(changes["extra_expense_prefixes"])
    prefixes = clean.get(
        "extra_expense_prefixes", list(settings.extra_expense_prefixes) if settings else []
    )
    for name in ("purchase_journal", "payable_account", "default_expense_account"):
        if name in changes:
            clean[name] = _check_settings_value(name, changes[name], prefixes)
    if (
        "extra_expense_prefixes" in clean
        and "default_expense_account" not in clean
        and settings is not None
        and settings.default_expense_account_id is not None
    ):
        check_expense_account(
            settings.default_expense_account,
            "La cuenta de gasto por defecto (cámbiala antes de quitar su prefijo)",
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
        settings = PurchasingSettings.objects.create(updated_by=user, **clean)
        action = AuditAction.CREATE
    else:
        for name, value in clean.items():
            setattr(settings, name, value)
        settings.updated_by = user
        settings.save(update_fields=[*clean, "updated_by", "updated_at"])
        action = AuditAction.UPDATE
    audit.record(action=action, obj=settings, user=user, changes=diff)
    return settings
