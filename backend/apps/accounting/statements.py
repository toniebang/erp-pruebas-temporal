"""Balance y cuenta de resultados de un ejercicio (función 9.2, SYSCOHADA sistema normal).

Solo lectura y con las reglas comunes de ``apps.accounting.reports`` (empresa activa, rol
de informes, foto fija, ``Decimal`` exacto). Qué cuenta va a cada línea:
``apps.accounting.statement_layout``.

- Los dos estados salen de la misma consulta y de la misma foto fija, con el ejercicio
  pedido y, al lado, el anterior (``None`` si la empresa no lo tiene).
- BALANCE: saldos al final del ejercicio, desde el origen. Antes de repartir el resultado.
- RESULTADOS: movimientos de las clases 6 a 8 dentro del ejercicio, sin los asientos que
  las saldan contra la 13 (``_classify_entries``): así el informe da lo mismo antes y
  después de cerrar las cuentas.
- CJ (resultado del ejercicio) es siempre el resultado neto (XI) de la cuenta de
  resultados. Lo demás que quede en la 13 o en las clases 6 a 8 es de ejercicios
  anteriores y está sin aplicar: va a CH con las cuentas 12, y se informa aparte
  (``pending_result``). Si el resultado del año ya se ha repartido dentro del propio año,
  ese reparto sale en CH con signo contrario. POR VERIFICAR: la tabla del libro (p. 1049)
  pone toda la 13 en CJ.
- NO COMPENSACIÓN (AUDCIF 34): las cuentas 185, 42 a 47, 52 y 53 van al activo o al pasivo
  según el saldo de cada cuenta; si la cuenta exige tercero, según el de cada tercero.
  Clientes (41) y proveedores (40) van enteros a su línea, como en la tabla, y se informa
  de los saldos contrarios (``customers_in_credit``, ``suppliers_in_debit``) para que se
  reclasifiquen a la 419 o la 409. Límite: en una cuenta 42 a 47 que NO exige tercero, los
  saldos contrarios de dos personas se compensan y el informe no puede saberlo.
- Una cuenta con saldo que no cae en ninguna línea NO se reparte a ojo: sale en
  ``unassigned``. Invariante (probado): total activo − total pasivo = −Σ de sus saldos
  (Debe − Haber); sin cuentas sin asignar, el balance cuadra siempre.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import Decimal

from django.db.models import F, Q, Sum
from django.db.models.functions import Substr

from apps.core.models import Company, User

from . import cash_flow, reports
from . import statement_layout as layout
from .models import ZERO, Account, FiscalYear, JournalEntry, JournalEntryLine, PeriodStatus

NO_LINE = "no_line"  # el SYSCOHADA no da ninguna línea a esa cuenta
WRONG_SIDE = "wrong_side"  # la tiene, pero no para un saldo de ese signo (caja acreedora)

RESULT_CLASSES = reports.RESULT_CLASS_PREFIXES
YEAR_RESULT = "13"
# Asientos citados en los avisos, como mucho.
MAX_LISTED_ENTRIES = 20


class FiscalYearNotFoundError(reports.ReportError):
    """El ejercicio no existe en la empresa activa (la API responde 404)."""


@dataclass(frozen=True)
class Amounts:
    """``value`` es el importe de la línea; en el activo, ``gross`` − ``contra``."""

    value: Decimal = ZERO
    gross: Decimal = ZERO
    contra: Decimal = ZERO

    def __add__(self, other: Amounts) -> Amounts:
        return Amounts(
            self.value + other.value, self.gross + other.gross, self.contra + other.contra
        )


NOTHING = Amounts()


@dataclass(frozen=True)
class AccountDetail:
    account_id: int
    code: str
    name: str
    current: Amounts
    previous: Amounts


@dataclass(frozen=True)
class StatementRow:
    row: layout.Row
    current: Amounts
    previous: Amounts
    accounts: list[AccountDetail]


@dataclass(frozen=True)
class Unassigned:
    account_id: int
    code: str
    name: str
    reason: str
    # Debe − Haber: positivo = deudor.
    current: Decimal
    previous: Decimal


@dataclass(frozen=True)
class EntryRef:
    id: int
    number: str


@dataclass(frozen=True)
class YearChecks:
    """Comprobaciones de una columna (un ejercicio)."""

    difference: Decimal  # total activo − total pasivo
    pending_result: Decimal  # resultados anteriores sin aplicar, dentro de CH
    customers_in_credit: Decimal
    suppliers_in_debit: Decimal
    cash_difference: Decimal = ZERO  # tesorería del balance − la de los flujos (ZH)


@dataclass(frozen=True)
class FinancialStatements:
    company_name: str
    tax_id: str
    period: reports.Period
    currency: str
    snapshot: reports.Snapshot
    fiscal_year: FiscalYear
    previous_year: FiscalYear | None
    closing_entries: list[EntryRef]  # del ejercicio, fuera de la cuenta de resultados
    mixed_entries: list[EntryRef]  # del ejercicio, dudosos: ver ``_classify_entries``
    cash_entries: list[EntryRef]  # del ejercicio, dudosos en los flujos: ``cash_flow``
    provisional: bool  # el ejercicio tiene periodos sin cerrar
    assets: list[StatementRow]
    liabilities: list[StatementRow]
    income: list[StatementRow]
    cash_flows: list[StatementRow]
    unassigned: list[Unassigned]
    shared_accounts: list[str]  # deterioros que podrían repartirse entre varias líneas
    checks: YearChecks
    previous_checks: YearChecks | None


def months(year: FiscalYear) -> int:
    start, end = year.start_date, year.end_date
    return (end.year - start.year) * 12 + end.month - start.month + 1


@dataclass
class _Column:
    """Cálculo de un ejercicio."""

    # (línea, cuenta) -> importe
    lines: dict[tuple[str, int], Amounts] = field(default_factory=lambda: defaultdict(Amounts))
    # (cuenta, motivo) -> Debe − Haber
    unassigned: dict[tuple[int, str], Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    pending_result: Decimal = ZERO

    def add(self, ref: str, account_id: int, amounts: Amounts) -> None:
        self.lines[ref, account_id] += amounts

    def leave_out(self, account_id: int, reason: str, net: Decimal) -> None:
        self.unassigned[account_id, reason] += net


def _classify_entries(ctx, year: FiscalYear) -> tuple[list[int], list[EntryRef], list[EntryRef]]:
    """Asientos que saldan las clases 6 a 8 contra la 13. Devuelve los ids de todos
    (con sus correcciones, de cualquier fecha) y, del ejercicio, los que se han dejado
    fuera de la cuenta de resultados y los dudosos (``mixed``).

    - Cierre: solo tiene líneas en la 13 y en las clases 6 a 8. Uno de apertura con la 13
      lleva también otras cuentas, así que no lo es.
    - Una corrección es lo que sea su ORIGINAL, no lo que parezca por sus líneas: un
      storno parcial puede tocar solo algunas.
    - Dudoso: mezcla clases 6 a 8 con 11, 12 o 13 y no es un cierre (saldar contra la 12,
      o con el impuesto dentro). No se adivina: cuenta como operación y se avisa.
    Los que ya están anulados del todo no se citan."""
    # Por pasos y no con subconsultas: con las tablas recién cargadas (sin estadísticas)
    # PostgreSQL cruza las líneas consigo mismas y tarda minutos con cientos de asientos.
    # Son pocos asientos: los que tocan 11, 12 o 13.
    equity = list(
        Account.objects.filter(company_id=ctx.company_id)
        .annotate(group=Substr("code", 1, 2))
        .filter(group__in=("11", "12", YEAR_RESULT))
        .values_list("id", flat=True)
    )
    candidates = set(
        reports._lines(ctx)
        .filter(
            entry__date__lte=year.end_date,
            entry__reversal_of__isnull=True,
            account_id__in=equity,
        )
        .values_list("entry_id", flat=True)
    )
    originals = JournalEntryLine.objects.filter(company_id=ctx.company_id, entry_id__in=candidates)
    codes: dict[int, set[str]] = defaultdict(set)
    for entry_id, code in originals.values_list("entry_id", "account__code"):
        codes[entry_id].add(code)
    closing, mixed = set(), set()
    for entry_id, used in codes.items():
        if not any(code.startswith(RESULT_CLASSES) for code in used):
            continue
        pure = all(code.startswith((*RESULT_CLASSES, YEAR_RESULT)) for code in used)
        (closing if pure else mixed).add(entry_id)
    corrections = set(
        reports._entries(ctx).filter(reversal_of_id__in=closing).values_list("id", flat=True)
    )

    return sorted(closing | corrections), _refs(ctx, year, closing), _refs(ctx, year, mixed)


def _refs(ctx, year: FiscalYear, ids: set[int]) -> list[EntryRef]:
    """Asientos del ejercicio que se citan en un aviso, sin los anulados del todo."""
    entries = (
        reports._entries(ctx)
        .filter(pk__in=ids, date__gte=year.start_date, date__lte=year.end_date)
        .exclude(
            pk__in=JournalEntry.objects.filter(
                company_id=ctx.company_id, reversal_of_id__in=ids, is_partial=False
            ).values("reversal_of_id")
        )
        .select_related("journal")
        .order_by("date", "posting_number")[:MAX_LISTED_ENTRIES]
    )
    return [EntryRef(entry.pk, entry.number) for entry in entries]


def _net(condition: Q | None = None) -> Sum:
    return Sum(F("debit") - F("credit"), filter=condition, default=ZERO)


def _party_nets(ctx, year: FiscalYear, previous: FiscalYear | None) -> dict:
    """``{cuenta: [(saldo, anterior, al empezar el anterior), ...]}``, uno por tercero (y
    otro para las líneas sin tercero), de las cuentas que lo exigen, de proveedores y de
    clientes."""
    rows = (
        reports._lines(ctx)
        .filter(
            Q(account__requires_party=True)
            | Q(account__code__startswith="40")
            | Q(account__code__startswith="41"),
            entry__date__lte=year.end_date,
        )
        .values("account_id", "party_id")
        .annotate(
            closing=_net(),
            before=_net(_until(previous)),
            origin=_net(_before(previous)),
        )
        .order_by()
    )
    result: dict[int, list[tuple[Decimal, ...]]] = defaultdict(list)
    for row in rows:
        result[row["account_id"]].append((row["closing"], row["before"], row["origin"]))
    return result


def _until(year: FiscalYear | None) -> Q:
    return Q(entry__date__lte=year.end_date if year else datetime.date.min)


def _before(year: FiscalYear | None) -> Q:
    return Q(entry__date__lt=year.start_date if year else datetime.date.min)


def _shared_target(
    code: str, codes: set[str], in_use: dict[str, dict[str, Decimal]]
) -> tuple[str, bool]:
    """Línea de un deterioro de ``SHARED_CONTRA`` y si hay duda.

    Una subcuenta con la misma terminación que un bien del plan (29193 para 2193) va con
    él. Si no, va donde haya bienes con saldo (``in_use``: familia -> línea -> bruto); con
    varias líneas posibles, a la de mayor importe y se avisa."""
    family = layout.SHARED_CONTRA[code[:4]]
    twin = family + code[4:]
    ref, size = layout.match(layout.GROSS, twin)
    if len(code) > 4 and ref is not None and (twin in codes or size > len(family)):
        return ref, False
    lines = in_use[family]
    if lines:
        return max(sorted(lines), key=lambda item: lines[item]), len(lines) > 1
    return layout.CONTRA.get(code[:4]) or layout.CONTRA[code[:3]], False


def _place(column: _Column, account_id: int, code: str, nets: list[Decimal], contra_ref) -> None:
    """Lleva el saldo de una cuenta de balance a su línea: manda el prefijo más largo de
    todas las tablas. ``nets``: Debe − Haber de la cuenta o, si va por tercero, de cada
    uno."""
    net = sum(nets, ZERO)
    gross_ref, gross = layout.match(layout.GROSS, code)
    credit_ref, credit = layout.match(layout.CREDIT, code)
    _, contra = layout.match(layout.CONTRA, code)
    debit_ref, by_debit = layout.match(layout.DEBIT_SIDE, code)
    other_ref, by_credit = layout.match(layout.CREDIT_SIDE, code)
    longest = max(gross, credit, contra, by_debit, by_credit)
    if longest == 0:
        if net:
            column.leave_out(account_id, NO_LINE, net)
    elif longest == contra:
        column.add(contra_ref(code), account_id, Amounts(value=net, contra=-net))
    elif longest == gross:
        column.add(gross_ref, account_id, Amounts(value=net, gross=net))
    elif longest == credit:
        column.add(credit_ref, account_id, Amounts(value=-net))
    else:
        # Según el saldo. Sin línea en ningún lado (475), o solo en el contrario (caja).
        reason = NO_LINE if debit_ref is None and other_ref is None else WRONG_SIDE
        for amount in nets:
            ref = debit_ref if amount > ZERO else other_ref
            if amount == ZERO:
                continue
            if ref is None:
                column.leave_out(account_id, reason, amount)
            elif amount > ZERO:
                column.add(ref, account_id, Amounts(value=amount, gross=amount))
            else:
                column.add(ref, account_id, Amounts(value=-amount))


def _totals(rows: tuple[layout.Row, ...], values: dict[str, Amounts]) -> dict[str, Amounts]:
    """Añade a ``values`` (líneas) las sumas. Una suma puede ir antes que sus líneas
    (AD) o apoyarse en otra suma, así que se resuelve por referencia y no por orden."""
    by_ref = {row.ref: row for row in rows}

    def value(ref: str) -> Amounts:
        if ref not in values:
            values[ref] = sum((value(part) for part in by_ref[ref].adds), NOTHING)
        return values[ref]

    for row in rows:
        value(row.ref)
    return values


def _column_values(column: _Column) -> dict[str, Amounts]:
    """Importe de cada línea y suma de los tres estados."""
    by_ref: dict[str, Amounts] = defaultdict(Amounts)
    for (ref, _), amounts in column.lines.items():
        by_ref[ref] += amounts

    def lines(rows):
        return {row.ref: by_ref.get(row.ref, NOTHING) for row in rows if row.kind == layout.LINE}

    values = _totals(layout.INCOME, lines(layout.INCOME))
    credit = lines(layout.LIABILITIES)
    credit["CJ"] = Amounts(value=values["XI"].value)
    credit["CH"] += Amounts(value=column.pending_result)
    return (
        values | _totals(layout.ASSETS, lines(layout.ASSETS)) | _totals(layout.LIABILITIES, credit)
    )


def financial_statements(*, user: User, fiscal_year: int) -> FinancialStatements:
    """Balance y cuenta de resultados del ejercicio ``fiscal_year`` (id)."""
    ctx = reports._start(user)
    years = FiscalYear.objects.filter(company_id=ctx.company_id)
    year = years.filter(pk=fiscal_year).first()
    if year is None:
        raise FiscalYearNotFoundError("El ejercicio no existe.")
    previous = years.filter(end_date__lt=year.start_date).order_by("-end_date").first()
    company = Company.objects.get(pk=ctx.company_id)

    closing_ids, closing_entries, mixed_entries = _classify_entries(ctx, year)
    operating = ~Q(entry_id__in=closing_ids)

    def within(target: FiscalYear | None) -> Q:
        if target is None:
            return Q(entry__date__lte=datetime.date.min)
        return Q(entry__date__gte=target.start_date, entry__date__lte=target.end_date) & operating

    sums = list(
        reports._lines(ctx)
        .filter(entry__date__lte=year.end_date)
        .values("account_id")
        .annotate(
            closing=_net(),
            before=_net(_until(previous)),
            origin=_net(_before(previous)),
            result=_net(within(year)),
            result_before=_net(within(previous)),
        )
        .order_by()
    )
    accounts = {
        a["id"]: a
        for a in Account.objects.filter(company_id=ctx.company_id).values(
            "id", "code", "name", "requires_party"
        )
    }
    by_party = _party_nets(ctx, year, previous)

    with reports._exact():
        columns, report = _build(accounts, sums, by_party, has_previous=previous is not None)
        # Cada ejercicio empieza donde acaba el anterior: columnas [pedido, anterior, origen].
        flows = [
            cash_flow.flows(ctx, accounts, item, closing_ids, columns[n + 1], columns[n])
            for n, item in enumerate(filter(None, (year, previous)))
        ]
        report["cash_flows"] = [
            StatementRow(row, *(Amounts(value=item.values[row.ref]) for item in flows), [])
            if previous
            else StatementRow(row, Amounts(value=flows[0].values[row.ref]), NOTHING, [])
            for row in layout.CASH_FLOWS
        ]
        for key, item in zip(("checks", "previous_checks"), flows, strict=False):
            report[key] = replace(report[key], cash_difference=reports._amount(item.difference))
    return FinancialStatements(
        company_name=company.name,
        tax_id=company.tax_id,
        period=reports.Period(year.start_date, year.end_date),
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        fiscal_year=year,
        previous_year=previous,
        closing_entries=closing_entries,
        mixed_entries=mixed_entries,
        cash_entries=_refs(ctx, year, flows[0].mixed_entries),
        provisional=year.periods.exclude(status=PeriodStatus.CLOSED).exists(),
        **report,
    )


def _build(accounts: dict, sums: list[dict], by_party: dict, *, has_previous: bool) -> tuple:
    """Columnas [ejercicio, anterior, inicio del anterior] y las partes del informe."""
    codes = {account["code"] for account in accounts.values()}
    doubtful: set[str] = set()

    def contra_ref_for(closing_key: str):
        """Línea de un deterioro con los bienes de ESE ejercicio: la columna del anterior
        debe salir igual que en su propio informe."""
        in_use: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for row in sums:
            code = accounts[row["account_id"]]["code"]
            if code[:3] in layout.SHARED_CONTRA.values() and row[closing_key]:
                ref, _ = layout.match(layout.GROSS, code)
                if ref is not None:
                    in_use[code[:3]][ref] += row[closing_key]

        def contra_ref(code: str) -> str:
            if code[:4] not in layout.SHARED_CONTRA:
                return layout.match(layout.CONTRA, code)[0]
            ref, doubt = _shared_target(code, codes, in_use)
            if doubt:
                doubtful.add(code)
            return ref

        return contra_ref

    columns = []
    checks = []
    for index, (closing_key, result_key) in enumerate(
        # Del inicio del ejercicio anterior solo se usa el balance, para los flujos.
        (("closing", "result"), ("before", "result_before"), ("origin", None))
    ):
        column = _Column()
        contra_ref = contra_ref_for(closing_key)
        unclosed = year_result = memo = ZERO
        memo_accounts = []
        customers = suppliers = ZERO
        for row in sums:
            account_id = row["account_id"]
            account = accounts[account_id]
            code, net = account["code"], row[closing_key]
            if code.startswith(RESULT_CLASSES):
                movement = row[result_key] if result_key else ZERO
                unclosed += net
                year_result += movement
                ref, _ = layout.match(layout.RESULT, code)
                if ref is not None:
                    column.add(ref, account_id, Amounts(value=-movement))
                elif movement:
                    column.leave_out(account_id, NO_LINE, movement)
            elif code.startswith(YEAR_RESULT):
                unclosed += net
            elif code.startswith("9"):
                memo += net
                memo_accounts.append((account_id, net))
            else:
                parties = [pair[index] for pair in by_party.get(account_id, ())]
                per_party = account["requires_party"] and parties
                if code.startswith("41") and not code.startswith("419"):
                    customers -= sum((n for n in parties if n < ZERO), ZERO)
                elif code.startswith("40") and not code.startswith("409"):
                    suppliers += sum((n for n in parties if n > ZERO), ZERO)
                if net or per_party:
                    nets = parties if per_party else [net]
                    _place(column, account_id, code, nets, contra_ref)
        # Lo que queda en la 13 y en las clases 6 a 8 y no es de este ejercicio.
        column.pending_result = -(unclosed - year_result)
        # La clase 9 no forma parte de estos estados y se compensa sola. Si no, descuadra.
        if memo:
            for account_id, net in memo_accounts:
                if net:
                    column.leave_out(account_id, NO_LINE, net)
        values = _column_values(column)
        columns.append((column, values))
        checks.append(
            YearChecks(
                difference=reports._amount(values["BZ"].value - values["DZ"].value),
                pending_result=reports._amount(column.pending_result),
                customers_in_credit=reports._amount(customers),
                suppliers_in_debit=reports._amount(suppliers),
            )
        )
    (current, values), (before, values_before), _origin = columns

    details: dict[str, list[AccountDetail]] = defaultdict(list)
    for ref, account_id in sorted(
        {*current.lines, *before.lines}, key=lambda key: accounts[key[1]]["code"]
    ):
        now = current.lines.get((ref, account_id), NOTHING)
        then = before.lines.get((ref, account_id), NOTHING)
        if now != NOTHING or then != NOTHING:
            account = accounts[account_id]
            details[ref].append(
                AccountDetail(account_id, account["code"], account["name"], now, then)
            )

    def rows(statement: tuple[layout.Row, ...]) -> list[StatementRow]:
        return [
            StatementRow(row, values[row.ref], values_before[row.ref], details.get(row.ref, []))
            for row in statement
        ]

    unassigned = [
        Unassigned(
            account_id=account_id,
            code=accounts[account_id]["code"],
            name=accounts[account_id]["name"],
            reason=reason,
            current=reports._amount(current.unassigned.get((account_id, reason), ZERO)),
            previous=reports._amount(before.unassigned.get((account_id, reason), ZERO)),
        )
        for account_id, reason in sorted(
            {*current.unassigned, *before.unassigned},
            key=lambda key: (accounts[key[0]]["code"], key[1]),
        )
    ]
    return columns, {
        "assets": rows(layout.ASSETS),
        "liabilities": rows(layout.LIABILITIES),
        "income": rows(layout.INCOME),
        "unassigned": unassigned,
        "shared_accounts": sorted(doubtful),
        "checks": checks[0],
        "previous_checks": checks[1] if has_previous else None,
    }
