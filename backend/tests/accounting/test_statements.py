"""Balance y cuenta de resultados (función 9.2): reparto de cuentas en líneas, cuadre,
resultado del ejercicio, no compensación, comparación con el año anterior y API."""

import datetime
import random
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting import services, statement_layout, statements
from apps.accounting.chart_templates import load as load_template
from apps.accounting.models import FiscalYear
from apps.accounting.report_views import FinancialStatementsView
from apps.core.models import AuditLog, Role
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import PartyKind
from tests.conftest import company_host

from .helpers import line, post, reverse_entry

pytestmark = pytest.mark.django_db

D = Decimal
URL = "/api/accounting/reports/financial-statements/"
LAST_YEAR = datetime.date(2025, 6, 15)
THIS_YEAR = datetime.date(2026, 2, 10)
END_LAST_YEAR = datetime.date(2025, 12, 31)


class Books:
    """Contabilidad mínima: crea las cuentas al usarlas y asienta con dos líneas."""

    def __init__(self, company, user):
        self.company, self.user, self.accounts = company, user, {}

    def account(self, code, **extra):
        if code not in self.accounts:
            self.accounts[code] = services.create_account(
                code=code, name=f"Cuenta {code}", user=self.user, **extra
            )
        return self.accounts[code]

    def entry(self, *lines, date=THIS_YEAR):
        """``lines``: (código, importe) o (código, importe, tercero); positivo = Debe."""
        with company_context(self.company):
            return post(
                self.user,
                [
                    line(
                        self.account(code),
                        **{"debit" if D(amount) > 0 else "credit": str(abs(D(amount)))},
                        **({"party": party[0]} if party else {}),
                    )
                    for code, amount, *party in lines
                ],
                date=date,
            )

    def move(self, debit, credit, amount, **extra):
        return self.entry((debit, amount), (credit, -D(amount)), **extra)

    def report(self, year=2026):
        with company_context(self.company):
            return statements.financial_statements(user=self.user, fiscal_year=self.year(year).pk)

    def year(self, year):
        with company_context(self.company):
            return FiscalYear.objects.get(start_date__year=year)

    def first_year(self):
        with company_context(self.company):
            return FiscalYear.objects.order_by("start_date").first()


@pytest.fixture
def books(company_a, admin_a):
    return Books(company_a, admin_a)


def values(rows):
    return {item.row.ref: item.current.value for item in rows}


def shown(rows):
    """Líneas (sin sumas) con importe."""
    return {
        item.row.ref: item.current.value
        for item in rows
        if item.row.kind == statement_layout.LINE and item.current.value
    }


# ------------------------------------------------------------------ reparto de cuentas

LEAVES_WITHOUT_LINE = {"186", "187", "188", "4751", "4752", "585", "588"}


def _leaves():
    codes = {item.code for item in load_template().accounts}
    return sorted(c for c in codes if not any(o != c and o.startswith(c) for o in codes))


def test_every_official_account_has_a_line_except_the_documented_ones():
    tables = (
        statement_layout.GROSS,
        statement_layout.CONTRA,
        statement_layout.CREDIT,
        statement_layout.DEBIT_SIDE,
        statement_layout.CREDIT_SIDE,
        statement_layout.RESULT,
    )
    missing = {
        code
        for code in _leaves()
        if not code.startswith("13")
        and all(statement_layout.match(table, code)[0] is None for table in tables)
    }
    assert missing == LEAVES_WITHOUT_LINE


def test_tables_only_use_lines_that_exist_and_every_line_has_accounts():
    def lines(rows):
        return {row.ref for row in rows if row.kind == statement_layout.LINE}

    t = statement_layout
    assets = {*t.GROSS.values(), *t.CONTRA.values(), *t.DEBIT_SIDE.values()} - {None}
    credit = {*t.CREDIT.values(), *t.CREDIT_SIDE.values()} - {None}
    assert assets == lines(t.ASSETS)
    assert credit | {"CJ"} == lines(t.LIABILITIES)
    assert set(t.RESULT.values()) == lines(t.INCOME)
    assert all(code in t.CONTRA or code[:3] in t.CONTRA for code in t.SHARED_CONTRA)


