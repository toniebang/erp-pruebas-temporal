"""Dashboard de Inicio (función C, sesión C2): GET /api/dashboard/.

Fórmulas de docs/dashboard.md §4 con datos conocidos (ejemplos de la revisión C1),
cuadre con el balance de comprobación (§7.3), stornos, meses vacíos, primer ejercicio
de 18 meses, foto fija, permisos, aislamiento entre empresas y número de consultas.
"""

import datetime
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting import reports, services, statements
from apps.accounting.dashboard_views import task_summary
from apps.accounting.models import Account, FiscalYear
from apps.core.models import Membership, Role
from apps.core.tenancy import company_context

from .helpers import line, malabo_today, post, reverse_entry

# Tesorería del balance (SYSCOHADA, p. 1049): 50, 51, 52 a 55, 57, 581 y 582, menos sus
# deterioros. Copiada de la tabla y no del código, para que la prueba sea independiente.
TREASURY = (
    *("50", "51", "52", "53", "54", "55", "57", "581", "582"),
    *("590", "591", "592", "593", "594"),
)

pytestmark = pytest.mark.django_db

URL = "/api/dashboard/"
D = Decimal
M = 1_000_000

CODES = {
    "4111": "Clientes",
    "4191": "Anticipos de clientes",
    "4011": "Proveedores",
    "4091": "Anticipos a proveedores",
    "5111": "Valores a cobrar",
    "5211": "Banco 1",
    "5212": "Banco 2",
    "5611": "Créditos de tesorería",
    "5711": "Caja",
    "6011": "Compras",
    "6111": "Transportes",
    "6211": "Servicios exteriores A",
    "6311": "Servicios exteriores B",
    "6411": "Impuestos",
    "6511": "Otras cargas",
    "6611": "Personal",
    "6711": "Gastos financieros",
    "7011": "Ventas",
    "8111": "Valor contable de cesiones",
    "8211": "Productos de cesiones",
}


def make_accounts(company, user, codes=CODES):
    with company_context(company):
        return {
            code: services.create_account(code=code, name=name, user=user)
            for code, name in codes.items()
        }


@pytest.fixture
def acc(company_a, admin_a):
    return make_accounts(company_a, admin_a)


@pytest.fixture
def today(company_a):
    with company_context(company_a):
        return malabo_today()


def entry(company, user, debit, credit, amount, date):
    with company_context(company):
        return post(
            user, [line(debit, debit=str(amount)), line(credit, credit=str(amount))], date=date
        )


def get(client):
    response = client.get(URL)
    assert response.status_code == 200, response.content
    return response.json()


def kpi(body, key, field="amount"):
    return D(body["kpis"][key][field])


# ------------------------------------------------------------------------- fórmulas


def test_result_example_from_review_c1(client_for, company_a, admin_a, acc, today):
    """7 = 50M, 6 = 30M, 81 = 5M, 82 = 8M -> resultado 23M (no 20M)."""
    entry(company_a, admin_a, acc["5211"], acc["7011"], 50 * M, today)
    entry(company_a, admin_a, acc["6011"], acc["5211"], 30 * M, today)
    entry(company_a, admin_a, acc["8111"], acc["5211"], 5 * M, today)
    entry(company_a, admin_a, acc["5211"], acc["8211"], 8 * M, today)
    body = get(client_for(admin_a, company_a))
    assert kpi(body, "revenue") == 50 * M
    assert kpi(body, "expenses") == 30 * M
    assert kpi(body, "result", "class_8_net") == 3 * M
    assert kpi(body, "result") == 23 * M
    assert kpi(body, "result") == kpi(body, "revenue") - kpi(body, "expenses") + kpi(
        body, "result", "class_8_net"
    )
    assert body["kpis"]["result"]["provisional"] is True
    assert not any("por_verificar" in figure for figure in body["kpis"].values())
    assert body["currency"] == "XAF"
    assert body["kpis"]["result"]["amount"] == "23000000"  # texto, sin decimales en XAF


def test_treasury_example_from_review_c1(client_for, company_a, admin_a, acc, today):
    """5211 = +10M, 5212 = −3M -> 7M; 56 aparte; 51 dentro (valores por cobrar)."""
    entry(company_a, admin_a, acc["5211"], acc["7011"], 10 * M, today)
    entry(company_a, admin_a, acc["6011"], acc["5212"], 3 * M, today)
    entry(company_a, admin_a, acc["5711"], acc["5611"], 2 * M, today)
    entry(company_a, admin_a, acc["5111"], acc["7011"], 4 * M, today)
    body = get(client_for(admin_a, company_a))
    assert kpi(body, "treasury") == 13 * M  # 10 − 3 + 2 (caja) + 4 (por cobrar)
    assert kpi(body, "treasury", "treasury_credits") == 2 * M
    assert kpi(body, "treasury", "net_treasury") == 11 * M


