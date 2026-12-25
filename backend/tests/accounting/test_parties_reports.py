"""Mayor auxiliar (``party-ledger``) y balance auxiliar (``party-balance``) por tercero
(función 5): saldos, saldo acumulado entre páginas, conciliación con el balance de
comprobación, filtros, número de consultas constante y API (parámetros estrictos, 404,
permisos, formato de importes)."""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting import reports, services
from apps.accounting.report_views import PartyBalanceView, PartyLedgerView
from apps.core.models import Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import D, line, post
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

BASE = "/api/accounting/reports"
FROM, TO = datetime.date(2026, 1, 1), datetime.date(2026, 3, 31)


@pytest.fixture
def data(company_a, admin_a):
    """Clientes A y B, proveedor S y cuenta 421 (sin tercero):

    - 2025-12-10  A: 411 D 1000 / 701 H 1000      (antes del periodo)
    - 2026-01-15  B: 411 D 500  / 701 H 500
    - 2026-02-01  A: 571 D 300  / 411 H 300
    - 2026-02-10  B: 571 D 800  / 411 H 800      (B queda con anticipo: acreedor 300)
    - 2026-03-01  S: 601 D 700  / 401 H 700
    - 2026-03-05  A: 411 D 200  / 701 H 200
    - 2026-03-06     421 D 50   / 571 H 50       (cuenta del prefijo 4 sin tercero)
    """
    ledger = make_party_ledger(company_a, admin_a)
    with company_context(company_a):
        ledger["421"] = services.create_account(code="421", name="Personal", user=admin_a)
        a = make_party(admin_a, "A Cliente", code="A")
        b = make_party(admin_a, "B Cliente", code="B")
        s = make_party(admin_a, "S Proveedor", code="S", is_customer=False, is_supplier=True)
        idle = make_party(admin_a, "Z Sin movimientos", code="Z")

        def entry(day, *lines):
            post(admin_a, list(lines), date=day)

        entry(
            datetime.date(2025, 12, 10),
            line(ledger["411"], debit="1000", party=a),
            line(ledger["701"], credit="1000"),
        )
        entry(
            datetime.date(2026, 1, 15),
            line(ledger["411"], debit="500", party=b),
            line(ledger["701"], credit="500"),
        )
        entry(
            datetime.date(2026, 2, 1),
            line(ledger["571"], debit="300"),
            line(ledger["411"], credit="300", party=a),
        )
        entry(
            datetime.date(2026, 2, 10),
            line(ledger["571"], debit="800"),
            line(ledger["411"], credit="800", party=b),
        )
        entry(
            datetime.date(2026, 3, 1),
            line(ledger["601"], debit="700"),
            line(ledger["401"], credit="700", party=s),
        )
        entry(
            datetime.date(2026, 3, 5),
            line(ledger["411"], debit="200", party=a),
            line(ledger["701"], credit="200"),
        )
        entry(
            datetime.date(2026, 3, 6),
            line(ledger["421"], debit="50"),
            line(ledger["571"], credit="50"),
        )
    return {"ledger": ledger, "a": a, "b": b, "s": s, "idle": idle}


# --------------------------------------------------------------------------- mayor auxiliar


def test_party_ledger_balances(company_a, admin_a, data):
    with company_context(company_a):
        report = reports.party_ledger(
            user=admin_a, party_id=data["a"].pk, date_from=FROM, date_to=TO
        )
    assert report.party.code == "A"
    assert report.account is None
    assert report.opening_balance == D("1000.00")
    assert (report.totals.debit, report.totals.credit) == (D("200.00"), D("300.00"))
    assert report.closing_balance == D("900.00")
    assert [(ln.account_code, ln.debit, ln.credit, ln.balance) for ln in report.lines] == [
        ("411", D("0.00"), D("300.00"), D("700.00")),
        ("411", D("200.00"), D("0.00"), D("900.00")),
    ]


