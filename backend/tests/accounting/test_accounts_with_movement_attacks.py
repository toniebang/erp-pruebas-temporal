"""Pruebas de ataque de ``accounts_with_movement`` del balance de comprobación (KPI de la
pantalla, commit 1cfdfae). Complementan ``test_reports_api.py`` (que ya comprueba que
iguala las hojas de la vista por defecto, que no cambia con ``include_zero`` ni con
``max_level`` 1 y 2 y que es 0 en una empresa vacía).

- Valor exacto con los datos de referencia (cuentas con storno incluidas).
- Todas las combinaciones de ``max_level`` e ``include_zero``.
- Aislamiento: no cuenta cuentas ni movimientos de otra empresa (servicio y API).
- Storno: cuenta una cuenta cuyos movimientos se anulan dentro del periodo; no la cuenta
  si todo quedó antes del periodo y suma cero; sí si solo el storno cae en el periodo.
- Bordes: movimientos solo después de ``date_to``, plan sin asientos con
  ``include_zero``, periodo anterior a todo.
"""

import datetime

import pytest

from apps.accounting import reports
from apps.core.models import Role
from apps.core.tenancy import company_context

from .helpers import line, post, reverse_entry
from .report_data import DATE_FROM, DATE_TO, EXPECTED_LEAVES, build_books, make_chart

pytestmark = pytest.mark.django_db

URL = "/api/accounting/reports/trial-balance/"
PERIOD = f"date_from={DATE_FROM}&date_to={DATE_TO}"


def _count(user, company, **kwargs):
    with company_context(company):
        return reports.trial_balance(user=user, **kwargs).accounts_with_movement


def _period(**extra):
    return {"date_from": DATE_FROM, "date_to": DATE_TO, **extra}


# ------------------------------------------------------------------ valor exacto


def test_exact_value_counts_posting_accounts_including_fully_reversed(company_a, admin_a):
    """6012 y 6013 quedan a cero por un storno dentro del periodo y se cuentan; 6014 y 8
    no tienen nada; las de agrupación (5, 52, 6, 60, ...) no cuentan."""
    build_books(company_a, admin_a)
    assert _count(admin_a, company_a, **_period()) == len(EXPECTED_LEAVES) == 6


@pytest.mark.parametrize("include_zero", [False, True])
@pytest.mark.parametrize("max_level", [None, 1, 2, 3, 4, 20])
def test_independent_of_max_level_and_include_zero(company_a, admin_a, include_zero, max_level):
    build_books(company_a, admin_a)
    value = _count(admin_a, company_a, **_period(include_zero=include_zero, max_level=max_level))
    assert value == 6


# ------------------------------------------------------------------ aislamiento


def test_other_company_books_do_not_change_the_count(company_a, company_b, admin_a, admin_b):
    build_books(company_a, admin_a)
    before = _count(admin_a, company_a, **_period())
    build_books(company_b, admin_b)
    with company_context(company_b):
        accounts = make_chart(admin_b, [("9", "Extra"), ("91", "Extra 1"), ("92", "Extra 2")])
        post(
            admin_b,
            [line(accounts["91"], debit="1"), line(accounts["92"], credit="1")],
            date=datetime.date(2026, 2, 1),
        )
    assert _count(admin_a, company_a, **_period()) == before == 6
    assert _count(admin_b, company_b, **_period()) == 8


def test_empty_company_sees_zero_while_other_company_has_books(
    company_a, company_b, admin_a, admin_b
):
    build_books(company_b, admin_b)
    assert _count(admin_a, company_a, **_period()) == 0
    assert _count(admin_a, company_a, **_period(include_zero=True)) == 0


def test_api_isolation_and_every_role_gets_the_same_count(
    company_a, company_b, admin_a, admin_b, user_with_role, client_for
):
    build_books(company_a, admin_a)
    build_books(company_b, admin_b)
    with company_context(company_b):
        accounts = make_chart(admin_b, [("9", "Extra"), ("91", "Extra 1"), ("92", "Extra 2")])
        post(
            admin_b,
            [line(accounts["91"], debit="1"), line(accounts["92"], credit="1")],
            date=datetime.date(2026, 2, 1),
        )
    for user in (admin_a, user_with_role(Role.ACCOUNTANT), user_with_role(Role.VIEWER)):
        response = client_for(user, company_a).get(f"{URL}?{PERIOD}")
        assert response.status_code == 200
        assert response.json()["accounts_with_movement"] == 6
    response = client_for(admin_b, company_b).get(f"{URL}?{PERIOD}")
    assert response.json()["accounts_with_movement"] == 8
    # Un usuario de B que apunta al Host de A no recibe el informe de A.
    assert client_for(admin_b, company_a).get(f"{URL}?{PERIOD}").status_code == 403