def test_net_treasury_is_the_one_of_the_balance_sheet(client_for, company_a, admin_a, today):
    """Tesorería neta = total tesorería de activo (BT) − de pasivo (DT) del balance; las
    cuentas de paso 585 y 588 quedan fuera de los dos."""
    codes = ["501", "511", "521", "522", "541", "551", "571", "581", "582", "585", "588"]
    codes += ["561", "565", "590", "592", "101"]
    accounts = make_accounts(company_a, admin_a, {code: f"Cuenta {code}" for code in codes})
    capital = accounts.pop("101")
    for n, (code, account) in enumerate(accounts.items()):
        amount = 1000 + 7**n % 997  # importes distintos: ninguna cuenta puede sobrar o faltar
        credit = code in ("522", "561", "565", "590", "592")  # 522: descubierto bancario
        debit_credit = (capital, account) if credit else (account, capital)
        entry(company_a, admin_a, *debit_credit, amount, today)
    body = get(client_for(admin_a, company_a))
    with company_context(company_a):
        year = FiscalYear.objects.get(start_date__lte=today, end_date__gte=today)
        report = statements.financial_statements(user=admin_a, fiscal_year=year.pk)
    rows = {i.row.ref: i.current.value for i in (*report.assets, *report.liabilities)}
    assert rows["DT"] > 0
    assert kpi(body, "treasury", "net_treasury") == rows["BT"] - rows["DT"]
    assert {item.code for item in report.unassigned} == {"585", "588"}


def test_receivables_and_payables_signed_with_advances(client_for, company_a, admin_a, acc, today):
    entry(company_a, admin_a, acc["4111"], acc["7011"], 12 * M, today)
    entry(company_a, admin_a, acc["5211"], acc["4191"], 2 * M, today)  # anticipo cliente
    entry(company_a, admin_a, acc["6011"], acc["4011"], 7 * M, today)
    entry(company_a, admin_a, acc["4091"], acc["5211"], 1 * M, today)  # anticipo proveedor
    body = get(client_for(admin_a, company_a))
    # S(41) − S(419) = (12 − 2) − (−2) = 12; anticipos = −S(419) = 2.
    assert kpi(body, "receivables") == 12 * M
    assert kpi(body, "receivables", "customer_advances") == 2 * M
    # −(S(40) − S(409)) = −((−7 + 1) − 1) = 7; anticipos = S(409) = 1.
    assert kpi(body, "payables") == 7 * M
    assert kpi(body, "payables", "supplier_advances") == 1 * M


def test_credit_balance_of_customers_is_negative_not_absolute(
    client_for, company_a, admin_a, acc, today
):
    entry(company_a, admin_a, acc["5211"], acc["4111"], 3 * M, today)
    body = get(client_for(admin_a, company_a))
    assert kpi(body, "receivables") == -3 * M


def test_storno_cancels_and_months_without_entries_are_zero(
    client_for, company_a, admin_a, acc, today
):
    original = entry(company_a, admin_a, acc["6011"], acc["5211"], 5 * M, today)
    with company_context(company_a):
        reverse_entry(original, date=today, user=admin_a)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 1 * M, today)
    body = get(client_for(admin_a, company_a))
    assert kpi(body, "expenses") == 0
    assert kpi(body, "treasury") == 1 * M
    month = f"{today.year:04d}-{today.month:02d}"
    rows = {row["month"]: row for row in body["monthly"]}
    assert rows[month]["expenses"] == "0"
    assert rows[month]["revenue"] == "1000000"
    assert all(r["revenue"] == "0" and r["expenses"] == "0" for m, r in rows.items() if m != month)
    # Grupo 60 con movimientos que se anulan: aparece con 0, el total cuadra.
    assert body["expenses_by_nature"]["groups"] == [{"code": "60", "name": "", "amount": "0"}]
    latest = body["latest_entries"]
    assert latest[0]["description"] == "Asiento de prueba"
    assert latest[1]["reversal_of"] == original.pk
    assert latest[1]["reversal_of_number"] == original.number
    assert latest[2]["id"] == original.pk and latest[2]["reversal_of"] is None