def test_each_line_is_added_once_into_its_grand_total():
    for rows, top in (
        (statement_layout.ASSETS, "BZ"),
        (statement_layout.LIABILITIES, "DZ"),
        (statement_layout.INCOME, "XI"),
    ):
        by_ref = {row.ref: row for row in rows}
        assert len(by_ref) == len(rows)

        def leaves(ref, by_ref=by_ref):
            row = by_ref[ref]
            return [ref] if not row.adds else [x for part in row.adds for x in leaves(part)]

        reached = sorted(leaves(top))
        if top == "XI":
            # XB es informativo dentro de la cascada: TA llega por XB, RA y RB por XC.
            assert reached.count("TA") == 1
        assert reached == sorted(row.ref for row in rows if row.kind == statement_layout.LINE)


@pytest.mark.parametrize(
    ("code", "amount", "statement", "ref", "expected"),
    [
        ("2181", 100, "assets", "AE", 100),
        ("2182", 100, "assets", "AH", 100),
        ("245", 100, "assets", "AN", 100),
        ("2441", 100, "assets", "AM", 100),
        ("2394", 100, "assets", "AL", 100),
        ("4091", 100, "assets", "BH", 100),
        ("4111", 100, "assets", "BI", 100),
        ("478", 100, "assets", "BU", 100),
        ("4498", 100, "assets", "BJ", 100),
        ("4498", -100, "liabilities", "DK", 100),
        ("465", 100, "assets", "BJ", 100),
        ("465", -100, "liabilities", "DM", 100),
        ("185", -100, "liabilities", "DM", 100),
        ("521", 100, "assets", "BS", 100),
        ("521", -100, "liabilities", "DR", 100),
        ("565", -100, "liabilities", "DQ", 100),
        ("4998", -100, "liabilities", "DH", 100),
        ("4991", -100, "liabilities", "DN", 100),
        ("4191", -100, "liabilities", "DI", 100),
        ("4011", -100, "liabilities", "DJ", 100),
        ("1013", -100, "liabilities", "CA", 100),
        ("109", 100, "liabilities", "CB", -100),
        ("129", 100, "liabilities", "CH", -100),
        ("2845", -100, "assets", "AN", -100),
        ("6031", 100, "income", "RB", -100),
        ("6031", -100, "income", "RB", 100),
        ("7019", 100, "income", "TA", -100),
        ("619", -100, "income", "RG", 100),
        ("797", -100, "income", "TL", 100),
        ("798", -100, "income", "TJ", 100),
        ("891", 100, "income", "RS", -100),
    ],
)
def test_account_goes_to_its_line(books, code, amount, statement, ref, expected):
    other = "1011" if not code.startswith("10") else "521"
    books.entry((code, amount), (other, -amount))
    report = books.report()
    assert values(getattr(report, statement))[ref] == expected
    assert report.checks.difference == 0
    assert report.unassigned == []


# -------------------------------------------------------------------- balance completo


def test_balance_and_income_of_a_small_company(books):
    books.move("521", "1013", 10_000)
    books.move("2441", "521", 3_000)
    books.move("601", "4011", 4_000)
    books.move("4111", "701", 9_000)
    books.move("6031", "31", 500)
    books.move("31", "6031", 1_500)
    books.move("661", "422", 1_200)
    books.move("6813", "2844", 600)
    books.move("671", "521", 100)
    books.move("891", "441", 700)
    report = books.report()

    assert shown(report.income) == {
        **{"TA": 9_000, "RA": -4_000, "RB": 1_000, "RK": -1_200},
        **{"RL": -600, "RM": -100, "RS": -700},
    }
    income = values(report.income)
    assert [income[ref] for ref in ("XA", "XB", "XC", "XD", "XE", "XF", "XG", "XH", "XI")] == [
        *(6_000, 9_000, 6_000, 4_800, 4_200, -100, 4_100, 0, 3_400),
    ]
    assert shown(report.assets) == {"AM": 2_400, "BB": 1_000, "BI": 9_000, "BS": 6_900}
    material = next(item for item in report.assets if item.row.ref == "AM")
    assert (material.current.gross, material.current.contra) == (3_000, 600)
    assert shown(report.liabilities) == {"CA": 10_000, "CJ": 3_400, "DJ": 4_000, "DK": 1_900}
    assert values(report.assets)["BZ"] == values(report.liabilities)["DZ"] == 19_300
    assert [a.code for a in material.accounts] == ["2441", "2844"]


