"""Pruebas de ataque de las cifras del dashboard de Inicio (función C, docs/dashboard.md §4
y §7.3). Complementa ``test_dashboard.py``.

- Propiedades (hypothesis): para cualquier conjunto de asientos válidos (con stornos, en
  el ejercicio en curso y en el anterior, importes enormes, céntimos en EUR, primer
  ejercicio de 18 meses) los KPI cuadran con el balance de comprobación y con un modelo
  independiente calculado en Python, resultado = productos − cargas + clase 8, la serie
  mensual suma los KPI 2 y 3 y los grupos más «Resto» suman las cargas, todo en Decimal
  exacto.
- Gastos por naturaleza: nunca un grupo de un dígito (cuenta «6»), y un grupo sin su
  cuenta de agrupación de 2 dígitos sale con nombre vacío (revisión de contador-revisor).
- Casos límite: sin movimientos, importes cero, negativos y muy grandes, periodo cerrado.
- Aislamiento entre empresas y permisos (403 sin tocar las cifras, revocación inmediata).

Cada ejemplo de hypothesis se ejecuta en un savepoint que se deshace al terminar.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounting import reports, services
from apps.accounting.dashboard import EXPENSE_GROUPS_SHOWN, build_dashboard
from apps.accounting.models import AccountingPeriod, FiscalYear
from apps.core.models import Membership, Role
from apps.core.tenancy import company_context

from .helpers import line, malabo_today, post, reverse_entry
from .test_dashboard import CODES, TREASURY, URL, entry, get, kpi, make_accounts

pytestmark = pytest.mark.django_db

D = Decimal
M = 1_000_000

PROPERTY_SETTINGS = settings(
    max_examples=40,
    deadline=None,
    database=None,  # sin carpeta .hypothesis en el repositorio
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)

ALL_CODES = sorted(CODES)
# Importes en unidades mínimas (XAF: francos; EUR: céntimos). Hasta 10^15 por línea: con
# varias líneas y asientos las sumas superan con mucho el rango de float (2^53).
units = st.one_of(
    st.integers(min_value=1, max_value=999),
    st.integers(min_value=1, max_value=10**15),
)
side = st.lists(st.tuples(st.sampled_from(ALL_CODES), units), min_size=1, max_size=3)
# (debe, haber, cuándo, revertir): «cuándo» elige la fecha dentro del rango del caso.
entries_strategy = st.lists(
    st.tuples(side, side, st.integers(min_value=0, max_value=10**6), st.booleans()),
    min_size=0,
    max_size=6,
)


class _Rollback(Exception):
    pass


def _rolled_back(company, fn):
    try:
        with transaction.atomic(), company_context(company):
            fn()
            raise _Rollback
    except _Rollback:
        pass


def _balanced(debits, credits):
    """Completa con una línea en 5211 la diferencia para que Σ Debe = Σ Haber."""
    debits, credits = list(debits), list(credits)
    diff = sum(a for _, a in debits) - sum(a for _, a in credits)
    if diff > 0:
        credits.append(("5211", diff))
    elif diff < 0:
        debits.append(("5211", -diff))
    return debits, credits


def _amount(units_, decimals):
    return D(units_).scaleb(-decimals)


def _post_case(user, accounts, case, dates, decimals):
    """Contabiliza el caso y devuelve el modelo independiente: lista de
    (código, fecha, Debe − Haber) de cada línea (también las de los stornos)."""
    model = []
    for debits, credits, when, reverse in case:
        debits, credits = _balanced(debits, credits)
        date = dates[when % len(dates)]
        lines = [line(accounts[c], debit=_amount(a, decimals)) for c, a in debits] + [
            line(accounts[c], credit=_amount(a, decimals)) for c, a in credits
        ]
        posted = post(user, lines, date=date)
        model += [(c, date, _amount(a, decimals)) for c, a in debits]
        model += [(c, date, -_amount(a, decimals)) for c, a in credits]
        if reverse:
            # El storno va en el mismo ejercicio que el original (hoy o su último día).
            year_end = FiscalYear.objects.get(pk=posted.fiscal_year_id).end_date
            storno_date = min(year_end, malabo_today())
            reverse_entry(posted, date=storno_date, user=user)
            model += [(c, storno_date, -_amount(a, decimals)) for c, a in debits]
            model += [(c, storno_date, _amount(a, decimals)) for c, a in credits]
    return model


def _expected(model, start, today):
    """KPI calculados a mano sobre las líneas generadas (sin el código del dashboard)."""

    def s(*prefixes, in_year):
        return sum(
            (
                net
                for code, date, net in model
                if code.startswith(prefixes) and date <= today and (not in_year or date >= start)
            ),
            D(0),
        )

    return {
        "revenue": -s("7", in_year=True),
        "expenses": s("6", in_year=True),
        "class_8_net": -s("8", in_year=True),
        "result": -s("6", "7", "8", in_year=True),
        "receivables": s("41", in_year=False) - s("419", in_year=False),
        "customer_advances": -s("419", in_year=False),
        "payables": -(s("40", in_year=False) - s("409", in_year=False)),
        "supplier_advances": s("409", in_year=False),
        "treasury": s(*TREASURY, in_year=False),
        "treasury_credits": -s("56", in_year=False),
    }


def _check_invariants(user, model, *, decimals):
    """Todas las invariantes de docs/dashboard.md §4 y §7.3 sobre el dashboard real."""
    data = build_dashboard(user=user)
    year = data.fiscal_year
    k = data.kpis
    today = data.today
    expected = _expected(model, year.start_date, today)

    # 1. Modelo independiente.
    for key, value in expected.items():
        assert getattr(k, key) == value, key
    assert k.net_treasury == k.treasury - k.treasury_credits

    # 2. Resultado = productos − cargas + neto de la clase 8.
    assert k.result == k.revenue - k.expenses + k.class_8_net

    # 3. Cuadre con el balance de comprobación (netear cada fila antes de combinar).
    balance = reports.trial_balance(user=user, date_from=year.start_date, date_to=today)
    leaves = [r for r in balance.rows if r.is_leaf]

    def closing(*prefixes):
        return sum(
            (
                r.amounts.closing_debit - r.amounts.closing_credit
                for r in leaves
                if r.code.startswith(prefixes)
            ),
            D(0),
        )

    def period(*prefixes):
        return sum(
            (
                r.amounts.period_debit - r.amounts.period_credit
                for r in leaves
                if r.code.startswith(prefixes)
            ),
            D(0),
        )

    assert k.receivables == closing("41") - closing("419")
    assert k.payables == -(closing("40") - closing("409"))
    assert k.treasury == closing(*TREASURY)
    assert k.treasury_credits == -closing("56")
    assert k.result == -period("6", "7", "8")
    assert k.revenue == -period("7")
    assert k.expenses == period("6")
    assert data.snapshot.last_posting_number == balance.snapshot.last_posting_number

    # 4. Serie mensual: todos los meses del ejercicio, futuros a cero, suma = KPI 2 y 3.
    assert data.monthly[0].month == year.start_date.replace(day=1)
    assert data.monthly[-1].month == year.end_date.replace(day=1)
    assert sum((m.revenue for m in data.monthly), D(0)) == k.revenue
    assert sum((m.expenses for m in data.monthly), D(0)) == k.expenses
    by_month = defaultdict(lambda: [D(0), D(0)])
    for code, date, net in model:
        if year.start_date <= date <= today:
            if code.startswith("7"):
                by_month[date.replace(day=1)][0] -= net
            elif code.startswith("6"):
                by_month[date.replace(day=1)][1] += net
    for m in data.monthly:
        assert m.future is (m.month > today.replace(day=1))
        assert [m.revenue, m.expenses] == by_month.get(m.month, [D(0), D(0)])

    # 5. Gastos por naturaleza: grupos de 2 dígitos, ordenados, «Resto» cuadra.
    groups = data.expense_groups
    assert len(groups) <= EXPENSE_GROUPS_SHOWN
    assert all(len(g.code) == 2 and g.code.startswith("6") for g in groups)
    assert [g.amount for g in groups] == sorted((g.amount for g in groups), reverse=True)
    total = sum((g.amount for g in groups), D(0)) + (data.expense_others or D(0))
    assert total == k.expenses
    assert (data.expense_others is None) == (data.expense_others_count == 0)

    # 6. Decimal exacto con la escala de la base; el texto, con los decimales de la moneda.
    for value in [*vars(k).values(), *(m.revenue for m in data.monthly)]:
        assert isinstance(value, Decimal)
        assert value.as_tuple().exponent == -2
        text = reports.format_amount(value, data.currency)
        assert "E" not in text and "e" not in text
        assert D(text) == value
        assert len(text.partition(".")[2]) == decimals


@pytest.fixture
def acc_a(company_a, admin_a):
    return make_accounts(company_a, admin_a)


@PROPERTY_SETTINGS
@given(case=entries_strategy)
def test_property_xaf_kpis_always_match_trial_balance_and_model(company_a, admin_a, acc_a, case):
    def check():
        today = malabo_today()
        dates = [
            today,
            today.replace(month=1, day=1),
            datetime.date(today.year - 1, 6, 15),
            datetime.date(today.year - 1, 12, 31),
        ]
        model = _post_case(admin_a, acc_a, case, dates, 0)
        _check_invariants(admin_a, model, decimals=0)

    _rolled_back(company_a, check)


@pytest.fixture
def acc_eur(company_eur, admin_a):
    Membership.objects.get_or_create(
        user=admin_a, company=company_eur, defaults={"role": Role.ADMIN}
    )
    return make_accounts(company_eur, admin_a)


@PROPERTY_SETTINGS
@given(case=entries_strategy)
def test_property_eur_cents_are_exact(company_eur, admin_a, acc_eur, case):
    def check():
        today = malabo_today()
        dates = [today, datetime.date(today.year - 1, 3, 1)]
        model = _post_case(admin_a, acc_eur, case, dates, 2)
        _check_invariants(admin_a, model, decimals=2)

    _rolled_back(company_eur, check)


@pytest.mark.no_fiscal_years
@PROPERTY_SETTINGS
@given(case=entries_strategy)
def test_property_first_fiscal_year_of_18_months(company_a, admin_a, acc_a, case):
    today_ = _today(company_a)
    start = datetime.date(today_.year - 1, 7, 1)
    with company_context(company_a):
        if not FiscalYear.objects.exists():
            services.create_fiscal_year(
                start_date=start, end_date=datetime.date(today_.year, 12, 31), user=admin_a
            )

    def check():
        today = malabo_today()
        span = (today - start).days
        dates = [start + datetime.timedelta(days=d) for d in range(0, span + 1, 17)] + [today]
        model = _post_case(admin_a, acc_a, case, dates, 0)
        data = build_dashboard(user=admin_a)
        assert data.fiscal_year.start_date == start
        assert len(data.monthly) == 18
        _check_invariants(admin_a, model, decimals=0)

    _rolled_back(company_a, check)


def _today(company):
    with company_context(company):
        return malabo_today()


# ---------------------------------------------------------- gastos por naturaleza


@pytest.fixture
def bank_only(company_a, admin_a):
    with company_context(company_a):
        return services.create_account(code="5211", name="Banco", user=admin_a)


def test_one_digit_account_never_produces_a_one_digit_group(
    client_for, company_a, admin_a, bank_only
):
    """Revisión de contador-revisor: movimientos en una cuenta «6» (un dígito) no pueden
    dar un grupo «6». Es posible: un plan sin la clase 6 desarrollada (la cuenta «6» con
    movimientos ya no admite subcuentas, así que es la única de la clase). Sus cargas van
    al «Resto» y el total sigue cuadrando con el KPI 3."""
    today = _today(company_a)
    with company_context(company_a):
        six = services.create_account(code="6", name="Cargas (clase)", user=admin_a)
    entry(company_a, admin_a, six, bank_only, 4 * M, today)
    original = entry(company_a, admin_a, six, bank_only, 1 * M, today)
    with company_context(company_a):
        reverse_entry(original, date=today, user=admin_a)
    body = get(client_for(admin_a, company_a))
    block = body["expenses_by_nature"]
    assert block["groups"] == []
    assert block["others"] == "4000000"
    assert block["others_count"] == 1
    assert block["total"] == body["kpis"]["expenses"]["amount"] == "4000000"


def test_group_without_two_digit_account_has_empty_name(client_for, company_a, admin_a, acc_a):
    """Revisión de contador-revisor: si falta la cuenta de agrupación «66», la barra
    sale con nombre vacío (la interfaz pone «Sin nombre»), sin fallar."""
    today = _today(company_a)
    with company_context(company_a):
        services.create_account(code="60", name="Compras", user=admin_a)
    entry(company_a, admin_a, acc_a["6011"], acc_a["5211"], 3 * M, today)
    entry(company_a, admin_a, acc_a["6611"], acc_a["5211"], 1 * M, today)
    body = get(client_for(admin_a, company_a))
    assert body["expenses_by_nature"]["groups"] == [
        {"code": "60", "name": "Compras", "amount": "3000000"},
        {"code": "66", "name": "", "amount": "1000000"},
    ]


def test_group_name_does_not_leak_from_another_company(
    client_for, company_a, company_b, admin_a, admin_b, acc_a
):
    with company_context(company_b):
        services.create_account(code="60", name="Nombre secreto de B", user=admin_b)
    entry(company_a, admin_a, acc_a["6011"], acc_a["5211"], 1 * M, _today(company_a))
    response = client_for(admin_a, company_a).get(URL)
    assert response.json()["expenses_by_nature"]["groups"][0]["name"] == ""
    assert b"secreto" not in response.content


# --------------------------------------------------------------------- casos límite


def test_without_movements_everything_is_zero(client_for, company_a, admin_a, acc_a):
    body = get(client_for(admin_a, company_a))
    for key, value in body["kpis"].items():
        assert value["amount"] == "0", key
    assert body["kpis"]["result"]["class_8_net"] == "0"
    assert all(m["revenue"] == "0" and m["expenses"] == "0" for m in body["monthly"])
    assert body["expenses_by_nature"] == {
        "groups": [],
        "others": None,
        "others_count": 0,
        "total": "0",
    }
    assert body["latest_entries"] == []


def test_negative_expenses_and_negative_zero_are_well_formed(client_for, company_a, admin_a, acc_a):
    """Cargas negativas (abono a la clase 6) y un neto que se anula: nunca «-0»."""
    today = _today(company_a)
    entry(company_a, admin_a, acc_a["5211"], acc_a["6011"], 5 * M, today)
    entry(company_a, admin_a, acc_a["4111"], acc_a["7011"], 1, today)
    entry(company_a, admin_a, acc_a["7011"], acc_a["4111"], 1, today)
    response = client_for(admin_a, company_a).get(URL)
    body = response.json()
    assert kpi(body, "expenses") == -5 * M
    assert kpi(body, "result") == 5 * M
    assert body["kpis"]["revenue"]["amount"] == "0"
    assert body["kpis"]["receivables"]["amount"] == "0"
    assert b'"-0"' not in response.content
    assert body["expenses_by_nature"]["groups"] == [
        {"code": "60", "name": "", "amount": "-5000000"}
    ]


def test_very_large_amounts_are_exact(client_for, company_a, admin_a, acc_a):
    """Importes cerca del máximo por línea (10^18 − 1 XAF) repetidos: la suma supera
    float y NUMERIC(20, 2) por línea, pero se calcula y envía exacta."""
    today = _today(company_a)
    big = 10**18 - 1
    for _ in range(3):
        entry(company_a, admin_a, acc_a["5211"], acc_a["7011"], big, today)
    entry(company_a, admin_a, acc_a["6011"], acc_a["5211"], 1, today)
    body = get(client_for(admin_a, company_a))
    assert body["kpis"]["revenue"]["amount"] == str(3 * big)
    assert body["kpis"]["result"]["amount"] == str(3 * big - 1)
    assert body["kpis"]["treasury"]["amount"] == str(3 * big - 1)
    assert sum(D(m["revenue"]) for m in body["monthly"]) == 3 * big


@pytest.mark.no_fiscal_years
def test_entries_in_a_closed_period_still_count(client_for, company_a, admin_a, acc_a):
    today = _today(company_a)
    with company_context(company_a):
        services.create_fiscal_year(
            start_date=datetime.date(today.year, 1, 1),
            end_date=datetime.date(today.year, 12, 31),
            user=admin_a,
        )
    january = datetime.date(today.year, 1, 15)
    entry(company_a, admin_a, acc_a["5211"], acc_a["7011"], 2 * M, january)
    with company_context(company_a):
        period = AccountingPeriod.objects.get(start_date=january.replace(day=1))
        services.close_period(period, user=admin_a)
    body = get(client_for(admin_a, company_a))
    assert kpi(body, "revenue") == 2 * M
    items = {p["start_date"]: p for p in body["periods"]["items"]}
    closed = items[january.replace(day=1).isoformat()]
    assert closed["status"] == "closed" and closed["close_overdue"] is False


def test_entries_of_previous_year_do_not_enter_result_but_enter_balances(
    client_for, company_a, admin_a, acc_a
):
    """Un storno del ejercicio anterior hecho en su último día no altera el resultado
    del ejercicio en curso."""
    today = _today(company_a)
    dec31 = datetime.date(today.year - 1, 12, 31)
    original = entry(company_a, admin_a, acc_a["6011"], acc_a["4011"], 9 * M, dec31)
    with company_context(company_a):
        reverse_entry(original, date=dec31, user=admin_a)
    entry(company_a, admin_a, acc_a["6011"], acc_a["4011"], 1 * M, dec31)
    body = get(client_for(admin_a, company_a))
    assert kpi(body, "expenses") == 0
    assert kpi(body, "payables") == 1 * M


# ------------------------------------------------------------------- multiempresa


def test_user_in_two_companies_sees_each_company_only_with_its_own_access(
    client_for, company_a, company_b, admin_a, admin_b, acc_a, make_user
):
    acc_b = make_accounts(company_b, admin_b)
    today = _today(company_a)
    entry(company_a, admin_a, acc_a["5211"], acc_a["7011"], 3 * M, today)
    entry(company_b, admin_b, acc_b["5211"], acc_b["7011"], 77 * M, today)
    user = make_user("dos.empresas@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    Membership.objects.create(
        user=user, company=company_b, role=Role.VIEWER, can_view_dashboard=True
    )
    # Acceso concedido en B: no sirve en A.
    response = client_for(user, company_a).get(URL)
    assert response.status_code == 403
    assert b"3000000" not in response.content and b"77000000" not in response.content
    body_b = get(client_for(user, company_b))
    assert kpi(body_b, "revenue") == 77 * M
    assert all(e["id"] not in _entry_ids(company_a) for e in body_b["latest_entries"])


def _entry_ids(company):
    from apps.accounting.models import JournalEntry

    with company_context(company):
        return set(JournalEntry.objects.values_list("id", flat=True))


def test_admin_of_b_cannot_grant_access_in_a(client_for, company_a, company_b, admin_b, make_user):
    target = Membership.objects.create(
        user=make_user("objetivo@example.com"), company=company_a, role=Role.VIEWER
    )
    url = f"/api/memberships/{target.pk}/dashboard-access/"
    response = client_for(admin_b, company_b).patch(url, {"can_view_dashboard": True}, "json")
    assert response.status_code == 404
    # Y en la dirección de A, sin membresía en A: tampoco.
    response = client_for(admin_b, company_a).patch(url, {"can_view_dashboard": True}, "json")
    assert response.status_code in (401, 403)
    target.refresh_from_db()
    assert target.can_view_dashboard is False


# ---------------------------------------------------------------------- permisos


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_403_never_reads_accounting_figures(role, client_for, company_a, user_with_role):
    """Sin acceso, el 403 llega antes de cualquier consulta de cifras (líneas, asientos o
    cuentas): no basta con no devolverlas."""
    client = client_for(user_with_role(role), company_a)
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(URL)
    assert response.status_code == 403
    touched = " ".join(q["sql"] for q in ctx.captured_queries)
    for table in ("accounting_journalentryline", "accounting_journalentry", "accounting_account"):
        assert table not in touched, table


def test_revoked_access_is_effective_immediately(
    client_for, company_a, admin_a, acc_a, user_with_role
):
    entry(company_a, admin_a, acc_a["5211"], acc_a["7011"], 6 * M, _today(company_a))
    user = user_with_role(Role.ACCOUNTANT)
    membership = Membership.objects.get(user=user, company=company_a)
    admin = client_for(admin_a, company_a)
    url = f"/api/memberships/{membership.pk}/dashboard-access/"
    member_client = client_for(user, company_a)
    assert admin.patch(url, {"can_view_dashboard": True}, format="json").status_code == 200
    assert member_client.get(URL).status_code == 200
    assert admin.patch(url, {"can_view_dashboard": False}, format="json").status_code == 200
    response = member_client.get(URL)  # mismo token: el permiso se lee en cada petición
    assert response.status_code == 403 and b"6000000" not in response.content
    assert member_client.get("/api/me/").json()["can_view_dashboard"] is False


def test_inactive_admin_has_no_access(client_for, company_a, admin_a):
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    assert client_for(admin_a, company_a).get(URL).status_code in (401, 403)


def test_anonymous_gets_401(company_a):
    from rest_framework.test import APIClient

    from tests.conftest import company_host

    response = APIClient().get(URL, HTTP_HOST=company_host(company_a))
    assert response.status_code == 401


def test_access_granted_to_a_member_who_becomes_admin_is_not_kept(
    client_for, company_a, admin_a, user_with_role
):
    user = user_with_role(Role.VIEWER)
    membership = Membership.objects.get(user=user, company=company_a)
    admin = client_for(admin_a, company_a)
    url = f"/api/memberships/{membership.pk}/dashboard-access/"
    assert admin.patch(url, {"can_view_dashboard": True}, format="json").status_code == 200
    response = admin.patch(f"/api/memberships/{membership.pk}/", {"role": "admin"}, format="json")
    assert response.status_code == 200, response.content
    membership.refresh_from_db()
    assert membership.can_view_dashboard is False
    assert client_for(user, company_a).get(URL).status_code == 200  # admin: siempre
    response = admin.patch(f"/api/memberships/{membership.pk}/", {"role": "viewer"}, format="json")
    assert response.status_code == 200
    assert client_for(user, company_a).get(URL).status_code == 403  # vuelve sin acceso