def test_result_counts_from_fiscal_year_start_and_balances_from_origin(
    client_for, company_a, admin_a, acc, today
):
    last_year = datetime.date(today.year - 1, 6, 15)
    entry(company_a, admin_a, acc["4111"], acc["7011"], 4 * M, last_year)
    entry(company_a, admin_a, acc["4111"], acc["7011"], 1 * M, today)
    body = get(client_for(admin_a, company_a))
    assert body["fiscal_year"]["start_date"] == f"{today.year}-01-01"
    assert kpi(body, "revenue") == 1 * M  # solo el ejercicio en curso
    assert kpi(body, "receivables") == 5 * M  # desde el origen
    assert len(body["monthly"]) == 12


@pytest.mark.no_fiscal_years
def test_first_fiscal_year_of_18_months(client_for, company_a, admin_a, acc, today):
    start = datetime.date(today.year - 1, 7, 1)
    with company_context(company_a):
        year = services.create_fiscal_year(
            start_date=start, end_date=datetime.date(today.year, 12, 31), user=admin_a
        )
    august = datetime.date(today.year - 1, 8, 10)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 6 * M, august)
    entry(company_a, admin_a, acc["6211"], acc["5211"], 2 * M, august)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 3 * M, today)
    body = get(client_for(admin_a, company_a))
    assert body["fiscal_year"] == {
        "id": year.pk,
        "start_date": start.isoformat(),
        "end_date": f"{today.year}-12-31",
    }
    # No empieza el 1 de enero: cuenta el agosto del año anterior.
    assert kpi(body, "revenue") == 9 * M
    assert kpi(body, "expenses") == 2 * M
    monthly = body["monthly"]
    assert len(monthly) == 18
    assert monthly[0]["month"] == f"{today.year - 1}-07"
    assert monthly[-1]["month"] == f"{today.year}-12"
    assert monthly[1] == {
        "month": f"{today.year - 1}-08",
        "revenue": "6000000",
        "expenses": "2000000",
        "future": False,
    }
    this_month = f"{today.year:04d}-{today.month:02d}"
    for row in monthly:
        assert row["future"] is (row["month"] > this_month)
        if row["future"]:
            assert row["revenue"] == "0" and row["expenses"] == "0"
    assert sum(D(r["revenue"]) for r in monthly) == kpi(body, "revenue")
    assert len(body["periods"]["items"]) == 18
    assert body["latest_entries"][0]["registration_number"] == 3


def test_expenses_by_nature_top_six_rest_and_negative_bars(
    client_for, company_a, admin_a, acc, today
):
    amounts = {"6011": 9, "6111": 8, "6211": 7, "6311": 6, "6411": 5, "6511": 4, "6611": 3}
    for code, millions in amounts.items():
        entry(company_a, admin_a, acc[code], acc["5211"], millions * M, today)
    entry(company_a, admin_a, acc["5211"], acc["6711"], 1 * M, today)  # 67 negativo
    body = get(client_for(admin_a, company_a))
    block = body["expenses_by_nature"]
    assert [g["code"] for g in block["groups"]] == ["60", "61", "62", "63", "64", "65"]
    assert block["groups"][0]["amount"] == "9000000"
    assert D(block["others"]) == 2 * M  # 66 (3M) + 67 (−1M)
    assert block["others_count"] == 2
    total = sum(D(g["amount"]) for g in block["groups"]) + D(block["others"])
    assert total == kpi(body, "expenses") == D(block["total"]) == 41 * M
    assert sum(D(r["expenses"]) for r in body["monthly"]) == kpi(body, "expenses")


def test_group_names_come_from_the_two_digit_account(client_for, company_a, admin_a, today):
    with company_context(company_a):
        services.load_chart_template(user=admin_a)
        bank = Account.objects.get(code="5211")
        rent = Account.objects.get(code="6221")
    entry(company_a, admin_a, rent, bank, 1 * M, today)
    body = get(client_for(admin_a, company_a))
    group = body["expenses_by_nature"]["groups"][0]
    assert group["code"] == "62"
    assert group["name"]  # nombre de la cuenta de agrupación de la plantilla
    assert body["expenses_by_nature"]["others"] is None