def test_empty_year(books):
    books.move("521", "1013", 100)
    reversed_entry = books.move("521", "701", 40)
    with company_context(books.company):
        reverse_entry(reversed_entry, date=THIS_YEAR, user=books.user)
    report = books.report()
    assert values(report.income)["XI"] == 0
    # Una cuenta cuyos movimientos se anulan no se lista en su línea.
    assert next(i for i in report.income if i.row.ref == "TA").accounts == []


# ------------------------------------------------------ resultado y ejercicio anterior


def test_unclosed_previous_result_goes_to_retained_earnings(books):
    books.move("521", "701", 1_000, date=LAST_YEAR)
    books.move("601", "521", 300)
    report = books.report()
    credit = values(report.liabilities)
    assert (credit["CH"], credit["CJ"]) == (1_000, -300)
    assert report.checks.pending_result == 1_000
    assert report.checks.difference == 0
    before = {i.row.ref: i.previous.value for i in report.liabilities}
    assert (before["CH"], before["CJ"], before["DZ"]) == (0, 1_000, 1_000)
    assert report.previous_checks.pending_result == 0


def test_closing_the_accounts_does_not_change_the_statements(books):
    books.move("521", "701", 1_000, date=LAST_YEAR)
    books.move("601", "521", 300, date=LAST_YEAR)
    open_ = books.report(2025)
    books.entry(("701", 1_000), ("601", -300), ("131", -700), date=END_LAST_YEAR)
    closed = books.report(2025)
    for rows in ("assets", "liabilities", "income"):
        assert values(getattr(closed, rows)) == values(getattr(open_, rows))
    assert values(closed.liabilities)["CJ"] == 700
    assert closed.checks.pending_result == 0
    # El año siguiente, sin repartir, es un resultado anterior y no el del ejercicio.
    books.move("521", "701", 50)
    following = books.report()
    credit = values(following.liabilities)
    assert (credit["CH"], credit["CJ"]) == (700, 50)
    # Repartido: ya no queda nada pendiente.
    books.entry(("131", 700), ("111", -70), ("121", -630))
    applied = books.report()
    credit = values(applied.liabilities)
    assert (credit["CF"], credit["CH"], credit["CJ"]) == (70, 630, 50)
    assert applied.checks.pending_result == 0


def test_reversed_closing_entry_restores_the_same_statements(books):
    books.move("521", "701", 1_000, date=LAST_YEAR)
    closing = books.entry(("701", 1_000), ("131", -1_000), date=END_LAST_YEAR)
    with company_context(books.company):
        reverse_entry(closing, date=END_LAST_YEAR, user=books.user)
    report = books.report(2025)
    assert values(report.income)["XI"] == values(report.liabilities)["CJ"] == 1_000
    assert report.checks.pending_result == 0


def test_intermediate_balances_of_class_13_are_closing_entries(books):
    books.move("521", "701", 1_000)
    books.entry(("701", 1_000), ("132", -1_000))
    books.move("132", "131", 1_000)
    report = books.report()
    assert values(report.income)["XA"] == 1_000
    assert values(report.liabilities)["CJ"] == 1_000
    assert report.checks.pending_result == 0


def test_opening_entry_with_class_13_is_not_a_closing_entry(books):
    """Una empresa que empieza a mitad de año trae resultados del año y la 13 anterior."""
    books.entry(("521", 1_500), ("1013", -1_000), ("131", -200), ("701", -300))
    report = books.report()
    credit = values(report.liabilities)
    assert values(report.income)["XI"] == credit["CJ"] == 300
    assert credit["CH"] == report.checks.pending_result == 200
    assert report.checks.difference == 0


def _partial(books, entry, allocations):
    with company_context(books.company):
        reverse_entry(
            entry,
            date=entry.date,
            user=books.user,
            allocations={key: D(value) for key, value in allocations.items()},
        )


def test_partial_correction_of_a_closing_entry_is_also_closing(books):
    """La corrección parcial no toca la 13: hereda la clase de su original."""
    books.move("521", "701", 1_000)
    books.move("601", "521", 300)
    closing = books.entry(("701", 1_000), ("601", -300), ("131", -700))
    _partial(books, closing, {1: 300, 2: 300})
    report = books.report()
    income = values(report.income)
    assert (income["TA"], income["RA"], income["XI"]) == (1_000, -300, 700)
    assert report.checks.pending_result == 0
    assert [entry.id for entry in report.closing_entries] == [closing.pk]


