"""Invariantes de los informes con asientos aleatorios cuadrados (hypothesis).

Cada ejemplo contabiliza sus asientos en un savepoint que se deshace al terminar. El
plan (con jerarquía de 4 niveles) viene del fixture y se crea una sola vez.

Se comprueba, para un periodo aleatorio:
- total Debe del periodo = SUM(debit) de las líneas del periodo = total Haber;
- total saldo inicial deudor = acreedor, y lo mismo con el final;
- cada fila de agrupación = suma, columna a columna, de las cuentas con movimientos de su
  subárbol (sin doble cómputo), y los totales = suma de esas cuentas;
- el libro mayor de cada clase cuadra con su fila del balance (saldo inicial y final
  netos, movimientos) y su saldo acumulado es correcto línea a línea;
- para el mismo periodo, totales del libro diario = total de la centralización =
  movimientos del periodo del balance.

Los asientos van a varios diarios, algunos se revierten (en la misma fecha o después),
y al final se desactivan un diario y las cuentas hoja que han quedado a saldo 0.
"""

import datetime
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.models import Sum
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounting import reports, services
from apps.accounting.models import JournalEntryLine
from apps.core.tenancy import company_context

from .helpers import line, od_journal, post, reverse_in_fiscal_year
from .report_data import make_chart

pytestmark = pytest.mark.django_db

