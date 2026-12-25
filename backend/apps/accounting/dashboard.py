"""Dashboard de Inicio (función C). Especificación y fórmulas: docs/dashboard.md §4
(revisadas por ``contador-revisor`` en la sesión C1). Solo lectura, sin auditoría.

Reglas (docs/dashboard.md §4, «Reglas comunes»):
- Empresa activa (filtro explícito por ``company_id`` + ``TenantManager`` + RLS).
- Ejercicio EN CURSO: el que contiene hoy (Africa/Malabo). Sin él, ninguna cifra.
- Todos los asientos cuentan (no hay borradores ni asientos de apertura o cierre); los
  stornos restan en su propia columna, así que basta con sumar.
- ``S(p)`` = Σ(Debe − Haber) de las líneas de las cuentas cuyo código EMPIEZA por ``p``
  (subárbol por prefijo, nunca la cuenta exacta: la plantilla solo trae agrupaciones).
- Cifras de RESULTADO (KPI 1-3, gráficos 1 y 2): del inicio de la ventana
  elegida a hoy. Cifras de SALDO (KPI 4-6):
  desde el origen hasta hoy, como el saldo final del balance de comprobación.
- Foto fija por ``posting_number`` (``reports._start``), como los informes.
- Todo en ``Decimal`` con aritmética exacta (``reports._exact``); la API lo envía como
  texto con los decimales de la moneda base.

Consultas: número constante (contexto, permiso, ejercicio, una agregación por cuenta, una
por mes y clase, plan de cuentas, periodos, últimos asientos y las de ``close_status``),
sin N+1; el tamaño de las agregaciones está acotado por el plan de cuentas y los meses.

AVISO FUTURO (revisión C1): cuando exista el cierre del ejercicio, sus asientos dejarían
los KPI 1-3 a cero; habrá que marcarlos y excluirlos de estas cifras.
"""

from __future__ import annotations

import calendar
import datetime
import hashlib
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Count, F, Max, Q, Sum
from django.db.models.functions import Substr, TruncMonth

from apps.core.dashboard_access import require_dashboard_access
from apps.core.models import User
from apps.invoicing.models import Invoice
from apps.invoicing.purchase_models import PurchaseInvoice

from . import reports
from .closing import close_status
from .models import (
    ZERO,
    Account,
    AccountingPeriod,
    FiscalYear,
    JournalEntry,
    PeriodStatusChange,
)

# Gráfico 2 (P-C5): 6 grupos de 2 dígitos con mayor importe, más «Resto».
EXPENSE_GROUPS_SHOWN = 6
EXPENSE_GROUP_DIGITS = 2
LATEST_ENTRIES = 5

# Prefijos de cada cifra (docs/dashboard.md §4.1-4.6), según la tabla de cuentas del
# SYSCOHADA (p. 1049 y 1050; ``statement_layout``). La tesorería neta es la del balance:
# total tesorería de activo (BT) − total tesorería de pasivo (DT). Las 585 y 588 son
# cuentas de paso, sin línea en el balance.
REVENUE = "7"
EXPENSES = "6"
HAO = "8"
RECEIVABLES = "41"
CUSTOMER_ADVANCES = "419"
PAYABLES = "40"
SUPPLIER_ADVANCES = "409"
TREASURY = ("50", "51", "52", "53", "54", "55", "57", "581", "582")
TREASURY += ("590", "591", "592", "593", "594")  # sus deterioros, que restan
TREASURY_CREDITS = "56"


@dataclass(frozen=True)
class MonthAmounts:
    month: datetime.date  # primer día del mes
    revenue: Decimal
    expenses: Decimal
    future: bool  # mes posterior al de hoy: a cero y atenuado


@dataclass(frozen=True)
class ExpenseGroup:
    code: str
    name: str
    amount: Decimal


@dataclass(frozen=True)
class PeriodItem:
    id: int
    label: str
    start_date: datetime.date
    end_date: datetime.date
    status: str
    close_deadline: datetime.date
    close_overdue: bool


@dataclass(frozen=True)
class LatestEntry:
    id: int
    number: str
    registration_number: int
    fiscal_year_id: int
    fiscal_year_start: datetime.date
    fiscal_year_end: datetime.date
    date: datetime.date
    description: str
    reversal_of_id: int | None
    reversal_of_number: str | None


@dataclass(frozen=True)
class Kpis:
    result: Decimal
    # Neto de la clase 8 = −S(8) (+ = beneficio HAO neto): KPI 1 = KPI 2 − KPI 3 + este.
    class_8_net: Decimal
    revenue: Decimal
    expenses: Decimal
    receivables: Decimal
    customer_advances: Decimal
    payables: Decimal
    supplier_advances: Decimal
    treasury: Decimal
    treasury_credits: Decimal
    net_treasury: Decimal