def test_party_ledger_running_balance_across_pages(company_a, admin_a, data):
    with company_context(company_a):
        for n in range(1, 24):
            post(
                admin_a,
                [line(data["ledger"]["411"], debit=str(n), party=data["b"]),
                 line(data["ledger"]["701"], credit=str(n))],
                date=datetime.date(2026, 3, 20),
            )  # fmt: skip
        full = reports.party_ledger(
            user=admin_a, party_id=data["b"].pk, date_from=FROM, date_to=TO, page_size=500
        )
        pages = [
            reports.party_ledger(
                user=admin_a, party_id=data["b"].pk, date_from=FROM, date_to=TO,
                page=p, page_size=7,
            )
            for p in range(1, 5)
        ]  # fmt: skip
    assert full.page.count == 25 and pages[0].page.num_pages == 4
    assert [ln.balance for page in pages for ln in page.lines] == [ln.balance for ln in full.lines]
    assert pages[-1].lines[-1].balance == full.closing_balance
    assert full.closing_balance == D("500") - D("800") + sum(D(n) for n in range(1, 24))


def test_party_ledger_filtered_by_account(company_a, admin_a, data):
    with company_context(company_a):
        by_code = reports.party_ledger(
            user=admin_a, party_id=data["s"].pk, account_code="401", date_from=FROM, date_to=TO
        )
        by_id = reports.party_ledger(
            user=admin_a,
            party_id=data["s"].pk,
            account_id=data["ledger"]["411"].pk,
            date_from=FROM,
            date_to=TO,
        )
    assert by_code.account.code == "401" and by_code.closing_balance == D("-700.00")
    assert by_id.page.count == 0 and by_id.closing_balance == D("0.00")


def test_party_ledger_errors(company_a, company_b, admin_a, admin_b, data):
    from apps.accounting.models import Account
    from apps.parties.models import Party

    with company_context(company_a):
        with pytest.raises(reports.ReportError):
            reports.party_ledger(
                user=admin_a, party_id=data["a"].pk, account_id=1, account_code="411"
            )
        with pytest.raises(Party.DoesNotExist):
            reports.party_ledger(user=admin_a, party_id=10**12)
        with pytest.raises(Account.DoesNotExist):
            reports.party_ledger(user=admin_a, party_id=data["a"].pk, account_id=10**12)
        # Por código, un error claro (400 en la API), no DoesNotExist.
        with pytest.raises(reports.ReportError, match="código 999"):
            reports.party_ledger(user=admin_a, party_id=data["a"].pk, account_code="999")
    with company_context(company_b), pytest.raises(Party.DoesNotExist):
        reports.party_ledger(user=admin_b, party_id=data["a"].pk)


def test_party_ledger_constant_queries(company_a, admin_a, data):
    def count(party):
        with company_context(company_a), CaptureQueriesContext(connection) as ctx:
            reports.party_ledger(user=admin_a, party_id=party.pk, date_from=FROM, date_to=TO)
        return len(ctx.captured_queries)

    with company_context(company_a):
        for _ in range(30):
            post(
                admin_a,
                [line(data["ledger"]["401"], debit="1", party=data["s"]),
                 line(data["ledger"]["571"], credit="1")],
                date=datetime.date(2026, 3, 10),
            )  # fmt: skip
    assert count(data["a"]) == count(data["s"])


# --------------------------------------------------------------------------- balance auxiliar


def _cols(amounts):
    return (
        amounts.opening_debit,
        amounts.opening_credit,
        amounts.period_debit,
        amounts.period_credit,
        amounts.closing_debit,
        amounts.closing_credit,
    )


def test_party_balance_rows(company_a, admin_a, data):
    with company_context(company_a):
        report = reports.party_balance(user=admin_a, date_from=FROM, date_to=TO, account_code="411")
    by_party = {row.party.code: row for row in report.rows}
    assert list(by_party) == ["A", "B"]
    (a411,) = by_party["A"].accounts
    assert a411.code == "411"
    assert _cols(a411.amounts) == (1000, 0, 200, 300, 900, 0)
    assert _cols(by_party["B"].totals) == (0, 0, 500, 800, 0, 300)
    # Sin compensar entre terceros: deudor de A y acreedor (anticipo) de B.
    assert _cols(report.totals) == (1000, 0, 700, 1100, 900, 300)
    assert report.without_party is not None and report.without_party.is_zero()


