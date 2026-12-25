"""Pruebas adversariales de los informes (función 3): importes extremos, jerarquías
por prefijo con trampas, fechas límite, parámetros de URL maliciosos, mayor paginado,
aislamiento entre empresas y rendimiento.

No repiten las de ``test_reports_services.py``/``test_reports_api.py``: aquí cada
informe se compara con un ORÁCULO independiente calculado en Python a partir de las
líneas guardadas (no con valores esperados escritos a mano), y se buscan los casos
que esas pruebas no cubren.
"""

import datetime
import json
import time
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounting import reports, services
from apps.accounting.models import Account, JournalEntry, JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.models import Company, Membership, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import (
    line,
    od_journal,
    post,
    raw_account,
    reverse_entry,
    reverse_in_fiscal_year,
    simple_entry,
)
from .report_data import make_chart

pytestmark = pytest.mark.django_db

D = Decimal
ZERO = D("0")
BASE = "/api/accounting/reports"
COLUMNS = (
    "opening_debit",
    "opening_credit",
    "period_debit",
    "period_credit",
    "closing_debit",
    "closing_credit",
)
XAF_MAX = D("999999999999999999")  # mayor importe entero que cabe en NUMERIC(20, 2)


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


@pytest.fixture
def api(admin_a, company_a, client_for):
    return _client(client_for, admin_a, company_a)


def _get(api, url, status=200):
    response = api.get(url)
    assert response.status_code == status, response.content
    return response.json() if response.content else None


# ------------------------------------------------------------------------- oráculo


def _facts():
    """Todas las líneas de la empresa activa, con lo que necesita el oráculo."""
    return list(
        JournalEntryLine.objects.values_list(
            "entry_id",
            "line_no",
            "account__code",
            "entry__date",
            "entry__registration_number",
            "entry__journal_id",
            "debit",
            "credit",
        )
    )


def _columns(opening, debit, credit):
    closing = opening + debit - credit
    return (
        max(opening, ZERO),
        max(-opening, ZERO),
        debit,
        credit,
        max(closing, ZERO),
        max(-closing, ZERO),
    )


def _oracle_trial_balance(facts, codes, date_from, date_to):
    """(filas por código, totales, códigos con movimiento en su subárbol). Cada fila de
    agrupación = suma por columnas de las cuentas con líneas de su subárbol por
    PREFIJO de código."""
    per_account = {}
    for _, _, code, date, _, _, debit, credit in facts:
        if date > date_to:
            continue
        acc = per_account.setdefault(code, [ZERO, ZERO, ZERO, 0])
        if date < date_from:
            acc[0] += debit - credit
        else:
            acc[1] += debit
            acc[2] += credit
            acc[3] += 1  # líneas del periodo: un storno que anula suma 0, pero cuenta
    cols = {code: _columns(*values[:3]) for code, values in per_account.items()}
    moved = {code for code, (o, _d, _c, n) in per_account.items() if o or n}

    def add(rows):
        return tuple(sum(col, ZERO) for col in zip(*rows, strict=True)) if rows else (ZERO,) * 6

    rows = {}
    active = set()
    for code in codes:
        subtree = [k for k in cols if k.startswith(code)]
        rows[code] = add([cols[k] for k in subtree])
        if any(k in moved for k in subtree):
            active.add(code)
    totals = add(list(cols.values()))
    return rows, totals, active


def _cols(amounts):
    return tuple(getattr(amounts, c) for c in COLUMNS)


def _check_trial_balance(user, date_from, date_to, include_zero=True, max_level=None):
    facts = _facts()
    codes = list(Account.objects.order_by("code").values_list("code", flat=True))
    expected, totals, active = _oracle_trial_balance(facts, codes, date_from, date_to)
    report = reports.trial_balance(
        user=user,
        date_from=date_from,
        date_to=date_to,
        include_zero=include_zero,
        max_level=max_level,
    )
    shown = [
        c
        for c in codes
        if (include_zero or c in active) and (max_level is None or len(c) <= max_level)
    ]
    assert [r.code for r in report.rows] == shown
    for row in report.rows:
        assert _cols(row.amounts) == expected[row.code], row.code
        assert row.is_leaf == (not any(c != row.code and c.startswith(row.code) for c in codes))
        assert row.depth == 1 + sum(1 for c in codes if c != row.code and row.code.startswith(c))
    assert _cols(report.totals) == totals
    t = report.totals
    assert t.opening_debit == t.opening_credit
    assert t.period_debit == t.period_credit
    assert t.closing_debit == t.closing_credit
    return report


def _all_ledger_pages(user, page_size, **kwargs):
    first = reports.general_ledger(user=user, page_size=page_size, page=1, **kwargs)
    pages = [first]
    for number in range(2, first.page.num_pages + 1):
        pages.append(reports.general_ledger(user=user, page_size=page_size, page=number, **kwargs))
    return pages


def _check_ledger(user, code, date_from, date_to, page_size):
    facts = _facts()
    subtree = [f for f in facts if f[2].startswith(code) and f[3] <= date_to]
    opening = sum((f[6] - f[7] for f in subtree if f[3] < date_from), ZERO)
    in_period = sorted((f for f in subtree if f[3] >= date_from), key=lambda f: (f[3], f[4], f[1]))
    pages = _all_ledger_pages(
        user, page_size, account_code=code, date_from=date_from, date_to=date_to
    )
    lines = [ln for page in pages for ln in page.lines]
    assert [(ln.entry_id, ln.line_no) for ln in lines] == [(f[0], f[1]) for f in in_period]
    balance = opening
    for ln, f in zip(lines, in_period, strict=True):
        balance += f[6] - f[7]
        assert (ln.debit, ln.credit, ln.balance) == (f[6], f[7], balance)
        assert ln.account_code == f[2]
    for page in pages:
        assert page.opening_balance == opening
        assert page.closing_balance == balance
        assert page.page.count == len(in_period)
        assert page.totals.debit == sum((f[6] for f in in_period), ZERO)
        assert page.totals.credit == sum((f[7] for f in in_period), ZERO)


