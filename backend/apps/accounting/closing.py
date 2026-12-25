"""Comprobaciones de cierre (D-156). Solo lectura, sin ejecutar ni certificar el cierre."""

from django.db.models import Count, F, Q, Sum
from rest_framework import serializers
from rest_framework.exceptions import NotFound

from apps.core.fields import MAX_ID, PAGE_ERRORS, StrictIntegerField, StrictQueryParamsMixin
from apps.invoicing.models import Invoice, InvoiceStatus
from apps.invoicing.purchase_models import PurchaseInvoice, PurchaseInvoiceStatus
from apps.invoicing.purchase_reports import received_entries_total, received_invoices
from apps.invoicing.reports import issued_entries_total, issued_invoices

from . import reports
from .models import FiscalYear, PeriodStatus
from .report_views import ReportView
from .serializers import MAX_PAGE

PAGE_SIZE = 12
LINKED_TASKS = ("sales", "purchases", "parties", "chronology")
MANUAL_TASKS = ("depreciation", "accruals", "closingEntries", "statements")


class CloseParams(StrictQueryParamsMixin, serializers.Serializer):
    task = serializers.ChoiceField(choices=LINKED_TASKS, required=False)
    page = StrictIntegerField(
        min_value=1, max_value=MAX_PAGE, required=False, default=1, error_messages=PAGE_ERRORS
    )

    def validate(self, attrs):
        if attrs["page"] > 1 and "task" not in attrs:
            raise serializers.ValidationError({"task": "Indica la tarea que quieres paginar."})
        return attrs


def _without_party(ctx, period):
    # Por cuenta, sin compensar dos cuentas entre sí ni ocultar movimientos de saldo cero.
    before = Q(entry__date__lt=period.date_from)
    during = Q(entry__date__gte=period.date_from)
    return (
        reports._lines(ctx)
        .filter(
            Q(account__code__startswith="40") | Q(account__code__startswith="41"),
            party__isnull=True,
            entry__date__lte=period.date_to,
        )
        .values("account_id", "account__code")
        .annotate(
            opening=Sum(F("debit") - F("credit"), filter=before, default=0),
            debit_total=Sum("debit", filter=during, default=0),
            credit_total=Sum("credit", filter=during, default=0),
            # Con storno, movimientos que se anulan suman 0 y siguen siendo movimientos.
            moves=Count("id", filter=during),
        )
        .exclude(opening=0, moves=0)
        .order_by("account__code")
    )


def close_status(ctx, year: FiscalYear, *, page: int = 1, task: str | None = None) -> dict:
    """Comprobaciones de cierre de ``year`` con el contexto ``ctx`` de un informe (foto
    fija y hoy). La usan ``CloseStatusView`` y el dashboard de Inicio (docs/dashboard.md
    §4.11: «close-status tal cual», para que ambas pantallas coincidan)."""
    period = reports.Period(year.start_date, year.end_date)
    dates = (year.start_date, year.end_date)
    # Al emitir o registrar sin fecha explícita los servicios usan hoy (Malabo).
    current = year.start_date <= ctx.today <= year.end_date
    sales_dates = Q(issue_date__range=dates)
    purchase_dates = Q(registration_date__range=dates)
    if current:
        sales_dates |= Q(issue_date__isnull=True)
        purchase_dates |= Q(registration_date__isnull=True)
    sales = (
        Invoice.objects.filter(sales_dates, company_id=ctx.company_id, status=InvoiceStatus.DRAFT)
        .order_by("pk")
        .values_list("pk", "customer__name")
    )
    purchases = (
        PurchaseInvoice.objects.filter(
            purchase_dates, company_id=ctx.company_id, status=PurchaseInvoiceStatus.DRAFT
        )
        .order_by("pk")
        .values_list("pk", "supplier_invoice_number")
    )
    issued = issued_invoices(ctx, period)
    received = received_invoices(ctx, period)
    unordered = received.filter(out_of_date_order=True).order_by("sequence_number")
    periods = year.periods.exclude(status=PeriodStatus.CLOSED)
    tasks = []

    def check(key, count, **details):
        tasks.append(dict(key=key, status="pending" if count else "done", count=count, **details))

    def linked(key, rows):
        number = page if key == task else 1
        info = reports._paginate(rows.count(), number, PAGE_SIZE, PAGE_SIZE)
        items = [
            {"id": row_id, "label": label}
            for row_id, label in rows[info.offset : info.offset + PAGE_SIZE]
        ]
        check(key, info.count, items=items, page=number, pages=info.num_pages)

    def book(key, invoices, entries_total):
        total = invoices.aggregate(total=Sum("total", default=0))["total"]
        check(
            key,
            int(total != entries_total),
            difference=reports.format_amount(total - entries_total, ctx.currency),
        )

    linked("sales", sales)
    linked("purchases", purchases)
    check("periods", periods.count(), available=periods.filter(end_date__lt=ctx.today).count())
    book("issued", issued, issued_entries_total(ctx, issued))
    book("received", received, received_entries_total(ctx, received))
    linked("parties", _without_party(ctx, period).values_list("account_id", "account__code"))
    linked("chronology", unordered.values_list("pk", "number"))
    tasks.extend({"key": key, "status": "manual"} for key in MANUAL_TASKS)
    return {"fiscal_year": year.pk, "tasks": tasks}


class CloseStatusView(ReportView):
    params_serializer = CloseParams

    def build(self, request, pk, page, task=None):
        ctx = reports._start(request.user)
        if pk > MAX_ID:
            raise NotFound()
        try:
            year = FiscalYear.objects.get(company_id=ctx.company_id, pk=pk)
        except FiscalYear.DoesNotExist as exc:
            raise NotFound() from exc
        return close_status(ctx, year, page=page, task=task)