def test_matches_trial_balance(client_for, company_a, admin_a, acc, today):
    """§7.3: KPI 4-6 = neto de cada fila del balance (netear antes de combinar) y
    resultado = −Σ netos del periodo de las clases 6, 7 y 8 con date_from = inicio."""
    last_year = datetime.date(today.year - 1, 3, 3)
    entry(company_a, admin_a, acc["4111"], acc["7011"], 11 * M, last_year)
    entry(company_a, admin_a, acc["6011"], acc["4011"], 4 * M, last_year)
    entry(company_a, admin_a, acc["4111"], acc["7011"], 9 * M, today)
    entry(company_a, admin_a, acc["5211"], acc["4111"], 6 * M, today)
    entry(company_a, admin_a, acc["6611"], acc["5212"], 2 * M, today)
    entry(company_a, admin_a, acc["4091"], acc["5211"], 1 * M, today)
    entry(company_a, admin_a, acc["5211"], acc["4191"], 3 * M, today)
    entry(company_a, admin_a, acc["8111"], acc["5711"], 1 * M, today)
    entry(company_a, admin_a, acc["5711"], acc["5611"], 5 * M, today)
    original = entry(company_a, admin_a, acc["6211"], acc["4011"], 2 * M, today)
    with company_context(company_a):
        reverse_entry(original, date=today, user=admin_a)
        start = FiscalYear.objects.get(start_date__lte=today, end_date__gte=today).start_date
        balance = reports.trial_balance(user=admin_a, date_from=start, date_to=today)
    body = get(client_for(admin_a, company_a))
    assert body["last_posting_number"] == balance.snapshot.last_posting_number

    leaves = [row for row in balance.rows if row.is_leaf]

    def closing(*prefixes):
        return sum(
            (r.amounts.closing_debit - r.amounts.closing_credit)
            for r in leaves
            if r.code.startswith(prefixes)
        )

    def period(*prefixes):
        return sum(
            (r.amounts.period_debit - r.amounts.period_credit)
            for r in leaves
            if r.code.startswith(prefixes)
        )

    assert kpi(body, "receivables") == closing("41") - closing("419")
    assert kpi(body, "payables") == -(closing("40") - closing("409"))
    assert kpi(body, "treasury") == closing(*TREASURY)
    assert kpi(body, "treasury", "treasury_credits") == -closing("56")
    assert kpi(body, "result") == -period("6", "7", "8")
    assert kpi(body, "revenue") == -period("7")
    assert kpi(body, "expenses") == period("6")
    # Valores esperados, por si las dos vías fallaran igual.
    assert kpi(body, "receivables") == 14 * M  # 4111 = 14, 4191 = −3 (fuera)
    assert kpi(body, "result") == 6 * M


def test_snapshot_and_latest_entries_order(client_for, company_a, admin_a, acc, today):
    first = entry(company_a, admin_a, acc["5211"], acc["7011"], 1 * M, today)
    entries = [entry(company_a, admin_a, acc["5211"], acc["7011"], 1 * M, today) for _ in range(5)]
    body = get(client_for(admin_a, company_a))
    assert body["last_posting_number"] == entries[-1].posting_number
    assert body["generated_at"]
    ids = [e["id"] for e in body["latest_entries"]]
    assert ids == [e.pk for e in reversed(entries)]
    assert first.pk not in ids
    row = body["latest_entries"][0]
    assert set(row) == {
        "id",
        "number",
        "registration_number",
        "fiscal_year",
        "date",
        "description",
        "reversal_of",
        "reversal_of_number",
    }
    assert row["fiscal_year"]["id"] == entries[-1].fiscal_year_id


def test_periods_strip_and_tasks_match_close_status(client_for, company_a, admin_a, acc, today):
    client = client_for(admin_a, company_a)
    body = get(client)
    periods = body["periods"]
    assert len(periods["items"]) == 12
    assert {p["status"] for p in periods["items"]} == {"open"}
    assert all("close_deadline" in p and "close_overdue" in p for p in periods["items"])
    # Enero: fin del trimestre siguiente (art. 22), 30 de junio.
    january = periods["items"][0]
    assert january["close_deadline"] == f"{today.year}-06-30"
    assert january["close_overdue"] is (today > datetime.date(today.year, 6, 30))
    year_id = body["fiscal_year"]["id"]
    close = client.get(f"/api/accounting/fiscal-years/{year_id}/close-status/").json()
    # Mismo estado que close-status, sin listas ni importes de cuadre (B1).
    assert body["tasks"] == task_summary(close)
    assert sum(t["status"] == "manual" for t in body["tasks"]["tasks"]) == 4


@pytest.mark.no_fiscal_years
def test_without_current_fiscal_year_no_figures(client_for, company_a, admin_a):
    body = get(client_for(admin_a, company_a))
    assert body["fiscal_year"] is None
    for key in ("kpis", "monthly", "expenses_by_nature", "periods", "latest_entries", "tasks"):
        assert body[key] is None


def test_rejects_query_parameters(client_for, company_a, admin_a):
    client = client_for(admin_a, company_a)
    assert client.get(URL, {"fiscal_year": 1}).status_code == 400
    assert client.post(URL, {}, format="json").status_code == 403