def test_partial_correction_of_an_opening_entry_is_not_closing(books):
    opening = books.entry(
        ("521", 1_500), ("601", 100), ("1013", -1_000), ("131", -300), ("701", -300)
    )
    _partial(books, opening, {2: 100, 4: 100})
    report = books.report()
    assert values(report.income)["XI"] == 300
    assert values(report.liabilities)["CH"] == 200
    assert report.closing_entries == []


@pytest.mark.parametrize(
    "lines",
    [
        [("701", 1_000), ("121", -1_000)],
        [("701", 1_000), ("441", -200), ("131", -800)],
    ],
)
def test_entries_that_mix_result_and_equity_are_reported(books, lines):
    books.move("521", "701", 1_000)
    mixed = books.entry(*lines)
    report = books.report()
    assert [(e.id, e.number) for e in report.mixed_entries] == [(mixed.pk, _number(books, mixed))]
    assert report.closing_entries == []
    # Anulado del todo, deja de citarse.
    with company_context(books.company):
        reverse_entry(mixed, date=THIS_YEAR, user=books.user)
    assert books.report().mixed_entries == []


def _number(books, entry):
    with company_context(books.company):
        return entry.number


def test_result_applied_within_its_own_year_still_balances(books):
    """Empresario individual que pasa el resultado a la 103 el mismo 31 de diciembre."""
    books.move("521", "701", 1_000)
    books.move("701", "131", 1_000)
    books.move("131", "103", 1_000)
    report = books.report()
    credit = values(report.liabilities)
    assert (credit["CA"], credit["CJ"], credit["CH"]) == (1_000, 1_000, -1_000)
    assert report.checks.pending_result == -1_000
    assert report.checks.difference == 0


def test_previous_column_equals_the_previous_report(books):
    books.move("521", "1013", 5_000, date=LAST_YEAR)
    books.move("4111", "701", 800, date=LAST_YEAR)
    books.move("521", "4111", 800)
    previous, current = books.report(2025), books.report()
    for rows in ("assets", "liabilities", "income"):
        assert {i.row.ref: i.previous.value for i in getattr(current, rows)} == values(
            getattr(previous, rows)
        )


# ---------------------------------------------------------------------- no compensación


def test_opposite_balances_are_not_offset(books):
    books.move("521", "1013", 1_000)
    books.move("4452", "521", 100)
    books.move("521", "4431", 250)
    books.move("522", "521", 50)
    books.move("521", "523", 80)
    report = books.report()
    assets, credit = values(report.assets), values(report.liabilities)
    assert (assets["BJ"], credit["DK"]) == (100, 250)
    assert (assets["BS"], credit["DR"]) == (1_230, 80)


def _party(books, name, **extra):
    with company_context(books.company):
        return party_services.create_party(
            user=books.user, name=name, kind=PartyKind.COMPANY, **extra
        )


def test_accounts_by_party_are_split_by_party(books):
    first, second = (_party(books, c, is_supplier=True) for c in ("P1", "P2"))
    with company_context(books.company):
        books.account("4711", requires_party=True)
    books.entry(("4711", 300, first), ("521", -300))
    books.entry(("521", 120), ("4711", -120, second))
    report = books.report()
    assert values(report.assets)["BJ"] == 300
    assert values(report.liabilities)["DM"] == 120
    assert report.checks.difference == 0


def test_customers_in_credit_and_suppliers_in_debit_are_reported(books):
    good, bad = (_party(books, c, is_customer=True, is_supplier=True) for c in ("C1", "C2"))
    with company_context(books.company):
        for code in ("4111", "4011"):
            books.account(code, requires_party=True)
    books.entry(("4111", 500, good), ("701", -500))
    books.entry(("521", 90), ("4111", -90, bad))
    books.entry(("601", 400), ("4011", -400, good))
    books.entry(("4011", 60, bad), ("521", -60))
    report = books.report()
    assert values(report.assets)["BI"] == 410
    assert values(report.liabilities)["DJ"] == 340
    assert report.checks.customers_in_credit == 90
    assert report.checks.suppliers_in_debit == 60


# ------------------------------------------------------------------- cuentas sin línea