@dataclass(frozen=True)
class Dashboard:
    currency: str
    snapshot: reports.Snapshot
    today: datetime.date
    fiscal_year: FiscalYear | None
    kpis: Kpis | None = None
    start_date: datetime.date | None = None
    previous: tuple[datetime.date, datetime.date, Kpis] | None = None
    monthly: list[MonthAmounts] = field(default_factory=list)
    expense_groups: list[ExpenseGroup] = field(default_factory=list)
    # «Resto»: grupos a partir del 7.º y cuentas de la clase 6 sin grupo de 2 dígitos;
    # None si no hay ninguno.
    expense_others: Decimal | None = None
    expense_others_count: int = 0
    periods: list[PeriodItem] = field(default_factory=list)
    latest_entries: list[LatestEntry] = field(default_factory=list)
    tasks: dict | None = None


def current_fiscal_year(company_id: int, today: datetime.date) -> FiscalYear | None:
    return FiscalYear.objects.filter(
        company_id=company_id, start_date__lte=today, end_date__gte=today
    ).first()


def _months(start: datetime.date, end: datetime.date) -> list[datetime.date]:
    """Primer día de cada mes de ``start`` a ``end`` (hasta 18 en un primer ejercicio)."""
    months = []
    current = start.replace(day=1)
    while current <= end:
        months.append(current)
        current = (current.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return months


def _prefix_sum(nets: dict[str, Decimal], *prefixes: str) -> Decimal:
    """``S(p1) + S(p2) + ...`` sobre los netos por código de cuenta."""
    return sum(
        (net for code, net in nets.items() if code.startswith(prefixes)),
        ZERO,
    )


def start(user: User) -> reports._Context:
    """Contexto (empresa, moneda, hoy y foto fija) tras exigir el acceso al dashboard.

    Permisos: membresía activa en la empresa activa y acceso al dashboard (administrador
    o ``can_view_dashboard``); si no, ``NotAuthorizedError`` (403) sin ninguna cifra."""
    ctx = reports._start(user)
    require_dashboard_access(user)
    return ctx


# Caché de la respuesta (revisión de seguridad, M1). Versión en la clave: cambiarla si
# cambia la forma de la respuesta, para no servir cuerpos antiguos tras un despliegue.
CACHE_KEY_VERSION = 2


def cache_key(ctx: reports._Context) -> str:
    """Clave de la caché de la respuesta del dashboard de ``ctx``.

    La respuesta es la misma para todos los usuarios con acceso de una empresa (no
    depende del rol ni del idioma), así que la clave lleva la empresa y TODO lo que puede
    cambiarla:
    - ``company_id`` (en claro: nunca se comparte entre empresas) y la moneda base.
    - Hoy (Malabo): ejercicio en curso, meses futuros, plazos de cierre vencidos.
    - ``last_posting_number``: asientos y sus líneas son inmutables y la numeración es
      serial (``_next_number`` bloquea hasta el commit), así que un asiento nuevo
      (también una reversión, una emisión o un registro de factura) cambia la clave.
    - Huella de lo que no va por asientos (``close_status`` y periodos): ejercicios
      (número y último id: no se borran ni cambian de fechas), cambios de estado de los
      periodos (historial escrito por trigger, también ante SQL directo) y facturas
      emitidas y recibidas (número, último id y suma de ``version``, que un trigger sube
      en cada UPDATE: un alta, un cambio o un borrado de borrador la cambian).
    Los nombres de las cuentas del gráfico 2 NO van en la caché: se leen en cada
    petición (``expense_group_names``).

    Orden: llamar ANTES de leer las cifras. Lo que se lea después es igual o más nuevo
    que la huella; si cambia algo entre medias, la petición siguiente tendrá otra clave
    y recalculará (nunca queda servida una cifra más antigua que su clave)."""
    company_id = ctx.company_id
    years = FiscalYear.objects.filter(company_id=company_id).aggregate(
        n=Count("id"), last=Max("id")
    )
    status_change = PeriodStatusChange.objects.filter(company_id=company_id).aggregate(
        last=Max("id")
    )["last"]
    invoices = [
        model.objects.filter(company_id=company_id).aggregate(
            n=Count("id"), last=Max("id"), versions=Sum("version")
        )
        for model in (Invoice, PurchaseInvoice)
    ]
    fingerprint = repr(
        (
            years["n"],
            years["last"],
            status_change,
            *((row["n"], row["last"], row["versions"]) for row in invoices),
        )
    )
    digest = hashlib.sha256(fingerprint.encode()).hexdigest()[:32]
    return (
        f"dashboard:v{CACHE_KEY_VERSION}:{company_id}:{ctx.currency}:{ctx.today.isoformat()}:"
        f"{ctx.snapshot.last_posting_number}:{digest}"
    )


def expense_group_names(company_id: int, codes: list[str]) -> dict[str, str]:
    """Nombre de las cuentas ``codes`` (grupos del gráfico 2). Una consulta por el índice
    único (empresa, código); se repite en cada petición, también con la caché."""
    if not codes:
        return {}
    return dict(
        Account.objects.filter(company_id=company_id, code__in=codes).values_list("code", "name")
    )


def _kpis(balances: dict[str, Decimal], results: dict[str, Decimal]) -> Kpis:
    revenue = -_prefix_sum(results, REVENUE)
    expenses = _prefix_sum(results, EXPENSES)
    class_8_net = -_prefix_sum(results, HAO)
    # −S(6+7+8) = −S(7) − S(6) − S(8) = KPI 2 − KPI 3 + neto de la clase 8.
    result = revenue - expenses + class_8_net
    customer_advances = -_prefix_sum(balances, CUSTOMER_ADVANCES)
    receivables = _prefix_sum(balances, RECEIVABLES) - _prefix_sum(balances, CUSTOMER_ADVANCES)
    supplier_advances = _prefix_sum(balances, SUPPLIER_ADVANCES)
    payables = -(_prefix_sum(balances, PAYABLES) - supplier_advances)
    treasury = _prefix_sum(balances, *TREASURY)
    treasury_credits = -_prefix_sum(balances, TREASURY_CREDITS)
    return Kpis(
        result=reports._amount(result),
        class_8_net=reports._amount(class_8_net),
        revenue=reports._amount(revenue),
        expenses=reports._amount(expenses),
        receivables=reports._amount(receivables),
        customer_advances=reports._amount(customer_advances),
        payables=reports._amount(payables),
        supplier_advances=reports._amount(supplier_advances),
        treasury=reports._amount(treasury),
        treasury_credits=reports._amount(treasury_credits),
        net_treasury=reports._amount(treasury - treasury_credits),
    )


def _back(day: datetime.date, months: int) -> datetime.date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return datetime.date(year, month + 1, min(day.day, last))


def _range(year: FiscalYear, today: datetime.date, window: str):
    months = {"month": 1, "quarter": 3, "year": 12}[window]
    start = year.start_date
    if window != "year":
        first = today.replace(day=1, month=today.month - (today.month - 1) % months)
        start = max(first, start)
    prior_start = _back(start, months)
    prior_end = _back(today, months)
    tomorrow = today + datetime.timedelta(days=1)
    if (window == "year" and today == year.end_date) or (
        window != "year" and tomorrow.day == 1 and (tomorrow.month - 1) % months == 0
    ):
        prior_end = start - datetime.timedelta(days=1)
    return start, prior_start, prior_end


def build_dashboard(
    *, user: User, window: str = "year", ctx: reports._Context | None = None
) -> Dashboard:
    """Todas las cifras del dashboard del ejercicio en curso (docs/dashboard.md §4).

    Permisos: los de ``start`` (se vuelven a exigir aunque llegue ``ctx``)."""
    if ctx is None:
        ctx = start(user)
    else:
        require_dashboard_access(user)
    year = current_fiscal_year(ctx.company_id, ctx.today)
    if year is None:
        return Dashboard(
            currency=ctx.currency, snapshot=ctx.snapshot, today=ctx.today, fiscal_year=None
        )

    lines = reports._lines(ctx).filter(entry__date__lte=ctx.today)
    window_start, prior_start, prior_end = _range(year, ctx.today, window)
    comparable = prior_end < window_start and (
        prior_start >= year.start_date
        or FiscalYear.objects.filter(
            company_id=ctx.company_id, start_date__lte=prior_start, end_date__gte=prior_end
        ).exists()
    )
    prior = {}
    if comparable:
        net = F("debit") - F("credit")
        prior = {
            "prior_balance": Sum(net, filter=Q(entry__date__lte=prior_end), default=ZERO),
            "prior_flow": Sum(
                net, filter=Q(entry__date__range=(prior_start, prior_end)), default=ZERO
            ),
        }
    in_window = Q(entry__date__gte=window_start)
    # Netos por cuenta: desde el origen (saldo) y desde el inicio de la ventana (resultado).
    by_account = (
        lines.values("account__code")
        .annotate(
            balance=Sum(F("debit") - F("credit"), default=ZERO),
            in_window=Sum(F("debit") - F("credit"), filter=in_window, default=ZERO),
            moves=Count("id", filter=in_window),
            **prior,
        )
        .order_by()
    )
    # Serie mensual (gráfico 1): por mes de la fecha del asiento y clase (6 o 7).
    by_month = (
        lines.filter(in_window)
        .filter(Q(account__code__startswith=EXPENSES) | Q(account__code__startswith=REVENUE))
        .annotate(month=TruncMonth("entry__date"), cls=Substr("account__code", 1, 1))
        .values("month", "cls")
        .annotate(net=Sum(F("debit") - F("credit"), default=ZERO))
        .order_by()
    )

    with reports._exact():
        balances: dict[str, Decimal] = {}
        results: dict[str, Decimal] = {}
        expense_moves: dict[str, int] = {}
        for row in by_account:
            code = row["account__code"]
            balances[code] = row["balance"]
            results[code] = row["in_window"]
            if code.startswith(EXPENSES) and row["moves"]:
                group = code[:EXPENSE_GROUP_DIGITS]
                expense_moves[group] = expense_moves.get(group, 0) + row["moves"]

        kpis = _kpis(balances, results)
        previous = None
        if comparable:
            previous = (
                prior_start,
                prior_end,
                _kpis(
                    {r["account__code"]: r["prior_balance"] for r in by_account},
                    {r["account__code"]: r["prior_flow"] for r in by_account},
                ),
            )

        # Gráfico 1: todos los meses del ejercicio; los futuros, a cero.
        monthly_nets: dict[tuple[datetime.date, str], Decimal] = {
            (row["month"], row["cls"]): row["net"] for row in by_month
        }
        this_month = ctx.today.replace(day=1)
        monthly = [
            MonthAmounts(
                month=month,
                revenue=reports._amount(-monthly_nets.get((month, REVENUE), ZERO)),
                expenses=reports._amount(monthly_nets.get((month, EXPENSES), ZERO)),
                future=month > this_month,
            )
            for month in _months(window_start, year.end_date if window == "year" else ctx.today)
        ]

        # Gráfico 2: grupos de 2 dígitos de la clase 6 con movimientos en el ejercicio.
        # Una cuenta de la clase con menos de 2 dígitos (la cuenta «6» con movimientos,
        # posible en un plan sin la clase desarrollada: entonces no admite subcuentas) no
        # tiene grupo de nivel 2: nunca da una barra «6»; su importe va al «Resto» y
        # cuenta como un elemento más (revisión de contador-revisor).
        group_totals: dict[str, Decimal] = {}
        ungrouped: Decimal | None = None
        for code, net in results.items():
            group = code[:EXPENSE_GROUP_DIGITS]
            if group not in expense_moves:
                continue
            if len(group) < EXPENSE_GROUP_DIGITS:
                ungrouped = (ungrouped or ZERO) + net
            else:
                group_totals[group] = group_totals.get(group, ZERO) + net
        # Mayor importe primero (admite negativos, que quedan al final); a igualdad, código.
        ordered = sorted(group_totals.items(), key=lambda item: (-item[1], item[0]))
        shown, rest = ordered[:EXPENSE_GROUPS_SHOWN], ordered[EXPENSE_GROUPS_SHOWN:]
        rest_amounts = [amount for _, amount in rest]
        if ungrouped is not None:
            rest_amounts.append(ungrouped)
        others = sum(rest_amounts, ZERO) if rest_amounts else None

    names = expense_group_names(ctx.company_id, [code for code, _ in shown])
    expense_groups = [
        ExpenseGroup(code=code, name=names.get(code, ""), amount=reports._amount(amount))
        for code, amount in shown
    ]

    periods = [
        PeriodItem(
            id=period.pk,
            label=period.label,
            start_date=period.start_date,
            end_date=period.end_date,
            status=period.status,
            close_deadline=period.close_deadline,
            close_overdue=period.is_close_overdue(ctx.today),
        )
        for period in AccountingPeriod.objects.filter(
            company_id=ctx.company_id, fiscal_year=year
        ).order_by("start_date")
    ]

    latest = (
        JournalEntry.objects.filter(
            company_id=ctx.company_id, posting_number__lte=ctx.snapshot.last_posting_number
        )
        .select_related("journal", "fiscal_year", "reversal_of__journal")
        .order_by("-posting_number")[:LATEST_ENTRIES]
    )
    latest_entries = [
        LatestEntry(
            id=entry.pk,
            number=entry.number,
            registration_number=entry.registration_number,
            fiscal_year_id=entry.fiscal_year_id,
            fiscal_year_start=entry.fiscal_year.start_date,
            fiscal_year_end=entry.fiscal_year.end_date,
            date=entry.date,
            description=entry.description,
            reversal_of_id=entry.reversal_of_id,
            reversal_of_number=entry.reversal_of.number if entry.reversal_of_id else None,
        )
        for entry in latest
    ]

    return Dashboard(
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        today=ctx.today,
        fiscal_year=year,
        kpis=kpis,
        start_date=window_start,
        previous=previous,
        monthly=monthly,
        expense_groups=expense_groups,
        expense_others=None if others is None else reports._amount(others),
        expense_others_count=len(rest_amounts),
        periods=periods,
        latest_entries=latest_entries,
        tasks=close_status(ctx, year),
    )