# ----------------------------------------------------- invariantes con datos aleatorios

PROPERTY_SETTINGS = settings(
    max_examples=20,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
# Plan inicial: hojas y agrupaciones "huecas" (sin intermedias); las intermedias se
# crean DESPUÉS de contabilizar en las hojas (se cuelgan entre la clase y la hoja).
RANDOM_CHART = [
    ("4", "Terceros"),
    ("4011", "Proveedor A"),
    ("4111", "Cliente A"),
    ("5", "Financieras"),
    ("571", "Caja"),
    ("6", "Gastos"),
    ("6011", "Compras A"),
    ("6012", "Compras B"),
    ("61", "Transportes"),
    ("7011", "Ventas A"),
]
RANDOM_LEAVES = ["4011", "4111", "571", "6011", "6012", "61", "7011"]
LATER_GROUPS = ["40", "401", "41", "411", "60", "601", "70", "701", "57"]
FIRST_DAY = datetime.date(2023, 1, 1)
SPAN_DAYS = 1250  # hasta 2026-06-04: varios años y siempre en el pasado

_days = st.integers(min_value=0, max_value=SPAN_DAYS)
_entry = st.tuples(
    st.just("entry"),
    _days,
    st.integers(min_value=0, max_value=2),  # diario
    st.lists(
        st.tuples(st.sampled_from(RANDOM_LEAVES), st.integers(min_value=1, max_value=10**12)),
        min_size=1,
        max_size=3,
    ),
    st.sampled_from(RANDOM_LEAVES),
    st.one_of(st.none(), st.integers(min_value=0, max_value=60)),  # reversión tras n días
)
_group = st.tuples(st.just("group"), st.sampled_from(LATER_GROUPS))
_steps = st.lists(st.one_of(_entry, _entry, _group), min_size=1, max_size=12)


class _Rollback(Exception):
    pass


@pytest.fixture
def random_books(company_a, admin_a):
    with company_context(company_a):
        acc = make_chart(admin_a, RANDOM_CHART)
        journals = [
            od_journal(),
            services.create_journal(code="VEN", name="Ventas", user=admin_a),
            services.create_journal(code="BAN", name="Banco", user=admin_a),
        ]
    return acc, journals


def _day(offset):
    return FIRST_DAY + datetime.timedelta(days=offset)


def _play(admin, acc, journals, steps):
    for step in steps:
        if step[0] == "group":
            if not Account.objects.filter(code=step[1]).exists():
                services.create_account(code=step[1], name=f"Grupo {step[1]}", user=admin)
            continue
        _, offset, journal, debits, credit_leaf, reversal = step
        total = sum(amount for _, amount in debits)
        entry = post(
            admin,
            [line(acc[c], debit=D(a)) for c, a in debits]
            + [line(acc[credit_leaf], credit=D(total))],
            date=_day(offset),
            journal=journals[journal],
        )
        if reversal is not None:
            # Storno en otro ejercicio: rechazado (other_fiscal_year); se hace el último
            # día del ejercicio del original.
            reverse_in_fiscal_year(entry, date=_day(min(offset + reversal, SPAN_DAYS)), user=admin)


@PROPERTY_SETTINGS
@given(
    steps=_steps,
    period=st.tuples(_days, _days),
    include_zero=st.booleans(),
    max_level=st.one_of(st.none(), st.integers(min_value=1, max_value=5)),
    page_size=st.integers(min_value=1, max_value=7),
    ledger_code=st.sampled_from(["4", "40", "401", "4011", "6", "60", "601", "61", "571", "7"]),
)
def test_trial_balance_and_ledger_match_python_oracle_with_reversals_journals_and_late_groups(
    random_books, company_a, admin_a, steps, period, include_zero, max_level, page_size, ledger_code
):
    """Asientos aleatorios en 3 diarios y 4 años, con reversiones y cuentas intermedias
    creadas después de contabilizar: el balance (todas las filas y columnas) y el mayor
    paginado coinciden con un oráculo calculado en Python desde las líneas."""
    acc, journals = random_books
    date_from, date_to = sorted(_day(d) for d in period)
    try:
        with transaction.atomic(), company_context(company_a):
            _play(admin_a, acc, journals, steps)
            _check_trial_balance(admin_a, date_from, date_to, include_zero, max_level)
            if Account.objects.filter(code=ledger_code).exists():
                _check_ledger(admin_a, ledger_code, date_from, date_to, page_size)
            raise _Rollback
    except _Rollback:
        pass


@PROPERTY_SETTINGS
@given(steps=_steps, period=st.tuples(_days, _days), page_size=st.integers(1, 4))
def test_journal_and_centralization_match_python_oracle(
    random_books, company_a, admin_a, steps, period, page_size
):
    """Libro diario (ambos órdenes, todas las páginas) y centralización (por mes y
    diario) frente al oráculo: mismos asientos, mismos totales, nada fuera del periodo."""
    acc, journals = random_books
    date_from, date_to = sorted(_day(d) for d in period)
    try:
        with transaction.atomic(), company_context(company_a):
            _play(admin_a, acc, journals, steps)
            facts = [f for f in _facts() if date_from <= f[3] <= date_to]
            debit = sum((f[6] for f in facts), ZERO)
            credit = sum((f[7] for f in facts), ZERO)
            assert debit == credit
            entries = JournalEntry.objects.filter(date__gte=date_from, date__lte=date_to)
            expected = {
                "date": [e.pk for e in entries.order_by("date", "registration_number")],
                # Orden de registro: ejercicio + número (la serie vuelve a 1 cada año, 0021).
                "registration": [
                    e.pk for e in entries.order_by("fiscal_year__start_date", "registration_number")
                ],
            }
            for order, ids in expected.items():
                seen = []
                page = 1
                while True:
                    report = reports.general_journal(
                        user=admin_a,
                        date_from=date_from,
                        date_to=date_to,
                        order=order,
                        page=page,
                        page_size=page_size,
                    )
                    assert report.page.count == len(ids)
                    assert (report.totals.debit, report.totals.credit) == (debit, credit)
                    seen += [e.id for e in report.entries]
                    if page >= report.page.num_pages:
                        break
                    page += 1
                assert seen == ids

            central = reports.monthly_centralization(
                user=admin_a, date_from=date_from, date_to=date_to
            )
            by_month = {}
            for f in facts:
                key = (f[3].year, f[3].month, f[5])
                d, c = by_month.get(key, (ZERO, ZERO))
                by_month[key] = (d + f[6], c + f[7])
            got = {
                (m.year, m.month, j.journal_id): (j.debit, j.credit)
                for m in central.months
                for j in m.journals
            }
            assert got == by_month
            months = [(m.year, m.month) for m in central.months]
            assert months == sorted(set(months))
            for m in central.months:
                assert m.totals.debit == m.totals.credit
            assert (central.totals.debit, central.totals.credit) == (debit, credit)
            raise _Rollback
    except _Rollback:
        pass


# --------------------------------------------------------------------- importes extremos


@pytest.mark.slow
def test_xaf_maximum_amounts_summed_over_many_lines_are_exact(company_a, admin_a, api):
    """4 asientos de 500 líneas con el importe máximo en XAF (999.999.999.999.999.999)
    y uno antes del periodo: ~10^21, muy por encima de NUMERIC(20, 2). Ni desbordamiento
    ni redondeo en el balance, el mayor (función de ventana), el diario ni la API."""
    assert company_a.base_currency == "XAF"
    with company_context(company_a):
        acc = make_chart(admin_a, [("5", "F"), ("571", "Caja"), ("6", "G"), ("601", "Compras")])

        def big(date):
            post(
                admin_a,
                [line(acc["601"], debit=XAF_MAX) for _ in range(250)]
                + [line(acc["571"], credit=XAF_MAX) for _ in range(250)],
                date=date,
            )

        big(datetime.date(2025, 12, 31))
        for day in (1, 2, 3, 4):
            big(datetime.date(2026, 1, day))
        period = {"date_from": datetime.date(2026, 1, 1), "date_to": datetime.date(2026, 1, 31)}
        _check_trial_balance(admin_a, **period)
        balance = reports.trial_balance(user=admin_a, **period)
        ledger = reports.general_ledger(
            user=admin_a, account_code="6", page_size=500, page=2, **period
        )
    per_entry = XAF_MAX * 250
    assert balance.totals.period_debit == per_entry * 4
    assert balance.totals.opening_debit == per_entry
    assert balance.totals.closing_credit == per_entry * 5
    assert ledger.lines[-1].balance == ledger.closing_balance == per_entry * 5
    assert ledger.lines[0].balance == per_entry * 3 + XAF_MAX

    data = _get(api, f"{BASE}/trial-balance/?date_from=2026-01-01&date_to=2026-01-31")
    assert data["totals"]["period_debit"] == f"{per_entry * 4}"
    assert data["totals"]["closing_credit"] == f"{per_entry * 5}"
    journal = _get(api, f"{BASE}/general-journal/?date_from=2026-01-01&date_to=2026-01-31")
    assert journal["totals"] == {"debit": f"{per_entry * 4}", "credit": f"{per_entry * 4}"}
    central = _get(api, f"{BASE}/centralization/?date_from=2026-01-01&date_to=2026-01-31")
    assert central["totals"]["credit"] == f"{per_entry * 4}"


def test_no_negative_zero_or_exponent_in_any_amount(company_a, admin_a, api):
    """Saldos que se anulan exactamente (reversión) y cuentas a cero: ningún importe sale
    como "-0" ni en notación científica ("0E-2")."""
    with company_context(company_a):
        acc = make_chart(admin_a, [("571", "Caja"), ("601", "Compras"), ("701", "Ventas")])
        entry = simple_entry(
            admin_a, acc["601"], acc["571"], amount="1000", date=datetime.date(2026, 1, 5)
        )
        reverse_entry(entry, date=datetime.date(2026, 1, 6), user=admin_a)
        simple_entry(admin_a, acc["571"], acc["701"], amount="1", date=datetime.date(2025, 6, 1))
        simple_entry(admin_a, acc["701"], acc["571"], amount="1", date=datetime.date(2026, 1, 7))
    q = "date_from=2026-01-01&date_to=2026-01-31"
    bodies = [
        api.get(f"{BASE}/trial-balance/?{q}&include_zero=true").content.decode(),
        api.get(f"{BASE}/general-journal/?{q}").content.decode(),
        api.get(f"{BASE}/centralization/?{q}").content.decode(),
        api.get(f"{BASE}/ledger/?{q}&account_code=571").content.decode(),
        api.get(f"{BASE}/ledger/?{q}&account_code=701").content.decode(),
    ]
    for body in bodies:
        # Ningún importe "-0" (las fechas sí contienen "-0", p. ej. "2026-01-31").
        assert '"-0"' not in body and '"-0.' not in body, body
        assert "E" not in body.replace("Empresa", ""), body


# --------------------------------------------------------------------------- jerarquía

PREFIX_TRAPS = [
    ("4", "Terceros"),
    ("40", "Proveedores"),
    ("401", "Proveedores"),
    ("4011", "Proveedor A"),
    ("409", "Anticipos"),
    ("41", "Clientes"),
    ("411", "Clientes"),
    ("6", "Gastos"),
    ("60", "Compras"),
    ("601", "Compras"),
    ("6011", "Compras A"),
    ("6019", "Compras Z"),
    ("602", "Otras compras"),
    ("61", "Transportes"),
    ("610", "Transportes"),
    ("6100", "Transporte A"),
    ("600", "Compras sin subcuenta"),
    ("7", "Ingresos"),
    ("70", "Ventas"),
]


@pytest.fixture
def traps(company_a, admin_a):
    with company_context(company_a):
        acc = make_chart(admin_a, PREFIX_TRAPS)
        amounts = {"4011": 1, "409": 2, "411": 4, "6011": 8, "6019": 16, "602": 32}
        amounts |= {"6100": 64, "600": 128, "70": 256}
        for code, amount in amounts.items():
            other = acc["411"] if code != "411" else acc["409"]
            post(
                admin_a,
                [line(acc[code], debit=D(amount)), line(other, credit=D(amount))],
                date=datetime.date(2026, 2, 1),
            )
    return acc


PERIOD = {"date_from": datetime.date(2026, 1, 1), "date_to": datetime.date(2026, 3, 31)}


def test_prefix_trap_subtrees_in_trial_balance(traps, company_a, admin_a):
    """60 ≠ 600 ≠ 601 ≠ 6011; 6 incluye 61 pero 60 no; 4 vs 40 vs 401 vs 41 vs 409.
    Cada fila coincide con el oráculo por prefijo (potencias de 2: un error de
    pertenencia cambia el importe de forma inequívoca)."""
    with company_context(company_a):
        report = _check_trial_balance(admin_a, **PERIOD)
    rows = {r.code: r.amounts.period_debit for r in report.rows}
    assert rows["60"] == 8 + 16 + 32 + 128
    assert rows["600"] == 128
    assert rows["601"] == 8 + 16
    assert rows["61"] == rows["610"] == 64
    assert rows["6"] == 8 + 16 + 32 + 128 + 64
    assert rows["40"] == 1 + 2
    assert rows["401"] == 1


@pytest.mark.parametrize(
    "code, members",
    [
        ("6", {"6011", "6019", "602", "6100", "600"}),
        ("60", {"6011", "6019", "602", "600"}),
        ("600", {"600"}),
        ("601", {"6011", "6019"}),
        ("61", {"6100"}),
        ("4", {"4011", "409", "411"}),
        ("40", {"4011", "409"}),
        ("401", {"4011"}),
        ("7", {"70"}),
        ("70", {"70"}),
    ],
)
def test_prefix_trap_subtrees_in_ledger(traps, company_a, admin_a, code, members):
    with company_context(company_a):
        report = reports.general_ledger(user=admin_a, account_code=code, page_size=500, **PERIOD)
        _check_ledger(admin_a, code, PERIOD["date_from"], PERIOD["date_to"], page_size=3)
    assert {ln.account_code for ln in report.lines} == members
    assert report.account.is_leaf == (code in {"600", "70"})


def test_service_never_lets_an_account_with_lines_become_a_grouping_account(
    traps, company_a, admin_a
):
    """Por la API/servicio, una cuenta con movimientos no admite subcuentas: el informe
    nunca ve líneas en una cuenta de agrupación creada así."""
    with company_context(company_a), pytest.raises(AccountingError, match="movimientos"):
        services.create_account(code="60111", name="Sub", user=admin_a)


def test_reports_stay_consistent_when_raw_sql_hangs_null_parent_child_under_account_with_lines(
    traps, company_a, admin_a
):
    """Por SQL directo con ``parent_id`` NULL la base acepta 60111 bajo 6011, que tiene
    líneas (el trigger solo mira ``parent_id``). Los informes, que usan el prefijo,
    tratan 6011 como agrupación (no hoja) que suma sus líneas y las de 60111, sin
    doble cómputo en los totales."""
    with company_context(company_a):
        child_id = raw_account(company_a.pk, "60111", parent_id=None)
        child = Account.objects.get(pk=child_id)
        simple_entry(admin_a, child, traps["411"], amount="1000", date=datetime.date(2026, 2, 2))
        report = _check_trial_balance(admin_a, **PERIOD)
        _check_ledger(admin_a, "6011", PERIOD["date_from"], PERIOD["date_to"], page_size=1)
        ledger = reports.general_ledger(user=admin_a, account_code="6011", **PERIOD)
    rows = {r.code: r for r in report.rows}
    assert rows["6011"].amounts.period_debit == 8 + 1000
    assert rows["6011"].is_leaf is False
    assert rows["60111"].depth == rows["6011"].depth + 1
    assert ledger.account.is_leaf is False
    assert {ln.account_code for ln in ledger.lines} == {"6011", "60111"}


def test_account_with_null_parent_is_still_grouped_by_code_prefix(traps, company_a, admin_a):
    """6015 insertada por SQL con ``parent_id`` NULL (su padre real sería 601)."""
    with company_context(company_a):
        orphan = Account.objects.get(pk=raw_account(company_a.pk, "6015", parent_id=None))
        simple_entry(admin_a, orphan, traps["411"], amount="512", date=datetime.date(2026, 3, 1))
        report = _check_trial_balance(admin_a, **PERIOD)
        ledger = reports.general_ledger(user=admin_a, account_code="601", **PERIOD)
    rows = {r.code: r for r in report.rows}
    assert rows["601"].amounts.period_debit == 8 + 16 + 512
    assert rows["6015"].depth == 4
    assert "6015" in {ln.account_code for ln in ledger.lines}


def test_max_level_edges(company_a, admin_a, api):
    """max_level=20 (código más largo posible) lo muestra todo; 19 oculta la cuenta de 20
    dígitos; un nivel sin cuentas (no hay de 1 dígito) deja filas vacías y totales
    intactos."""
    code20 = "6" + "0" * 18 + "1"
    with company_context(company_a):
        acc = make_chart(admin_a, [("57", "Caja"), ("60", "Compras"), (code20, "Larga")])
        simple_entry(admin_a, acc[code20], acc["57"], amount="77", date=datetime.date(2026, 2, 1))
        full = reports.trial_balance(user=admin_a, **PERIOD)
        at20 = reports.trial_balance(user=admin_a, max_level=20, **PERIOD)
        at19 = reports.trial_balance(user=admin_a, max_level=19, **PERIOD)
        at1 = reports.trial_balance(user=admin_a, max_level=1, include_zero=True, **PERIOD)
    assert reports.MAX_ACCOUNT_LEVEL == 20
    assert [r.code for r in at20.rows] == [r.code for r in full.rows] == ["57", "60", code20]
    assert [r.code for r in at19.rows] == ["57", "60"]
    assert at1.rows == []
    assert at1.totals == at19.totals == full.totals
    assert full.totals.period_debit == 77
    ledger = _get(
        api, f"{BASE}/ledger/?account_code={code20}&date_from=2026-01-01&date_to=2026-03-31"
    )
    assert ledger["count"] == 1
    for bad in ("-1", "1.5", "", "20.0001", "٢١"):
        _get(api, f"{BASE}/trial-balance/?max_level={bad}", status=400)


# --------------------------------------------------------------------------- fechas


@pytest.fixture
def calendar(company_a, admin_a):
    """Un asiento por fecha "difícil", con importes potencia de 2 para identificarlos.
    Las pruebas que lo usan piden ejercicios desde 1900 (función 4a: solo se contabiliza
    dentro de un ejercicio)."""
    dates = {
        datetime.date(1900, 1, 1): 1,
        datetime.date(2023, 12, 31): 2,
        datetime.date(2024, 1, 1): 4,
        datetime.date(2024, 2, 28): 8,
        datetime.date(2024, 2, 29): 16,
        datetime.date(2024, 3, 1): 32,
    }
    with company_context(company_a):
        acc = make_chart(admin_a, [("571", "Caja"), ("601", "Compras")])
        for date, amount in dates.items():
            simple_entry(admin_a, acc["601"], acc["571"], amount=str(amount), date=date)
    return dates


@pytest.mark.test_fiscal_years(first_year=1900)
def test_leap_day_single_day_period(calendar, company_a, admin_a):
    day = datetime.date(2024, 2, 29)
    with company_context(company_a):
        journal = reports.general_journal(user=admin_a, date_from=day, date_to=day)
        ledger = reports.general_ledger(
            user=admin_a, account_code="601", date_from=day, date_to=day
        )
        central = reports.monthly_centralization(user=admin_a, date_from=day, date_to=day)
        _check_trial_balance(admin_a, day, day)
    assert [e.date for e in journal.entries] == [day]
    assert journal.totals.debit == 16
    assert ledger.opening_balance == 1 + 2 + 4 + 8
    assert ledger.closing_balance == 1 + 2 + 4 + 8 + 16
    assert [(m.year, m.month, m.totals.debit) for m in central.months] == [(2024, 2, 16)]


@pytest.mark.test_fiscal_years(first_year=1900)
def test_year_boundary_splits_months_and_opening(calendar, company_a, admin_a):
    with company_context(company_a):
        central = reports.monthly_centralization(
            user=admin_a, date_from=datetime.date(2023, 12, 31), date_to=datetime.date(2024, 1, 1)
        )
        ledger = reports.general_ledger(
            user=admin_a, account_code="571", date_to=datetime.date(2024, 2, 29)
        )
    assert [(m.year, m.month, m.totals.debit) for m in central.months] == [
        (2023, 12, 2),
        (2024, 1, 4),
    ]
    # Sin date_from: 1 de enero del año de date_to (2024): lo anterior es saldo inicial.
    assert ledger.period.date_from == datetime.date(2024, 1, 1)
    assert ledger.opening_balance == -(1 + 2)
    assert [ln.credit for ln in ledger.lines] == [4, 8, 16]


@pytest.mark.test_fiscal_years(first_year=1900)
def test_very_old_and_very_wide_periods(calendar, api):
    data = _get(api, f"{BASE}/trial-balance/?date_from=0001-01-01&date_to=9999-12-31")
    assert data["totals"]["period_debit"] == "63"
    assert data["totals"]["opening_debit"] == "0"
    central = _get(api, f"{BASE}/centralization/?date_from=0001-01-01&date_to=9999-12-31")
    assert [(m["year"], m["month"]) for m in central["months"]] == [
        (1900, 1),
        (2023, 12),
        (2024, 1),
        (2024, 2),
        (2024, 3),
    ]
    # date_to en el futuro lejano sin date_from: 1 de enero de 9999, nada en el periodo.
    data = _get(api, f"{BASE}/trial-balance/?date_to=9999-12-31")
    assert data["date_from"] == "9999-01-01"
    assert data["totals"]["opening_debit"] == "63"
    assert data["totals"]["period_debit"] == "0"


# ----------------------------------------------------------------- parámetros de la URL


@pytest.mark.parametrize(
    "query",
    [
        "date_from=2026-01-01%00",
        "date_from=%00",
        "date_from=" + "9" * 5000,
        "date_from=-2026-01-01",
        "date_from=2026-01-01%2B01:00",
        "date_to=2026-02-29",
        "date_to=0000-01-01",
        "date_to=10000-01-01",
        "page=-1",
        "page=1000000001",
        "page=1%00",
        "page_size=-5",
        "page_size=1e2",
        "page=NaN",
        "page=Infinity",
        "page=&page=",
        "order=date%00",
        "order=DATE",
        "date_from%5B%5D=2026-01-01",
        "page[]=1",
    ],
)
def test_general_journal_rejects_malformed_query_strings_with_400(api, query):
    _get(api, f"{BASE}/general-journal/?{query}", status=400)


@pytest.mark.parametrize(
    "query",
    [
        "account_code=571%00",
        "account_code=" + "5" * 21,
        "account_code=" + "5" * 5000,
        "account_code=-571",
        "account_code=571%20OR%201=1",
        "account_code=5%25",
        "account_code=5_",
        "account=2147483648000000000000",
        "account=1%00",
        "account=-1",
        "include_zero=true",
        "account_code=571&page_size=0",
    ],
)
def test_ledger_rejects_malformed_query_strings_with_400(api, query):
    _get(api, f"{BASE}/ledger/?{query}", status=400)


@pytest.mark.parametrize(
    "query", ["include_zero", "include_zero=", "include_zero=TRUE", "max_level=%00"]
)
def test_trial_balance_rejects_malformed_query_strings_with_400(api, query):
    _get(api, f"{BASE}/trial-balance/?{query}", status=400)


def test_page_size_without_page_and_last_valid_page(company_a, admin_a, api):
    with company_context(company_a):
        acc = make_chart(admin_a, [("571", "Caja"), ("601", "Compras")])
        for day in range(1, 8):
            simple_entry(admin_a, acc["601"], acc["571"], date=datetime.date(2026, 1, day))
    q = "date_from=2026-01-01&date_to=2026-01-31"
    data = _get(api, f"{BASE}/general-journal/?{q}&page_size=3")
    assert (data["page"], data["num_pages"], len(data["results"])) == (1, 3, 3)
    assert len(_get(api, f"{BASE}/general-journal/?{q}&page_size=3&page=3")["results"]) == 1
    _get(api, f"{BASE}/general-journal/?{q}&page_size=3&page=4", status=404)
    _get(api, f"{BASE}/general-journal/?{q}&page=1000000000", status=404)
    _get(api, f"{BASE}/ledger/?{q}&account_code=571&page=1000000000", status=404)
    ledger = _get(api, f"{BASE}/ledger/?{q}&account_code=571&page_size=500")
    assert ledger["count"] == 7


def test_ledger_account_code_with_like_wildcards_finds_nothing(company_a, admin_a, api):
    """``%`` y ``_`` no son dígitos: rechazados antes de llegar a LIKE."""
    with company_context(company_a):
        make_chart(admin_a, [("571", "Caja")])
    for code in ("%", "_", "5%", "57_"):
        _get(api, f"{BASE}/ledger/?account_code={code.replace('%', '%25')}", status=400)


@pytest.mark.parametrize(
    "value",
    ["2026-W01-1", "20260101", "2026-1-1", "%D9%A2%D9%A0%D9%A2%D9%A6-01-01"],
)
def test_dates_other_than_yyyy_mm_dd_are_rejected(api, value):
    _get(api, f"{BASE}/trial-balance/?date_from={value}&date_to=2026-12-31", status=400)


@pytest.mark.parametrize("value", ["2.0", "%2B2", "%202%20", "%D9%A2"])
def test_integer_parameters_accept_only_ascii_digits(api, value):
    _get(api, f"{BASE}/general-journal/?page_size={value}", status=400)


# --------------------------------------------------------------------------- mayor


@pytest.mark.slow
def test_ledger_ties_same_date_and_same_entry_across_every_page_size(company_a, admin_a, api):
    """Muchos asientos el mismo día registrados fuera de orden de fecha, y la misma
    cuenta varias veces en un asiento: el orden es fecha, número de registro y línea, y
    el saldo acumulado de cada línea, en cualquier página, es la suma en Python."""
    with company_context(company_a):
        acc = make_chart(
            admin_a, [("5", "F"), ("571", "Caja"), ("521", "Banco"), ("6", "G"), ("601", "C")]
        )
        for i, day in enumerate([3, 1, 3, 2, 3, 1, 2, 3]):
            amount = D(10 * (i + 1))
            post(
                admin_a,
                [
                    line(acc["601"], debit=amount),
                    line(acc["571"], credit=amount - 1),
                    line(acc["571"], credit=D(1)),
                    line(acc["571"], debit=D(5)),
                    line(acc["521"], credit=D(5)),
                ],
                date=datetime.date(2026, 2, day),
            )
        simple_entry(
            admin_a, acc["571"], acc["601"], amount="1234", date=datetime.date(2026, 1, 15)
        )
        q = "date_from=2026-02-01&date_to=2026-02-28"
        for code in ("571", "5"):
            for page_size in (1, 2, 3, 7, 500):
                _check_ledger(
                    admin_a, code, datetime.date(2026, 2, 1), datetime.date(2026, 2, 28), page_size
                )
            first = _get(api, f"{BASE}/ledger/?{q}&account_code={code}&page_size=4")
            balances = []
            for page in range(1, first["num_pages"] + 1):
                data = _get(api, f"{BASE}/ledger/?{q}&account_code={code}&page_size=4&page={page}")
                balances += [D(r["balance"]) for r in data["results"]]
            running = D(first["opening_balance"])
            expected = []
            for f in sorted(
                (f for f in _facts() if f[2].startswith(code) and f[3].month == 2),
                key=lambda f: (f[3], f[4], f[1]),
            ):
                running += f[6] - f[7]
                expected.append(running)
            assert balances == expected
            assert balances[-1] == D(first["closing_balance"])


def test_ledger_same_code_in_both_companies_and_foreign_subaccounts(
    company_a, company_b, admin_a, admin_b, api
):
    """A tiene 601 (hoja); B tiene 601 y 6011. El mayor de 601 en A es hoja, solo con
    líneas de A; el id de 601 de B da 404 con la cabecera de A; y el balance de A no
    marca 601 como agrupación por la 6011 de B."""
    with company_context(company_a):
        acc_a = make_chart(admin_a, [("571", "Caja"), ("601", "Compras A")])
        simple_entry(
            admin_a, acc_a["601"], acc_a["571"], amount="10", date=datetime.date(2026, 2, 1)
        )
    with company_context(company_b):
        acc_b = make_chart(admin_b, [("571", "Caja"), ("601", "Compras B"), ("6011", "Sub B")])
        simple_entry(
            admin_b, acc_b["6011"], acc_b["571"], amount="99", date=datetime.date(2026, 2, 1)
        )
    q = "date_from=2026-01-01&date_to=2026-03-31"
    data = _get(api, f"{BASE}/ledger/?{q}&account_code=601")
    assert data["account"]["id"] == acc_a["601"].pk
    assert data["account"]["is_leaf"] is True
    assert data["totals"] == {"debit": "10", "credit": "0"}
    _get(api, f"{BASE}/ledger/?{q}&account={acc_b['601'].pk}", status=404)
    _get(api, f"{BASE}/ledger/?{q}&account={acc_b['6011'].pk}", status=404)
    _get(api, f"{BASE}/ledger/?{q}&account_code=6011", status=404)
    rows = _get(api, f"{BASE}/trial-balance/?{q}&include_zero=true")["rows"]
    assert {r["code"]: r["is_leaf"] for r in rows} == {"571": True, "601": True}


# ------------------------------------------------------------------------- aislamiento


@pytest.fixture
def two_company_user(company_a, company_b, admin_a, admin_b):
    """admin_a también es miembro (visor) de B; B tiene muchos más datos."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.VIEWER)
    with company_context(company_a):
        acc = make_chart(admin_a, [("571", "Caja A"), ("601", "Compras A")])
        simple_entry(admin_a, acc["601"], acc["571"], amount="3", date=datetime.date(2026, 2, 1))
    with company_context(company_b):
        acc = make_chart(
            admin_b, [("5", "F B"), ("571", "Caja B"), ("601", "Compras B"), ("7", "I B")]
        )
        journal = services.create_journal(code="ZZB", name="Diario B", user=admin_b)
        for day in range(1, 6):
            simple_entry(
                admin_b,
                acc["601"],
                acc["571"],
                amount="555",
                date=datetime.date(2026, 2, day),
                journal=journal,
            )
    return admin_a


REPORT_URLS = {
    "general-journal": f"{BASE}/general-journal/?date_from=2026-01-01&date_to=2026-03-31",
    "centralization": f"{BASE}/centralization/?date_from=2026-01-01&date_to=2026-03-31",
    "ledger": f"{BASE}/ledger/?date_from=2026-01-01&date_to=2026-03-31&account_code=571",
    "trial-balance": f"{BASE}/trial-balance/?date_from=2026-01-01&date_to=2026-03-31"
    "&include_zero=true",
}


def test_user_in_two_companies_sees_only_the_header_company(
    two_company_user, company_a, company_b, client_for
):
    client_a = _client(client_for, two_company_user, company_a)
    client_b = _client(client_for, two_company_user, company_b)
    a = {name: _get(client_a, url) for name, url in REPORT_URLS.items()}
    b = {name: _get(client_b, url) for name, url in REPORT_URLS.items()}
    assert a["general-journal"]["count"] == 1 and b["general-journal"]["count"] == 5
    assert a["general-journal"]["totals"]["debit"] == "3"
    assert [j["journal_code"] for j in a["centralization"]["journals"]] == ["OD"]
    assert [j["journal_code"] for j in b["centralization"]["journals"]] == ["ZZB"]
    assert a["ledger"]["count"] == 1 and a["ledger"]["closing_balance"] == "-3"
    assert [r["code"] for r in a["trial-balance"]["rows"]] == ["571", "601"]
    assert a["trial-balance"]["totals"]["period_debit"] == "3"
    for name in REPORT_URLS:
        # Los importes son cadenas. Un identificador numérico (p. ej. 1555)
        # no indica que se haya filtrado el importe de la otra empresa.
        body = json.dumps(a[name])
        assert '"555"' not in body and '"-555"' not in body, name
        assert "B" not in body.replace("BAN", ""), name


@pytest.mark.parametrize("report", list(REPORT_URLS))
def test_inactive_membership_is_refused_on_every_report(
    two_company_user, company_b, client_for, report
):
    Membership.objects.filter(user=two_company_user, company=company_b).update(is_active=False)
    response = _client(client_for, two_company_user, company_b).get(REPORT_URLS[report])
    assert response.status_code == 403


@pytest.mark.parametrize("report", list(REPORT_URLS))
def test_inactive_company_is_refused(two_company_user, company_b, client_for, report):
    # RLS de core_company: solo se modifica la empresa activa.
    with company_context(company_b):
        assert Company.all_objects.filter(pk=company_b.pk).update(is_active=False) == 1
    response = _client(client_for, two_company_user, company_b).get(REPORT_URLS[report])
    assert response.status_code == 403


@pytest.mark.parametrize(
    "host",
    [
        "abc.erp.test",
        "0.erp.test",
        "-1.erp.test",
        "99999999999999999999999.erp.test",
        "erp.test",
        "testserver",
        "a.empresa-a.erp.test",
        "empresa-a.erp.test.",
    ],
)
def test_malformed_or_unknown_company_host_never_returns_data(admin_a, company_a, client_for, host):
    client = client_for(admin_a)
    response = client.get(REPORT_URLS["trial-balance"], HTTP_HOST=host)
    assert response.status_code in (400, 401, 403), response.content


# ------------------------------------------------------------------------- rendimiento


@pytest.fixture
def big_books(company_a, admin_a):
    """~6.000 líneas: 10 asientos de 500 líneas y 500 asientos de 2 líneas, en 3 diarios,
    20 cuentas y 2 años."""
    with company_context(company_a):
        chart = [("5", "F"), ("571", "Caja"), ("6", "G"), ("60", "C"), ("601", "C")]
        chart += [(f"601{i}", f"C{i}") for i in range(10)]
        chart += [("7", "I"), ("70", "V"), ("701", "V")] + [(f"701{i}", f"V{i}") for i in range(5)]
        acc = make_chart(admin_a, chart)
        journals = [
            od_journal(),
            services.create_journal(code="VEN", name="V", user=admin_a),
            services.create_journal(code="BAN", name="B", user=admin_a),
        ]
        for n in range(10):
            post(
                admin_a,
                [line(acc[f"601{i % 10}"], debit=D(i + 1)) for i in range(250)]
                + [line(acc[f"701{i % 5}"], credit=D(i + 1)) for i in range(250)],
                date=datetime.date(2025 + n % 2, 1 + n, 15),
                journal=journals[n % 3],
            )
        for n in range(500):
            simple_entry(
                admin_a,
                acc[f"601{n % 10}"],
                acc["571"],
                amount=str(n + 1),
                date=datetime.date(2025 + n % 2, 1 + n % 11, 1 + n % 28),  # nunca futura
                journal=journals[n % 3],
            )
    return acc


WIDE = "date_from=2025-01-01&date_to=2026-12-31"
MAX_REPORT_QUERIES = 20
PERF_URLS = {
    "general-journal": f"{BASE}/general-journal/?{WIDE}&page_size=100",
    "general-journal-last": f"{BASE}/general-journal/?{WIDE}&page_size=100&page=6",
    "centralization": f"{BASE}/centralization/?{WIDE}",
    "ledger-6": f"{BASE}/ledger/?{WIDE}&account_code=6&page_size=500",
    "ledger-6-last": f"{BASE}/ledger/?{WIDE}&account_code=6&page_size=500&page=6",
    "trial-balance": f"{BASE}/trial-balance/?date_from=2026-01-01&date_to=2026-12-31"
    "&include_zero=true",
}


@pytest.mark.slow
@pytest.mark.exclusive  # mide tiempos: sin otras pruebas en paralelo (tests/conftest.py)
def test_reports_over_thousands_of_lines_are_fast_with_constant_queries(big_books, api, company_a):
    """Tiempos y número de consultas con ~6.000 líneas; los tiempos se imprimen (``-s``).

    Lo que se exige de verdad es que el número de consultas no crezca con los datos ni
    con la página. El umbral de tiempo (10 s, por debajo de REPORT_STATEMENT_TIMEOUT)
    solo detecta degradaciones graves: con la batería completa en marcha la máquina va
    cargada (el mayor pasó de 0,9 s sola a 2,4 s)."""
    with company_context(company_a):
        assert JournalEntryLine.objects.count() >= 6000
    timings = {}
    for name, url in PERF_URLS.items():
        api.get(url)  # calentamiento
        with CaptureQueriesContext(connection) as ctx:
            start = time.perf_counter()
            response = api.get(url)
            timings[name] = time.perf_counter() - start
        assert response.status_code == 200, (name, response.content)
        timings[name] = (round(timings[name] * 1000), len(ctx.captured_queries))
    print("\nTiempos de los informes (ms, consultas):", timings)
    for name, (ms, queries) in timings.items():
        assert ms < 10_000, (name, ms)
        # Incluye autenticación, membresía, límite de frecuencia (lectura y escritura del
        # contador en la caché), SET LOCAL statement_timeout y contexto de empresa.
        assert queries <= MAX_REPORT_QUERIES, (name, queries)
    assert timings["general-journal"][1] == timings["general-journal-last"][1]
    assert timings["ledger-6"][1] == timings["ledger-6-last"][1]