def test_api_count_is_a_json_integer(company_a, admin_a, client_for):
    build_books(company_a, admin_a)
    data = client_for(admin_a, company_a).get(f"{URL}?{PERIOD}").json()
    assert type(data["accounts_with_movement"]) is int


# ----------------------------------------------------------------------- storno


@pytest.fixture
def stornoed(company_a, admin_a, ledger_a):
    """601 D 1000 / 571 C 1000 el 10-02 y su storno el 20-02 (mismo ejercicio)."""
    with company_context(company_a):
        entry = post(
            admin_a,
            [line(ledger_a["601"], debit="1000"), line(ledger_a["571"], credit="1000")],
            date=datetime.date(2026, 2, 10),
        )
        reverse_entry(entry, date=datetime.date(2026, 2, 20), user=admin_a)
    return ledger_a


@pytest.mark.parametrize(
    ("date_from", "date_to", "expected"),
    [
        # Original y storno dentro: saldo cero, pero hay movimientos -> se cuentan.
        (datetime.date(2026, 2, 1), datetime.date(2026, 2, 28), 2),
        # Solo el storno dentro: saldo inicial 1000 -> se cuentan.
        (datetime.date(2026, 2, 15), datetime.date(2026, 2, 28), 2),
        # Solo el original dentro.
        (datetime.date(2026, 2, 1), datetime.date(2026, 2, 15), 2),
        # Todo antes del periodo y suma cero: sin saldo inicial ni movimientos.
        (datetime.date(2026, 3, 1), datetime.date(2026, 3, 31), 0),
        # Todo después del periodo.
        (datetime.date(2026, 1, 1), datetime.date(2026, 2, 9), 0),
        # Periodo de un solo día: el del storno.
        (datetime.date(2026, 2, 20), datetime.date(2026, 2, 20), 2),
        # Periodo de un solo día sin nada, entre los dos.
        (datetime.date(2026, 2, 12), datetime.date(2026, 2, 12), 2),
    ],
)
def test_storno_cases(company_a, admin_a, stornoed, date_from, date_to, expected):
    report_kwargs = {"date_from": date_from, "date_to": date_to}
    assert _count(admin_a, company_a, **report_kwargs) == expected
    assert _count(admin_a, company_a, include_zero=True, **report_kwargs) == expected


def test_storno_period_totals_are_zero_but_accounts_are_counted(company_a, admin_a, stornoed):
    with company_context(company_a):
        report = reports.trial_balance(
            user=admin_a, date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 2, 28)
        )
    assert report.accounts_with_movement == 2
    assert report.totals.closing_debit == report.totals.closing_credit == 0


# ------------------------------------------------------------------------- bordes


def test_chart_without_entries_counts_zero_even_with_include_zero(company_a, admin_a):
    with company_context(company_a):
        make_chart(admin_a)
        report = reports.trial_balance(user=admin_a, include_zero=True, **_period())
    assert report.rows  # el plan se ve
    assert report.accounts_with_movement == 0


def test_period_before_all_entries_counts_zero(company_a, admin_a):
    build_books(company_a, admin_a)
    assert (
        _count(
            admin_a,
            company_a,
            date_from=datetime.date(2025, 1, 1),
            date_to=datetime.date(2025, 1, 31),
        )
        == 0
    )


def test_after_period_only_entry_is_not_counted_but_opening_is(company_a, admin_a):
    """Abril: E7 (6011/571) dentro; 521, 571, 6011 y 701 con saldo inicial; 6012 y 6013
    a cero."""
    build_books(company_a, admin_a)
    assert (
        _count(
            admin_a,
            company_a,
            date_from=datetime.date(2026, 4, 1),
            date_to=datetime.date(2026, 4, 30),
        )
        == 4
    )
