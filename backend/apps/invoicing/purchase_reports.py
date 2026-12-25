"""Libro registro de facturas recibidas (función 6b): INFORME INTERNO de control.

No es (todavía) el libro registro oficial: formato y columnas POR VERIFICAR (FA16: el
régimen derogado exigía un libro de facturas recibidas; no sabemos qué exige la Ley
1/2024). Hoy, por factura registrada del periodo (por fecha de registro): número de
registro interno, número del proveedor, fecha de la factura del proveedor, fecha de
registro, vencimiento, proveedor y NIF (de la copia fija), base, total, base sin IVA de
la factura del proveedor (``supplier_total``, igual al total en toda factura registrada) y
asiento. Base = total mientras no haya IVA (función 7, que añadirá base y cuota por tipo).

Facturas fuera del orden de fechas (decisión del usuario; POR VERIFICAR con un contador
local, FA10/FA16): se puede registrar con una fecha anterior a la de otra factura ya
registrada de la serie, así que el número FC puede no seguir el orden de fechas. Cada
fila lo indica (``out_of_date_order``: alguna factura de la misma serie con un número
MENOR tiene una fecha de registro POSTERIOR, en la foto fija) y el libro da el recuento
del periodo y un aviso (``OUT_OF_DATE_ORDER_NOTICE``).

Control de cuadre (análogo al de facturas emitidas, D-091/D-094):
1. Libro frente a contabilidad: total del libro frente al HABER de las cuentas de
   proveedores (prefijo 40) en los asientos de las facturas del libro, identificados por
   la clave ``PurchaseInvoice.journal_entry``. Debe cuadrar siempre (la base exige que
   cada asiento abone su total a la cuenta de proveedores).
2. Movimientos manuales a revisar: todos los movimientos (Debe y Haber) a cuentas 40 en
   el diario de compras (configurado hoy + diarios de los asientos de las facturas del
   periodo), del periodo y de la foto fija, cuyo asiento no es el de ninguna factura de
   compra. Mismo límite que en ventas: lo contabilizado en otros diarios no sale aquí
   (para eso está el mayor de la 40).

LÍMITES CONOCIDOS (revisión contable; solo nota, sin cambio de lógica):
- El control NO ve los pagos ni otros movimientos manuales a cuentas 40 contabilizados en
  diarios que no son el de compras (p. ej. un pago a un proveedor en el diario de banco o
  de caja): no son errores, pero tampoco salen aquí. La conciliación completa de la
  cuenta de proveedores se hace con el mayor de la 40 (o el auxiliar por tercero).
- Facturas no recibidas al cierre (cuenta 408): la 6b no las gestiona. El procedimiento
  habitual (POR VERIFICAR con un contador local, SYSCOHADA) es un asiento manual al cierre
  (cargo al gasto, abono a la 408) que se revierte al abrir el ejercicio siguiente, y la
  factura se registra después con normalidad contra la cuenta de proveedores. Ese asiento
  manual no sale en el libro; si se hace en el diario de compras, aparece como
  "movimiento manual a revisar" (la 408 empieza por 40). La 408 no se puede configurar
  como cuenta de proveedores (decisión del usuario).

Mismas reglas que los informes contables: solo lectura, filtro explícito por empresa,
periodo por defecto, foto fija por número de registro de asientos.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Count, Exists, OuterRef, Q, Sum

from apps.accounting import reports
from apps.accounting.models import ZERO, JournalEntryLine
from apps.core.models import User

from . import permissions
from .purchase_models import (
    PAYABLE_ACCOUNT_PREFIX,
    PurchaseInvoice,
    PurchaseInvoiceStatus,
    PurchasingSettings,
)
from .reports import ManualMovement, manual_movements

BOOK_NOTICE = (
    "Informe interno de control de las facturas recibidas. No sustituye al libro registro "
    "oficial, cuyo formato y columnas están POR VERIFICAR (FA16). Sin IVA soportado hasta "
    "la función 7: la base es igual al total."
)

OUT_OF_DATE_ORDER_NOTICE = (
    "Hay facturas de compra de este periodo registradas con una fecha anterior a la de otra "
    "con un número menor: el número FC no sigue el orden de fechas y el libro de los "
    "periodos afectados cambió después de registrarlas. Revísalas y cierra los periodos en "
    "cuanto estén revisados (POR VERIFICAR con un contador local, FA10/FA16)."
)


@dataclass(frozen=True)
class ReceivedBookRow:
    id: int
    number: str
    supplier_invoice_number: str
    supplier_invoice_date: datetime.date
    registration_date: datetime.date
    due_date: datetime.date
    supplier_id: int
    supplier_name: str
    supplier_tax_id: str
    base: Decimal
    total: Decimal
    supplier_total: Decimal
    journal_entry_id: int
    journal_entry_number: str
    out_of_date_order: bool


@dataclass(frozen=True)
class ReceivedLedgerCheck:
    book_total: Decimal
    invoice_entries_credit: Decimal  # Haber de cuentas 40 en los asientos de las facturas
    difference: Decimal  # book_total − invoice_entries_credit (debe ser 0)
    journal_code: str | None  # diario de compras configurado hoy
    manual_journal_codes: list[str]
    manual_movements_count: int
    manual_debit_total: Decimal
    manual_credit_total: Decimal
    manual_net: Decimal  # Debe − Haber
    manual_movements: list[ManualMovement]


@dataclass(frozen=True)
class ReceivedInvoicesBook:
    period: reports.Period
    currency: str
    snapshot: reports.Snapshot
    page: reports.PageInfo
    count: int
    base: Decimal
    total: Decimal
    out_of_date_order_count: int
    ledger_check: ReceivedLedgerCheck
    results: list[ReceivedBookRow]


def received_invoices(ctx, period: reports.Period):
    qs = PurchaseInvoice.objects.filter(
        company_id=ctx.company_id,
        status=PurchaseInvoiceStatus.REGISTERED,
        registration_date__gte=period.date_from,
        registration_date__lte=period.date_to,
        journal_entry__company_id=ctx.company_id,
        journal_entry__posting_number__lte=ctx.snapshot.last_posting_number,
    )
    earlier_number_later_date = PurchaseInvoice.objects.filter(
        company_id=ctx.company_id,
        status=PurchaseInvoiceStatus.REGISTERED,
        fiscal_year_id=OuterRef("fiscal_year_id"),
        sequence_number__lt=OuterRef("sequence_number"),
        registration_date__gt=OuterRef("registration_date"),
        journal_entry__posting_number__lte=ctx.snapshot.last_posting_number,
    )
    qs = qs.annotate(out_of_date_order=Exists(earlier_number_later_date))
    return qs


def received_entries_total(ctx, invoices) -> Decimal:
    credit = JournalEntryLine.objects.filter(
        company_id=ctx.company_id,
        entry_id__in=invoices.values("journal_entry_id"),
        credit__gt=0,
        account__code__startswith=PAYABLE_ACCOUNT_PREFIX,
    ).aggregate(total=Sum("credit"))["total"]
    credit = reports._amount(credit)
    return credit


def _ledger_check(ctx, period, invoices, book_total: Decimal) -> ReceivedLedgerCheck:
    credit = received_entries_total(ctx, invoices)
    settings = (
        PurchasingSettings.objects.filter(company_id=ctx.company_id)
        .select_related("purchase_journal")
        .first()
    )
    journal = settings.purchase_journal if settings else None
    journal_ids = set(invoices.values_list("journal_entry__journal_id", flat=True).distinct())
    if journal is not None:
        journal_ids.add(journal.pk)
    manual = manual_movements(ctx, period, journal_ids, PAYABLE_ACCOUNT_PREFIX, PurchaseInvoice)
    return ReceivedLedgerCheck(
        book_total=book_total,
        invoice_entries_credit=credit,
        difference=book_total - credit,
        journal_code=journal.code if journal else None,
        manual_journal_codes=manual.journal_codes,
        manual_movements_count=manual.count,
        manual_debit_total=manual.debit_total,
        manual_credit_total=manual.credit_total,
        manual_net=manual.debit_total - manual.credit_total,
        manual_movements=manual.rows,
    )


def received_invoices_book(
    *,
    user: User,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    page: int = 1,
    page_size: int = 100,
    max_page_size: int = 500,
    search: str | None = None,
) -> ReceivedInvoicesBook:
    ctx = reports._start(user, permissions.PURCHASE_REPORT_ROLES)
    period = reports.resolve_period(date_from, date_to, ctx.today)
    qs = received_invoices(ctx, period)
    totals = qs.aggregate(count=Count("id"), total=Sum("total"))
    out_of_order = qs.filter(out_of_date_order=True).count()
    # La búsqueda solo elige qué filas se enseñan: totales y cuadre son los del libro.
    shown = qs
    if search:
        shown = qs.filter(
            Q(number__icontains=search)
            | Q(supplier_invoice_number__icontains=search)
            | Q(supplier_name__icontains=search)
        )
    count = shown.count() if search else totals["count"]
    info = reports._paginate(count, page, page_size, max_page_size)
    book_total = reports._amount(totals["total"] or ZERO)
    rows = (
        shown.select_related("journal_entry__journal")
        .order_by("registration_date", "fiscal_year__start_date", "sequence_number")
        .only(
            "id",
            "number",
            "supplier_invoice_number",
            "supplier_invoice_date",
            "registration_date",
            "due_date",
            "supplier_id",
            "supplier_name",
            "supplier_tax_id",
            "total",
            "supplier_total",
            "journal_entry__id",
            "journal_entry__year",
            "journal_entry__sequence_number",
            "journal_entry__journal__code",
        )[info.offset : info.offset + info.page_size]
    )
    return ReceivedInvoicesBook(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        page=info,
        count=totals["count"],
        base=book_total,
        total=book_total,
        out_of_date_order_count=out_of_order,
        ledger_check=_ledger_check(ctx, period, qs, book_total),
        results=[
            ReceivedBookRow(
                id=inv.id,
                number=inv.number,
                supplier_invoice_number=inv.supplier_invoice_number,
                supplier_invoice_date=inv.supplier_invoice_date,
                registration_date=inv.registration_date,
                due_date=inv.due_date,
                supplier_id=inv.supplier_id,
                supplier_name=inv.supplier_name,
                supplier_tax_id=inv.supplier_tax_id,
                base=inv.total,
                total=inv.total,
                supplier_total=inv.supplier_total,
                journal_entry_id=inv.journal_entry_id,
                journal_entry_number=inv.journal_entry.number,
                out_of_date_order=inv.out_of_date_order,
            )
            for inv in rows
        ],
    )