@pytest.mark.parametrize("prefix", ["411", "401", "4"])
def test_party_balance_reconciles_with_trial_balance(company_a, admin_a, data, prefix):
    """Movimientos del periodo y saldos netos: balance auxiliar + líneas sin tercero =
    balance de comprobación de las cuentas del prefijo."""
    with company_context(company_a):
        aux = reports.party_balance(user=admin_a, date_from=FROM, date_to=TO, account_code=prefix)
        tb = reports.trial_balance(user=admin_a, date_from=FROM, date_to=TO, include_zero=True)
    leaves = [r for r in tb.rows if r.code.startswith(prefix) and r.is_leaf]
    tb_total = reports.ZERO_AMOUNTS
    for row in leaves:
        tb_total += row.amounts
    combined = aux.totals + aux.without_party

    def net(amounts):
        return (
            amounts.opening_debit - amounts.opening_credit,
            amounts.closing_debit - amounts.closing_credit,
        )

    assert (combined.period_debit, combined.period_credit) == (
        tb_total.period_debit,
        tb_total.period_credit,
    )
    assert net(combined) == net(tb_total)
    if prefix == "4":
        assert aux.without_party.period_debit == D("50.00")


def test_party_balance_period_totals_match_sum_of_party_lines(company_a, admin_a, data):
    from django.db.models import Sum

    from apps.accounting.models import JournalEntryLine

    with company_context(company_a):
        report = reports.party_balance(user=admin_a, date_from=FROM, date_to=TO)
        sums = JournalEntryLine.objects.filter(
            party__isnull=False, entry__date__gte=FROM, entry__date__lte=TO
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    assert report.totals.period_debit == sums["debit"]
    assert report.totals.period_credit == sums["credit"]
    assert report.without_party is None  # sin prefijo no se calcula


def test_party_balance_filters_and_include_zero(company_a, admin_a, data):
    with company_context(company_a):
        suppliers = reports.party_balance(
            user=admin_a, date_from=FROM, date_to=TO, is_supplier=True
        )
        customers = reports.party_balance(
            user=admin_a, date_from=FROM, date_to=TO, is_customer=True
        )
        with_zero = reports.party_balance(
            user=admin_a, date_from=FROM, date_to=TO, is_customer=True, include_zero=True
        )
        later = reports.party_balance(
            user=admin_a, date_from=datetime.date(2026, 4, 1), date_to=datetime.date(2026, 4, 30)
        )
    assert [r.party.code for r in suppliers.rows] == ["S"]
    assert [r.party.code for r in customers.rows] == ["A", "B"]
    assert [r.party.code for r in with_zero.rows] == ["A", "B", "Z"]
    assert with_zero.rows[-1].accounts == [] and with_zero.rows[-1].totals.is_zero()
    # Abril: A, B y S solo tienen saldo inicial; B y A siguen, S también.
    assert {r.party.code for r in later.rows} == {"A", "B", "S"}
    assert _cols(next(r for r in later.rows if r.party.code == "B").totals) == (
        0, 300, 0, 0, 0, 300,
    )  # fmt: skip


def test_party_balance_pagination_keeps_global_totals(company_a, admin_a, data):
    with company_context(company_a):
        full = reports.party_balance(user=admin_a, date_from=FROM, date_to=TO)
        first = reports.party_balance(user=admin_a, date_from=FROM, date_to=TO, page_size=2)
        second = reports.party_balance(
            user=admin_a, date_from=FROM, date_to=TO, page=2, page_size=2
        )
        with pytest.raises(reports.PageNotFoundError):
            reports.party_balance(user=admin_a, date_from=FROM, date_to=TO, page=3, page_size=2)
    assert [r.party.code for r in first.rows + second.rows] == [r.party.code for r in full.rows]
    assert first.totals == second.totals == full.totals
    assert first.page.count == 3


def test_party_balance_constant_queries(company_a, admin_a, data):
    def count():
        with company_context(company_a), CaptureQueriesContext(connection) as ctx:
            reports.party_balance(user=admin_a, date_from=FROM, date_to=TO, account_code="4")
        return len(ctx.captured_queries)

    before = count()
    with company_context(company_a):
        for n in range(25):
            party = make_party(admin_a, f"Cliente extra {n:02d}")
            post(
                admin_a,
                [line(data["ledger"]["411"], debit="10", party=party),
                 line(data["ledger"]["701"], credit="10")],
                date=datetime.date(2026, 3, 10),
            )  # fmt: skip
    assert count() == before


def test_party_balance_rejects_bad_parameters(company_a, admin_a, data):
    with company_context(company_a):
        for kwargs in ({"account_code": "4a"}, {"is_customer": "true"}, {"include_zero": 1}):
            with pytest.raises(reports.ReportError):
                reports.party_balance(user=admin_a, **kwargs)


def test_party_balance_is_isolated_by_company(company_a, company_b, admin_b, data):
    with company_context(company_b):
        report = reports.party_balance(user=admin_b, date_from=FROM, date_to=TO, include_zero=True)
    assert report.rows == [] and report.totals.is_zero()


# --------------------------------------------------------------------------- API


@pytest.fixture
def api_for(client_for, company_a):
    def _api(user, company=company_a):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company),
        )
        return client

    return _api


