"""Libro registro de facturas emitidas (función 6a): INFORME INTERNO de control.

No es (todavía) el libro registro oficial: su formato es POR VERIFICAR (FA16: el régimen
derogado exigía un libro de facturas emitidas separando operaciones sujetas, exentas y
no sujetas; no sabemos qué exige la Ley 1/2024). Hoy: número, fecha, vencimiento, cliente
y NIF (de la copia fija de la factura), importe y asiento, con el recuento y el total del
periodo. La función 7 añadirá base y cuota por tipo de IVA.

Control de cuadre (decisiones del usuario):
1. Libro frente a contabilidad: el total del libro frente al Debe de las cuentas de
   clientes (prefijo 41) en los ASIENTOS DE LAS FACTURAS del libro, identificados por la
   clave ``Invoice.journal_entry`` (no por el patrón del justificante). Debe cuadrar
   siempre: la base exige que cada asiento de factura cargue su total a la cuenta de
   clientes. Una diferencia indicaría un fallo grave.
   El cuadre solo suma cargos (``debit > 0``) de esos asientos.
2. Movimientos manuales a revisar (filtro distinto del cuadre): aparte, TODOS los
   movimientos (Debe y Haber) a cuentas 41 en el diario de ventas, del periodo y de la
   foto fija, cuyo asiento NO es el de ninguna factura (asientos manuales, que se
   permiten; su justificante no puede parecerse a un número de factura, reservado).
   Columnas Debe y Haber; totales Debe, Haber y neto (Debe − Haber). Se listan como
   mucho ``MANUAL_MOVEMENTS_LIMIT`` filas; recuento y totales son de todos. No son una
   diferencia del cuadre, sino movimientos para revisar.
   - Reversiones: se muestran, no se ocultan ni se compensan. La fila de una reversión
     lleva el número del asiento que revierte (``reversal_of_number``); la del original,
     el de su reversión (``reversed_by_number``) si esta está en la foto fija. Cada una
     aparece en el periodo de su fecha: no se compensan entre periodos.
   - "Diario de ventas" = el configurado HOY más los diarios en que están los asientos
     de las facturas del periodo. Así, si la configuración cambió dentro del periodo, el
     cuadre 1 sigue sin diferencias (se apoya en la clave de cada factura) y los
     movimientos manuales del diario anterior también se listan.
   - LÍMITE (revisión de seguridad, BAJA 2): las ventas manuales contabilizadas en
     OTROS diarios (ni el configurado hoy ni uno con asientos de factura del periodo)
     no salen en esta lista. El informe no puede saber qué otros diarios se usan para
     ventas; para eso está el mayor de la cuenta 41.

Mismas reglas que los informes contables (``apps.accounting.reports``): solo lectura,
filtro explícito por empresa además de la RLS, periodo por defecto (hoy en Africa/Malabo
y 1 de enero de ese año) y foto fija: solo las facturas y asientos con número de
registro <= el último al empezar el informe, así recuento, total, cuadre y página son
coherentes aunque se emita mientras tanto. El rol se comprueba con la tabla de la
facturación (``apps.invoicing.permissions.REPORT_ROLES``).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Count, Exists, OuterRef, Subquery, Sum

from apps.accounting import reports
from apps.accounting.models import (
    ZERO,
    Journal,
    JournalEntry,
    JournalEntryLine,
    format_entry_number,
)
from apps.core.models import User

from . import permissions
from .models import RECEIVABLE_ACCOUNT_PREFIX, Invoice, InvoiceStatus, InvoicingSettings

# Filas de movimientos manuales que se devuelven (recuento y totales son de todos).
MANUAL_MOVEMENTS_LIMIT = 100

# Aviso que acompaña al libro (decisión del usuario: se presenta como informe interno).
BOOK_NOTICE = (
    "Informe interno de control de las facturas emitidas. No sustituye al libro registro "
    "oficial, cuyo formato está POR VERIFICAR (FA16)."
)


@dataclass(frozen=True)
class BookRow:
    id: int
    number: str
    issue_date: datetime.date
    due_date: datetime.date
    customer_id: int
    customer_name: str
    customer_tax_id: str
    total: Decimal
    journal_entry_id: int
    journal_entry_number: str


@dataclass(frozen=True)
class ManualMovement:
    entry_id: int
    entry_number: str
    date: datetime.date
    document_reference: str
    account_code: str
    party_name: str | None
    debit: Decimal
    credit: Decimal
    reversal_of_number: str | None  # esta fila es de una reversión de ese asiento
    reversed_by_number: str | None  # el asiento de esta fila lo revierte ese (foto fija)


@dataclass(frozen=True)
class LedgerCheck:
    """Cuadre del libro con la contabilidad (ver la cabecera del módulo)."""

    book_total: Decimal
    invoice_entries_debit: Decimal  # Debe de cuentas 41 en los asientos de las facturas
    difference: Decimal  # book_total − invoice_entries_debit (debe ser 0)
    journal_code: str | None  # diario de ventas configurado hoy
    manual_journal_codes: list[str]  # diarios donde se buscan movimientos manuales
    manual_movements_count: int
    manual_debit_total: Decimal
    manual_credit_total: Decimal
    manual_net: Decimal  # Debe − Haber
    manual_movements: list[ManualMovement]  # como mucho MANUAL_MOVEMENTS_LIMIT


@dataclass(frozen=True)
class IssuedInvoicesBook:
    period: reports.Period
    currency: str
    snapshot: reports.Snapshot
    page: reports.PageInfo
    count: int
    total: Decimal
    ledger_check: LedgerCheck
    results: list[BookRow]


def issued_invoices(ctx, period: reports.Period):
    qs = Invoice.objects.filter(
        company_id=ctx.company_id,
        status=InvoiceStatus.ISSUED,
        issue_date__gte=period.date_from,
        issue_date__lte=period.date_to,
        journal_entry__company_id=ctx.company_id,
        journal_entry__posting_number__lte=ctx.snapshot.last_posting_number,
    )
    return qs


def issued_entries_total(ctx, invoices) -> Decimal:
    receivable = {"account__code__startswith": RECEIVABLE_ACCOUNT_PREFIX}
    # 1. Cuadre: cargos a la 41 en los asientos de las facturas del libro (por la FK).
    invoice_debit = JournalEntryLine.objects.filter(
        company_id=ctx.company_id,
        entry_id__in=invoices.values("journal_entry_id"),
        debit__gt=0,
        **receivable,
    ).aggregate(total=Sum("debit"))["total"]
    invoice_debit = reports._amount(invoice_debit)
    return invoice_debit


def _ledger_check(ctx, period: reports.Period, invoices, book_total: Decimal) -> LedgerCheck:
    """``invoices``: las facturas del libro (emitidas, del periodo y de la foto fija)."""
    invoice_debit = issued_entries_total(ctx, invoices)

    # 2. Movimientos manuales (Debe y Haber) a la 41 en los diarios de ventas.
    settings = (
        InvoicingSettings.objects.filter(company_id=ctx.company_id)
        .select_related("sales_journal")
        .first()
    )
    journal = settings.sales_journal if settings else None
    journal_ids = set(invoices.values_list("journal_entry__journal_id", flat=True).distinct())
    if journal is not None:
        journal_ids.add(journal.pk)
    manual = manual_movements(ctx, period, journal_ids, RECEIVABLE_ACCOUNT_PREFIX, Invoice)
    return LedgerCheck(
        book_total=book_total,
        invoice_entries_debit=invoice_debit,
        difference=book_total - invoice_debit,
        journal_code=journal.code if journal else None,
        manual_journal_codes=manual.journal_codes,
        manual_movements_count=manual.count,
        manual_debit_total=manual.debit_total,
        manual_credit_total=manual.credit_total,
        manual_net=manual.debit_total - manual.credit_total,
        manual_movements=manual.rows,
    )


@dataclass(frozen=True)
class ManualMovements:
    journal_codes: list[str]
    count: int
    debit_total: Decimal
    credit_total: Decimal
    rows: list[ManualMovement]  # como mucho MANUAL_MOVEMENTS_LIMIT


def manual_movements(
    ctx, period: reports.Period, journal_ids: set[int], account_prefix: str, document_model
) -> ManualMovements:
    """Movimientos (Debe y Haber) a las cuentas que empiezan por ``account_prefix`` en los
    diarios ``journal_ids``, del periodo y de la foto fija, cuyo asiento NO es el de
    ningún documento de ``document_model`` (que tiene ``journal_entry``). Común a los
    libros de facturas emitidas (41, ``Invoice``) y recibidas (40, ``PurchaseInvoice``)."""
    is_document_entry = document_model.objects.filter(
        company_id=ctx.company_id, journal_entry_id=OuterRef("entry_id")
    )
    reversal = JournalEntry.objects.filter(
        company_id=ctx.company_id,
        reversal_of_id=OuterRef("entry_id"),
        posting_number__lte=ctx.snapshot.last_posting_number,
    )
    manual = (
        JournalEntryLine.objects.filter(
            company_id=ctx.company_id,
            entry__company_id=ctx.company_id,
            entry__journal_id__in=journal_ids,
            entry__date__gte=period.date_from,
            entry__date__lte=period.date_to,
            entry__posting_number__lte=ctx.snapshot.last_posting_number,
            account__code__startswith=account_prefix,
        )
        # Que no sea el asiento de NINGÚN documento (de cualquier fecha).
        .filter(~Exists(is_document_entry))
    )
    totals = manual.aggregate(count=Count("id"), debit=Sum("debit"), credit=Sum("credit"))
    rows = (
        manual.select_related("entry__journal", "entry__reversal_of__journal", "account", "party")
        .annotate(
            reversed_by_year=Subquery(reversal.values("year")[:1]),
            reversed_by_sequence=Subquery(reversal.values("sequence_number")[:1]),
        )
        .order_by("entry__date", "entry__registration_number", "line_no")[:MANUAL_MOVEMENTS_LIMIT]
    )
    codes = sorted(
        Journal.objects.filter(company_id=ctx.company_id, pk__in=journal_ids).values_list(
            "code", flat=True
        )
    )
    return ManualMovements(
        journal_codes=codes,
        count=totals["count"],
        debit_total=reports._amount(totals["debit"]),
        credit_total=reports._amount(totals["credit"]),
        rows=[
            ManualMovement(
                entry_id=line.entry_id,
                entry_number=line.entry.number,
                date=line.entry.date,
                document_reference=line.entry.document_reference,
                account_code=line.account.code,
                party_name=line.party.name if line.party_id else None,
                debit=line.debit,
                credit=line.credit,
                reversal_of_number=line.entry.reversal_of.number
                if line.entry.reversal_of_id
                else None,
                # La reversión va siempre al diario del original (lo exige la base).
                reversed_by_number=format_entry_number(
                    line.entry.journal.code, line.reversed_by_year, line.reversed_by_sequence
                )
                if line.reversed_by_year is not None
                else None,
            )
            for line in rows
        ],
    )


def issued_invoices_book(
    *,
    user: User,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    page: int = 1,
    page_size: int = 100,
    max_page_size: int = 500,
) -> IssuedInvoicesBook:
    # Rol (tabla de la facturación), moneda, foto fija y hoy, en una consulta.
    ctx = reports._start(user, permissions.REPORT_ROLES)
    period = reports.resolve_period(date_from, date_to, ctx.today)
    qs = issued_invoices(ctx, period)
    totals = qs.aggregate(count=Count("id"), total=Sum("total"))
    info = reports._paginate(totals["count"], page, page_size, max_page_size)
    book_total = reports._amount(totals["total"] or ZERO)
    rows = (
        qs.select_related("journal_entry__journal")
        .order_by("issue_date", "fiscal_year__start_date", "sequence_number")
        .only(
            "id",
            "number",
            "issue_date",
            "due_date",
            "customer_id",
            "customer_name",
            "customer_tax_id",
            "total",
            "journal_entry__id",
            "journal_entry__year",
            "journal_entry__sequence_number",
            "journal_entry__journal__code",
        )[info.offset : info.offset + info.page_size]
    )
    return IssuedInvoicesBook(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        page=info,
        count=totals["count"],
        total=book_total,
        ledger_check=_ledger_check(ctx, period, qs, book_total),
        results=[
            BookRow(
                id=inv.id,
                number=inv.number,
                issue_date=inv.issue_date,
                due_date=inv.due_date,
                customer_id=inv.customer_id,
                customer_name=inv.customer_name,
                customer_tax_id=inv.customer_tax_id,
                total=inv.total,
                journal_entry_id=inv.journal_entry_id,
                journal_entry_number=inv.journal_entry.number,
            )
            for inv in rows
        ],
    )