PROPERTY_SETTINGS = settings(
    max_examples=25,
    deadline=None,
    database=None,  # sin carpeta .hypothesis en el repositorio
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
CHART = [
    ("4", "Terceros"),
    ("41", "Clientes"),
    ("411", "Clientes"),
    ("4111", "Cliente A"),
    ("4112", "Cliente B"),
    ("5", "Financieras"),
    ("571", "Caja"),
    ("6", "Gastos"),
    ("60", "Compras"),
    ("601", "Compras"),
    ("6011", "Compras A"),
    ("6012", "Compras B"),
    ("7", "Ingresos"),
    ("701", "Ventas"),
]
LEAVES = ["4111", "4112", "571", "6011", "6012", "701"]
FIRST_DAY = datetime.date(2025, 1, 1)
SPAN_DAYS = 600  # hasta 2026-08-24: nunca en el futuro
COLUMNS = (
    "opening_debit",
    "opening_credit",
    "period_debit",
    "period_credit",
    "closing_debit",
    "closing_credit",
)

days = st.integers(min_value=0, max_value=SPAN_DAYS)
amounts = st.integers(min_value=1, max_value=10**15)
JOURNALS = ["OD", "VEN", "BAN"]
entries = st.lists(
    st.tuples(
        days,
        st.lists(st.tuples(st.sampled_from(LEAVES), amounts), min_size=1, max_size=4),
        st.sampled_from(LEAVES),
        st.sampled_from(JOURNALS),
        st.one_of(st.none(), st.integers(min_value=0, max_value=90)),  # revertir N días después
    ),
    min_size=0,
    max_size=8,
)


class _Rollback(Exception):
    pass


@pytest.fixture
def chart(company_a, admin_a):
    with company_context(company_a):
        accounts = make_chart(admin_a, CHART)
        journals = {
            "OD": od_journal(),
            "VEN": services.create_journal(code="VEN", name="Ventas", user=admin_a),
            "BAN": services.create_journal(code="BAN", name="Banco", user=admin_a),
        }
    return accounts, journals


def _day(offset: int) -> datetime.date:
    return FIRST_DAY + datetime.timedelta(days=offset)


def _post_all(admin, chart, data):
    accounts, journals = chart
    for offset, debits, credit_account, journal, reverse_after in data:
        total = sum(a for _, a in debits)
        entry = post(
            admin,
            [line(accounts[c], debit=Decimal(a)) for c, a in debits]
            + [line(accounts[credit_account], credit=Decimal(total))],
            date=_day(offset),
            journal=journals[journal],
        )
        if reverse_after is not None:
            # Storno en otro ejercicio: rechazado; se hace al cierre del del original.
            reverse_in_fiscal_year(
                entry, date=_day(min(offset + reverse_after, SPAN_DAYS)), user=admin
            )
    # Al final (no se contabiliza en un diario ni en una cuenta desactivados): un diario
    # y las hojas a saldo 0 (D-014: solo se desactiva una cuenta sin saldo).
    services.set_journal_active(journals["BAN"], is_active=False, user=admin)
    for code in LEAVES:
        account = accounts[code]
        balance = JournalEntryLine.objects.filter(account=account).aggregate(
            d=Sum("debit", default=Decimal(0)), c=Sum("credit", default=Decimal(0))
        )
        if balance["d"] == balance["c"]:
            services.set_account_active(account, is_active=False, user=admin)


def _check(admin, chart, data, period):
    _post_all(admin, chart, data)
    date_from, date_to = sorted(_day(d) for d in period)
    report = reports.trial_balance(
        user=admin, date_from=date_from, date_to=date_to, include_zero=True
    )
    t = report.totals
    sums = JournalEntryLine.objects.filter(
        entry__date__gte=date_from, entry__date__lte=date_to
    ).aggregate(d=Sum("debit", default=Decimal(0)), c=Sum("credit", default=Decimal(0)))
    assert t.period_debit == sums["d"] == sums["c"] == t.period_credit
    assert t.opening_debit == t.opening_credit
    assert t.closing_debit == t.closing_credit

    rows = {r.code: r for r in report.rows}
    for code, row in rows.items():
        leaves = [rows[c] for c in LEAVES if c.startswith(code)]
        for column in COLUMNS:
            expected = sum((getattr(r.amounts, column) for r in leaves), Decimal(0))
            assert getattr(row.amounts, column) == expected, (code, column)
    for column in COLUMNS:
        expected = sum((getattr(rows[c].amounts, column) for c in LEAVES), Decimal(0))
        assert getattr(t, column) == expected

    for leaf in LEAVES:  # saldo final neto = inicial + Debe − Haber
        a = rows[leaf].amounts
        assert min(a.opening_debit, a.opening_credit) == 0
        assert min(a.closing_debit, a.closing_credit) == 0
        assert (
            a.closing_debit - a.closing_credit
            == a.opening_debit - a.opening_credit + a.period_debit - a.period_credit
        )

    for cls in ("4", "6"):
        ledger = reports.general_ledger(
            user=admin, account_code=cls, date_from=date_from, date_to=date_to, page_size=500
        )
        net = sum(
            (rows[c].amounts.opening_debit - rows[c].amounts.opening_credit)
            for c in LEAVES
            if c.startswith(cls)
        )
        assert ledger.opening_balance == net
        assert ledger.totals.debit == rows[cls].amounts.period_debit
        assert ledger.totals.credit == rows[cls].amounts.period_credit
        balance = ledger.opening_balance
        for ln in ledger.lines:
            balance += ln.debit - ln.credit
            assert ln.balance == balance
        assert ledger.closing_balance == balance

    # Invariante entre informes (mismo periodo).
    journal = reports.general_journal(user=admin, date_from=date_from, date_to=date_to, page_size=1)
    central = reports.monthly_centralization(user=admin, date_from=date_from, date_to=date_to)
    movements = reports.DebitCredit(t.period_debit, t.period_credit)
    assert journal.totals == central.totals == movements
    assert sum((m.totals.debit for m in central.months), Decimal(0)) == t.period_debit
    assert sum((j.debit for j in central.journals), Decimal(0)) == t.period_debit


@PROPERTY_SETTINGS
@given(data=entries, period=st.tuples(days, days))
def test_trial_balance_invariants_with_random_entries(chart, company_a, admin_a, data, period):
    try:
        with transaction.atomic(), company_context(company_a):
            _check(admin_a, chart, data, period)
            raise _Rollback
    except _Rollback:
        pass