def test_api_party_ledger(api_for, admin_a, data):
    url = f"{BASE}/party-ledger/?party={data['a'].pk}&date_from=2026-01-01&date_to=2026-03-31"
    response = api_for(admin_a).get(url)
    assert response.status_code == 200, response.data
    body = response.data
    assert body["party"]["code"] == "A" and body["account"] is None
    assert body["currency"] == "XAF"
    assert (body["opening_balance"], body["closing_balance"]) == ("1000", "900")
    assert body["totals"] == {"debit": "200", "credit": "300"}
    assert [r["balance"] for r in body["results"]] == ["700", "900"]
    assert body["count"] == 2 and "last_registration_number" in body


def test_api_party_balance(api_for, user_with_role, data):
    viewer = api_for(user_with_role(Role.VIEWER))
    url = f"{BASE}/party-balance/?account_code=411&date_from=2026-01-01&date_to=2026-03-31"
    response = viewer.get(url)
    assert response.status_code == 200, response.data
    body = response.data
    assert [r["party"]["code"] for r in body["results"]] == ["A", "B"]
    assert body["results"][1]["totals"]["closing_credit"] == "300"
    assert body["results"][0]["accounts"][0]["code"] == "411"
    assert body["totals"]["period_credit"] == "1100"
    assert body["without_party"]["period_debit"] == "0"


@pytest.mark.parametrize(
    "query",
    [
        "party-ledger/",  # falta party
        "party-ledger/?party=x",
        "party-ledger/?party=1&party=2",
        "party-ledger/?party=1&account=1&account_code=411",
        "party-ledger/?party=1&page_size=501",
        "party-ledger/?party=1&foo=1",
        "party-balance/?account_code=4a",
        "party-balance/?is_customer=1",
        "party-balance/?include_zero=yes",
        "party-balance/?page_size=501",
        "party-balance/?date_from=2026-3-1",
        "party-balance/?date_from=2026-04-01&date_to=2026-03-01",
        "party-balance/?party=0",
    ],
)
def test_api_rejects_bad_params(api_for, admin_a, data, query):
    assert api_for(admin_a).get(f"{BASE}/{query}").status_code == 400


def test_api_404s(api_for, admin_a, admin_b, company_b, data):
    api = api_for(admin_a)
    assert api.get(f"{BASE}/party-ledger/?party={10**12}").status_code == 404
    assert api.get(f"{BASE}/party-ledger/?party={data['a'].pk}&page=9").status_code == 404
    assert api.get(f"{BASE}/party-balance/?page=9").status_code == 404
    other = api_for(admin_b, company_b)
    assert other.get(f"{BASE}/party-ledger/?party={data['a'].pk}").status_code == 404


def test_api_write_methods_are_forbidden(api_for, admin_a, data):
    api = api_for(admin_a)
    for path in ("party-ledger/", "party-balance/"):
        assert api.post(f"{BASE}/{path}", {}, format="json").status_code == 403


def test_party_reports_use_the_heavy_throttle():
    for view in (PartyLedgerView, PartyBalanceView):
        assert view.throttle_scope == "report_heavy"
        assert view.throttle_rate_setting == "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE"


# ------------------------------------------- peticiones del frontend (sesión corta de backend)