def test_accounts_without_line_are_listed_and_explain_the_difference(books):
    books.move("521", "1013", 1_000)
    books.move("585", "521", 200)
    books.move("60", "521", 30)
    report = books.report()
    assert [(u.code, u.reason, u.current) for u in report.unassigned] == [
        ("585", statements.NO_LINE, 200),
        ("60", statements.NO_LINE, 30),
    ]
    assert report.checks.difference == -230
    assert values(report.liabilities)["CJ"] == values(report.income)["XI"] == 0


def test_cash_in_credit_is_not_hidden(books):
    books.move("601", "571", 70)
    report = books.report()
    assert [(u.code, u.reason, u.current) for u in report.unassigned] == [
        ("571", statements.WRONG_SIDE, -70)
    ]
    assert report.checks.difference == 70


def test_class_9_is_ignored_while_it_balances(books):
    books.move("901", "911", 500)
    report = books.report()
    assert report.unassigned == [] and report.checks.difference == 0
    books.move("901", "521", 5)
    assert {u.code for u in books.report().unassigned} == {"901", "911"}
    assert books.report().checks.difference == -5


# ------------------------------------------------------- deterioros de varias líneas


def test_shared_impairment_follows_the_asset_in_use(books):
    books.move("2191", "1013", 1_000)
    books.move("6913", "2919", 100)
    report = books.report()
    assert values(report.assets)["AE"] == 900
    assert report.shared_accounts == []
    # Con bienes en dos líneas no se puede saber: la de mayor importe, y se avisa.
    books.move("2193", "1013", 400)
    assets = values(books.report().assets)
    assert (assets["AE"], assets["AF"], assets["AH"]) == (900, 400, 0)
    assert books.report().shared_accounts == ["2919"]


def test_shared_impairment_of_the_previous_year_uses_its_own_assets(books):
    books.move("2191", "1013", 1_000, date=LAST_YEAR)
    books.move("6913", "2919", 100, date=LAST_YEAR)
    books.move("2193", "1013", 5_000)
    previous = {i.row.ref: i.previous.value for i in books.report().assets}
    assert previous == values(books.report(2025).assets)
    assert previous["AE"] == 900


def test_shared_depreciation_matches_the_twin_account_of_the_chart(books):
    books.move("2181", "1013", 1_000)
    with company_context(books.company):
        books.account("2182")
    books.move("6812", "28182", 100)
    report = books.report()
    assert (values(report.assets)["AE"], values(report.assets)["AH"]) == (1_000, -100)
    assert report.shared_accounts == []


def test_shared_impairment_with_matching_subaccount(books):
    books.move("2191", "1013", 1_000)
    books.move("2193", "1013", 400)
    books.move("6913", "29193", 100)
    report = books.report()
    assert values(report.assets)["AF"] == 300
    assert report.shared_accounts == []


# --------------------------------------------------------------------------- invariantes


@pytest.mark.parametrize("seed", range(6))
def test_random_books_always_explain_their_difference(books, seed):
    rng = random.Random(seed)  # noqa: S311
    # Sin subcuentas unas de otras: una cuenta con movimientos no las admite.
    odd = ["10", "60", "29", "901", "571", "131"]
    codes = odd + [c for c in rng.sample(_leaves(), 45) if not c.startswith(tuple(odd))]
    for _ in range(45):
        debit, credit = rng.sample(codes, 2)
        date = rng.choice([LAST_YEAR, END_LAST_YEAR, THIS_YEAR])
        books.move(debit, credit, rng.randint(1, 10**9), date=date)
    report = books.report()
    for checks, key in ((report.checks, "current"), (report.previous_checks, "previous")):
        assert checks.difference == -sum(getattr(u, key) for u in report.unassigned)
    result = next(i for i in report.income if i.row.ref == "XI")
    year = next(i for i in report.liabilities if i.row.ref == "CJ")
    assert (year.current.value, year.previous.value) == (
        result.current.value,
        result.previous.value,
    )
    for item in (*report.assets, *report.income):
        if item.row.kind == statement_layout.LINE:
            for key in ("current", "previous"):
                total = sum(getattr(a, key).value for a in item.accounts)
                assert total == getattr(item, key).value


# ---------------------------------------------------------------------------------- API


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