# ------------------------------------------------------------------------- permisos


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_non_admin_without_access_gets_403_without_figures(
    role, client_for, company_a, admin_a, acc, today, user_with_role
):
    entry(company_a, admin_a, acc["5211"], acc["7011"], 7 * M, today)
    user = user_with_role(role)
    response = client_for(user, company_a).get(URL)
    assert response.status_code == 403
    assert b"7000000" not in response.content
    assert set(response.json()) == {"detail"}


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_non_admin_with_access_sees_dashboard_but_not_activity(
    role, client_for, company_a, admin_a, acc, today, user_with_role
):
    entry(company_a, admin_a, acc["5211"], acc["7011"], 7 * M, today)
    user = user_with_role(role)
    Membership.objects.filter(user=user, company=company_a).update(can_view_dashboard=True)
    client = client_for(user, company_a)
    assert kpi(get(client), "revenue") == 7 * M
    assert client.get("/api/dashboard/activity/").status_code == 403
    assert client.get("/api/me/").json()["can_view_dashboard"] is True


def test_admin_always_has_access_even_with_flag_false(client_for, company_a, admin_a):
    assert not Membership.objects.get(user=admin_a, company=company_a).can_view_dashboard
    client = client_for(admin_a, company_a)
    assert client.get(URL).status_code == 200
    assert client.get("/api/me/").json()["can_view_dashboard"] is True


def test_inactive_membership_with_flag_has_no_access(client_for, company_a, user_with_role):
    user = user_with_role(Role.ACCOUNTANT)
    Membership.objects.filter(user=user, company=company_a).update(
        can_view_dashboard=True, is_active=False
    )
    assert client_for(user, company_a).get(URL).status_code == 403


def test_service_requires_access_too(company_a, user_with_role):
    from apps.accounting.dashboard import build_dashboard
    from apps.core.exceptions import NotAuthorizedError

    user = user_with_role(Role.VIEWER)
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        build_dashboard(user=user)


# ------------------------------------------------------------------ multiempresa


def test_company_isolation(client_for, company_a, company_b, admin_a, admin_b, acc, today):
    acc_b = make_accounts(company_b, admin_b)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 3 * M, today)
    entry(company_b, admin_b, acc_b["5211"], acc_b["7011"], 40 * M, today)
    entry(company_b, admin_b, acc_b["6011"], acc_b["5211"], 9 * M, today)
    body_a = get(client_for(admin_a, company_a))
    body_b = get(client_for(admin_b, company_b))
    assert kpi(body_a, "revenue") == 3 * M and kpi(body_a, "expenses") == 0
    assert kpi(body_b, "revenue") == 40 * M
    assert len(body_a["latest_entries"]) == 1
    # Un administrador de B en la dirección de A: 403 sin cifras.
    response = client_for(admin_b, company_a).get(URL)
    assert response.status_code == 403
    assert b"40000000" not in response.content


# ------------------------------------------------------------------ rendimiento


def _queries(client):
    with CaptureQueriesContext(connection) as ctx:
        assert client.get(URL).status_code == 200
    return len(ctx.captured_queries)


def test_constant_number_of_queries(client_for, company_a, admin_a, acc, today):
    client = client_for(admin_a, company_a)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 1 * M, today)
    entry(company_a, admin_a, acc["6011"], acc["5211"], 1 * M, today)
    _queries(client)  # calentamiento (cachés de Django)
    cache.clear()  # se comparan cálculos completos, sin la caché de la respuesta
    few = _queries(client)
    codes = ["6011", "6111", "6211", "6311", "6411", "6511", "6611", "4111", "4011"]
    for i in range(30):
        original = entry(company_a, admin_a, acc[codes[i % len(codes)]], acc["5211"], M, today)
        if i % 5 == 0:
            with company_context(company_a):
                reverse_entry(original, date=today, user=admin_a)
    cache.clear()
    assert _queries(client) == few


def test_windows(client_for, company_a, admin_a, acc, today):
    first = today.replace(day=1)
    prior = (first - datetime.timedelta(days=1)).replace(day=1)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 50, prior)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 70, today)
    client = client_for(admin_a, company_a)
    get(client)
    month = client.get(URL, {"window": "month"}).json()
    assert len(month["monthly"]) == 1
    assert kpi(month, "result") == 70
    assert kpi(month, "treasury") == 120
    prev = month["analysis"]["previous"]
    assert prev["start_date"] == prior.isoformat()
    assert D(prev["result"]) == D(prev["treasury"]) == 50
    quarter = client.get(URL, {"window": "quarter"}).json()
    assert len(quarter["monthly"]) == (today.month - 1) % 3 + 1
    assert len(get(client)["monthly"]) == 12
    assert client.get(URL, {"window": "all"}).status_code == 400