def test_api_party_ledger_unknown_account_code_is_400_with_clear_message(api_for, admin_a, data):
    response = api_for(admin_a).get(f"{BASE}/party-ledger/?party={data['a'].pk}&account_code=999")
    assert response.status_code == 400
    assert response.data["detail"] == "No existe ninguna cuenta con el código 999."
    # Por id sigue siendo 404 (sin cambios de contrato).
    url = f"{BASE}/party-ledger/?party={data['a'].pk}&account={10**12}"
    assert api_for(admin_a).get(url).status_code == 404


def test_api_party_ledger_account_code_of_another_company_is_400(
    api_for, admin_a, admin_b, company_b, data
):
    """Una cuenta que solo existe en otra empresa: el mismo 400 que una inexistente."""
    with company_context(company_b):
        services.create_account(code="999", name="Solo en B", user=admin_b)
    response = api_for(admin_a).get(f"{BASE}/party-ledger/?party={data['a'].pk}&account_code=999")
    assert response.status_code == 400
    assert response.data["detail"] == "No existe ninguna cuenta con el código 999."


def test_api_party_balance_filtered_by_party(api_for, admin_a, data):
    url = f"{BASE}/party-balance/?party={data['b'].pk}&date_from=2026-01-01&date_to=2026-03-31"
    response = api_for(admin_a).get(url)
    assert response.status_code == 200, response.data
    body = response.data
    assert body["party"] == data["b"].pk
    assert [r["party"]["code"] for r in body["results"]] == ["B"]
    assert body["count"] == 1
    # Totales del tercero, no de todo el informe.
    assert body["totals"]["period_debit"] == "500"
    assert body["totals"]["period_credit"] == "800"
    assert body["totals"]["closing_credit"] == "300"


def test_api_party_balance_party_with_account_code_has_no_without_party(api_for, admin_a, data):
    url = f"{BASE}/party-balance/?party={data['a'].pk}&account_code=4"
    body = api_for(admin_a).get(url).data
    assert [r["party"]["code"] for r in body["results"]] == ["A"]
    assert body["without_party"] is None


def test_api_party_balance_party_without_lines(api_for, admin_a, data):
    api = api_for(admin_a)
    body = api.get(f"{BASE}/party-balance/?party={data['idle'].pk}").data
    assert body["results"] == [] and body["count"] == 0
    body = api.get(f"{BASE}/party-balance/?party={data['idle'].pk}&include_zero=true").data
    assert [r["party"]["code"] for r in body["results"]] == ["Z"]
    assert body["results"][0]["accounts"] == []


def test_api_party_balance_party_without_filter_keeps_contract(api_for, admin_a, data):
    url = f"{BASE}/party-balance/?date_from=2026-01-01&date_to=2026-03-31"
    body = api_for(admin_a).get(url).data
    assert body["party"] is None
    assert [r["party"]["code"] for r in body["results"]] == ["A", "B", "S"]


def test_api_party_balance_party_of_another_company_is_400(
    api_for, admin_a, admin_b, company_b, data
):
    with company_context(company_b):
        foreign = make_party(admin_b, "Cliente de B", code="FB")
    api = api_for(admin_a)
    unknown = api.get(f"{BASE}/party-balance/?party={10**12}")
    response = api.get(f"{BASE}/party-balance/?party={foreign.pk}")
    assert response.status_code == unknown.status_code == 400
    # El mismo mensaje: no revela si el id existe en otra empresa.
    assert response.data == unknown.data
    assert "Cliente de B" not in response.content.decode()
    # Y la empresa B no ve los terceros de A.
    other = api_for(admin_b, company_b)
    assert other.get(f"{BASE}/party-balance/?party={data['a'].pk}").status_code == 400


@pytest.mark.parametrize("value", ["x", "0", "-1", "1.0", " 1", f"{10**20}"])
def test_api_party_balance_rejects_bad_party(api_for, admin_a, data, value):
    response = api_for(admin_a).get(f"{BASE}/party-balance/", {"party": value})
    assert response.status_code == 400


def test_api_party_balance_repeated_party_is_400(api_for, admin_a, data):
    url = f"{BASE}/party-balance/?party={data['a'].pk}&party={data['b'].pk}"
    assert api_for(admin_a).get(url).status_code == 400


def test_party_balance_service_rejects_foreign_party(company_a, company_b, admin_b, data):
    with company_context(company_b), pytest.raises(reports.ReportError):
        reports.party_balance(user=admin_b, party=data["a"].pk)