def test_api_response(books, api):
    books.move("521", "1013", 1_000, date=LAST_YEAR)
    books.move("521", "701", 250)
    with company_context(books.company):
        audits = AuditLog.objects.count()
    response = api.get(f"{URL}?fiscal_year={books.year(2026).pk}&language=fr")
    assert response.status_code == 200, response.content
    data = response.json()
    assert data["currency"] == "XAF"
    assert (data["date_from"], data["date_to"]) == ("2026-01-01", "2026-12-31")
    assert data["fiscal_year"]["months"] == 12
    assert data["previous_fiscal_year"]["end_date"] == "2025-12-31"
    assert data["provisional"] is True
    assert data["company"]["name"] == books.company.name
    bank = next(r for r in data["assets"] if r["ref"] == "BS")
    assert bank["label"].startswith("Banques")
    assert bank == {
        **{"ref": "BS", "kind": "line", "label": bank["label"], "sign": ""},
        **{"gross": "1250", "depreciation": "0", "amount": "1250", "previous": "1000"},
        "accounts": [
            {
                **{"account": books.accounts["521"].pk, "code": "521", "name": "Cuenta 521"},
                **{"gross": "1250", "depreciation": "0", "amount": "1250", "previous": "1000"},
            }
        ],
    }
    assert next(r for r in data["income"] if r["ref"] == "XI")["amount"] == "250"
    assert data["checks"] == {
        **{"difference": "0", "pending_result": "0"},
        **{"customers_in_credit": "0", "suppliers_in_debit": "0", "cash_difference": "0"},
    }
    flows = {r["ref"]: (r["amount"], r["previous"]) for r in data["cash_flows"]}
    assert (flows["ZA"], flows["FA"], flows["ZH"]) == (
        ("1000", "0"),
        ("250", "0"),
        ("1250", "1000"),
    )
    assert data["cash_entries"] == []
    with company_context(books.company):
        assert AuditLog.objects.count() == audits


def test_api_without_previous_year(books, api):
    first = books.first_year()
    books.move("521", "701", 250, date=first.end_date)
    data = api.get(f"{URL}?fiscal_year={first.pk}").json()
    assert data["previous_fiscal_year"] is None and data["previous_checks"] is None
    assert {r["previous"] for r in data["assets"]} == {None}
    assert next(r for r in data["assets"] if r["ref"] == "BZ")["amount"] == "250"


@pytest.mark.parametrize(
    "query",
    ["", "fiscal_year=x", "fiscal_year=0", "fiscal_year=1&language=de", "fiscal_year=1&a=1"],
)
def test_api_rejects_bad_parameters(api, query):
    assert api.get(f"{URL}?{query}").status_code == 400


def test_api_other_company_year_is_not_found(books, api, company_b, admin_b):
    other = Books(company_b, admin_b)
    other.move("521", "701", 999)
    foreign = api.get(f"{URL}?fiscal_year={other.year(2026).pk}")
    missing = api.get(f"{URL}?fiscal_year=999999999")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


def test_api_figures_do_not_mix_companies(books, api, company_b, admin_b):
    books.move("521", "701", 100)
    Books(company_b, admin_b).move("521", "701", 999)
    data = api.get(f"{URL}?fiscal_year={books.year(2026).pk}").json()
    assert next(r for r in data["assets"] if r["ref"] == "BZ")["amount"] == "100"


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_api_same_roles_as_the_other_reports(books, company_a, user_with_role, client_for, role):
    books.move("521", "701", 100)
    client = _client(client_for, user_with_role(role), company_a)
    url = f"{URL}?fiscal_year={books.year(2026).pk}"
    assert client.get(url).status_code == 200
    assert client.post(url).status_code == 403


def test_api_denies_non_members(books, company_a, admin_b, client_for):
    books.move("521", "701", 100)
    client = _client(client_for, admin_b, company_a)
    assert client.get(f"{URL}?fiscal_year={books.year(2026).pk}").status_code == 403


def test_api_query_count_does_not_grow_with_the_books(books, api):
    books.move("521", "701", 100)
    books.move("2441", "521", 10)  # sin inversiones, los flujos se ahorran dos consultas por año
    url = f"{URL}?fiscal_year={books.year(2026).pk}"

    def count():
        with CaptureQueriesContext(
            connection,
        ) as queries:
            assert api.get(url).status_code == 200
        return len(queries)

    count()
    before = count()
    for code in ("601", "4111", "4011", "2441", "571", "661"):
        books.move("521", code, 10)
    assert count() == before


def test_uses_the_heavy_throttle():
    assert FinancialStatementsView.throttle_scope == "report_heavy"
    assert FinancialStatementsView.throttle_rate_setting == "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE"
