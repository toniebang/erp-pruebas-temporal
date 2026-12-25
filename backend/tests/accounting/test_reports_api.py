"""API de informes (/api/accounting/reports/): permisos, parámetros, formato,
paginación, aislamiento entre empresas y número de consultas.

Los cálculos están en test_reports_services.py; aquí se comprueba la traducción HTTP.
"""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.accounting import services
from apps.core.models import AuditLog, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import line, post, simple_entry
from .report_data import EXPECTED_TOTALS, build_books, make_chart

pytestmark = pytest.mark.django_db

BASE = "/api/accounting/reports"
PERIOD = "date_from=2026-01-01&date_to=2026-03-31"
REPORTS = {
    "general-journal": f"{BASE}/general-journal/?{PERIOD}",
    "centralization": f"{BASE}/centralization/?{PERIOD}",
    "ledger": f"{BASE}/ledger/?{PERIOD}&account_code=571",
    "trial-balance": f"{BASE}/trial-balance/?{PERIOD}",
}


@pytest.fixture
def books(company_a, admin_a):
    return build_books(company_a, admin_a)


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
    return response.json()


# --------------------------------------------------------------------------- permisos


@pytest.mark.parametrize("report", list(REPORTS))
@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER])
def test_every_role_can_read_every_report(
    books, company_a, admin_a, user_with_role, client_for, role, report
):
    user = admin_a if role == Role.ADMIN else user_with_role(role)
    assert _client(client_for, user, company_a).get(REPORTS[report]).status_code == 200


@pytest.mark.parametrize("report", list(REPORTS))
def test_head_is_allowed(books, company_a, user_with_role, client_for, report):
    client = _client(client_for, user_with_role(Role.VIEWER), company_a)
    assert client.head(REPORTS[report]).status_code == 200


@pytest.mark.parametrize("report", list(REPORTS))
def test_without_membership_gets_403(books, company_a, admin_b, client_for, report):
    response = _client(client_for, admin_b, company_a).get(REPORTS[report])
    assert response.status_code == 403
    assert response.json() == {"detail": "No tienes acceso a esta empresa."}


@pytest.mark.parametrize("report", list(REPORTS))
def test_anonymous_gets_401(company_a, report):
    client = APIClient()
    client.credentials(HTTP_HOST=company_host(company_a))
    assert client.get(REPORTS[report]).status_code == 401


@pytest.mark.parametrize("report", list(REPORTS))
def test_without_company_host_gets_401(admin_a, client_for, report):
    """Sin Host de empresa (antes: sin cabecera X-Company, 400): ningún token vale."""
    assert client_for(admin_a).get(REPORTS[report]).status_code == 401


@pytest.mark.parametrize("report", list(REPORTS))
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete", "options"])
def test_other_methods_are_denied(books, api, company_a, report, method):
    with company_context(company_a):
        before = AuditLog.objects.count()
    response = getattr(api, method)(REPORTS[report], {}, format="json")
    assert response.status_code == 403
    with company_context(company_a):
        assert AuditLog.objects.count() == before


def test_inactive_membership_is_denied(books, company_a, user_with_role, client_for):
    user = user_with_role(Role.VIEWER)
    user.memberships.update(is_active=False)
    assert _client(client_for, user, company_a).get(REPORTS["trial-balance"]).status_code == 403


# --------------------------------------------------------------------------- parámetros


@pytest.mark.parametrize("report", list(REPORTS))
def test_unknown_parameter_is_rejected(api, report):
    data = _get(api, REPORTS[report] + "&foo=1", status=400)
    assert data == {
        "foo": ["Parámetro no admitido."],
        "error_codes": {"foo": ["unknown_parameter"]},
    }


@pytest.mark.parametrize("report", list(REPORTS))
def test_repeated_parameter_is_rejected(api, report):
    data = _get(api, REPORTS[report] + "&date_to=2026-02-01", status=400)
    assert data == {
        "date_to": ["Parámetro repetido."],
        "error_codes": {"date_to": ["repeated_parameter"]},
    }


@pytest.mark.parametrize("value", ["2026-02-30", "31/03/2026", "hoy", "2026-13-01", ""])
@pytest.mark.parametrize("report", list(REPORTS))
def test_invalid_date_is_rejected_with_readable_message(api, report, value):
    url = REPORTS[report].replace("date_to=2026-03-31", f"date_to={value}")
    data = _get(api, url, status=400)
    assert data == {
        "error_codes": {"date_to": ["invalid"]},
        "date_to": ["Fecha no válida: usa el formato AAAA-MM-DD (p. ej. 2026-03-31)."],
    }


@pytest.mark.parametrize("report", list(REPORTS))
def test_date_from_after_date_to_is_rejected(api, report):
    url = REPORTS[report].replace("date_from=2026-01-01", "date_from=2026-04-01")
    data = _get(api, url, status=400)
    assert data == {
        "code": "invalid_range",
        "field": "date_to",
        "detail": "La fecha inicial (date_from) no puede ser posterior a la final (date_to).",
    }


def test_default_period_is_current_year_until_today(api, company_a, admin_a):
    with company_context(company_a):
        today = services.today()
    data = _get(api, f"{BASE}/trial-balance/")
    assert data["date_to"] == today.isoformat()
    assert data["date_from"] == today.replace(month=1, day=1).isoformat()
    data = _get(api, f"{BASE}/general-journal/?date_to=2025-05-10")
    assert (data["date_from"], data["date_to"]) == ("2025-01-01", "2025-05-10")


def test_only_date_from_after_today_is_rejected(api):
    _get(api, f"{BASE}/centralization/?date_from=2999-01-01", status=400)


@pytest.mark.parametrize(
    "query, field",
    [
        ("order=journal", "order"),
        ("page=0", "page"),
        ("page=abc", "page"),
        ("page_size=0", "page_size"),
        ("page_size=101", "page_size"),
    ],
)
def test_general_journal_rejects_bad_parameters(api, query, field):
    assert field in _get(api, f"{BASE}/general-journal/?{query}", status=400)


@pytest.mark.parametrize(
    "query, field",
    [
        ("include_zero=yes", "include_zero"),
        ("include_zero=1", "include_zero"),
        ("max_level=0", "max_level"),
        ("max_level=21", "max_level"),
        ("max_level=x", "max_level"),
    ],
)
def test_trial_balance_rejects_bad_parameters(api, query, field):
    assert field in _get(api, f"{BASE}/trial-balance/?{query}", status=400)


@pytest.mark.parametrize(
    "query",
    ["", "account=1&account_code=571", "account=0", "account_code=57a", "page_size=501"],
)
def test_ledger_rejects_bad_parameters(api, query):
    _get(api, f"{BASE}/ledger/?{query}", status=400)


# --------------------------------------------------------------------------- formato


def test_general_journal_response(books, api):
    data = _get(api, f"{BASE}/general-journal/?{PERIOD}&page_size=2")
    assert {k: data[k] for k in ("date_from", "date_to", "currency", "order")} == {
        "date_from": "2026-01-01",
        "date_to": "2026-03-31",
        "currency": "XAF",
        "order": "date",
    }
    assert (data["count"], data["page"], data["page_size"], data["num_pages"]) == (7, 1, 2, 4)
    assert data["totals"] == {"debit": "7700", "credit": "7700"}  # netos del storno
    first = data["results"][0]
    assert first["number"] == "VEN-2026-000001"
    assert first["journal_code"] == "VEN"
    assert first["date"] == "2026-01-01"
    assert first["document_date"] is None
    assert first["lines"][0] == {
        "line_no": 1,
        "account": books["accounts"]["521"].pk,
        "account_code": "521",
        "account_name": "Bancos locales",
        "debit": "5000",
        "credit": "0",
        "description": "",
    }


def test_general_journal_order_by_registration(books, api):
    data = _get(api, f"{BASE}/general-journal/?{PERIOD}&order=registration")
    numbers = [e["registration_number"] for e in data["results"]]
    assert numbers == sorted(numbers) and len(numbers) == 7


def test_general_journal_page_out_of_range_gives_404(books, api):
    _get(api, f"{BASE}/general-journal/?{PERIOD}&page=4&page_size=2")
    data = _get(api, f"{BASE}/general-journal/?{PERIOD}&page=5&page_size=2", status=404)
    assert data == {"detail": "La página 5 no existe: hay 4."}


def test_empty_company_first_page_is_valid(api):
    data = _get(api, f"{BASE}/general-journal/?{PERIOD}")
    assert (data["count"], data["num_pages"], data["results"]) == (0, 1, [])
    _get(api, f"{BASE}/general-journal/?{PERIOD}&page=2", status=404)


def test_centralization_response(books, api, company_a):
    data = _get(api, REPORTS["centralization"])
    feb = data["months"][1]
    assert (feb["year"], feb["month"]) == (2026, 2)
    assert feb["journals"][0] == {
        "journal": books["journals"]["BAN"].pk,
        "journal_code": "BAN",
        "journal_name": "Banco",
        "journal_is_active": False,
        "debit": "2000",
        "credit": "2000",
    }
    assert feb["totals"] == {"debit": "1700", "credit": "1700"}  # 2000 − 300 del storno
    assert data["totals"] == {"debit": "7700", "credit": "7700"}
    assert [j["journal_code"] for j in data["journals"]] == ["BAN", "OD", "VEN"]


def test_ledger_response(books, api):
    data = _get(api, REPORTS["ledger"])
    assert data["account"] == {
        "id": books["accounts"]["571"].pk,
        "code": "571",
        "name": "Caja sede",
        "is_active": True,
        "is_leaf": True,
    }
    assert (data["opening_balance"], data["closing_balance"]) == ("-1000", "300")
    assert data["totals"] == {"debit": "2000", "credit": "700"}
    assert data["count"] == 4
    first = data["results"][0]
    assert {k: first[k] for k in ("entry_number", "journal_code", "debit", "balance")} == {
        "entry_number": "BAN-2026-000001",
        "journal_code": "BAN",
        "debit": "2000",
        "balance": "1000",
    }


def test_ledger_by_account_id(books, api):
    by_id = _get(api, f"{BASE}/ledger/?{PERIOD}&account={books['accounts']['571'].pk}")
    assert by_id == _get(api, REPORTS["ledger"])


def test_ledger_running_balance_across_pages(books, api):
    url = f"{BASE}/ledger/?{PERIOD}&account_code=6"
    full = _get(api, url)["results"]
    paged = []
    for page in (1, 2, 3):
        paged += _get(api, f"{url}&page={page}&page_size=2")["results"]
    assert paged == full
    assert [r["balance"] for r in paged] == ["1300", "1000", "1400", "1000", "1700"]
    assert {r["account_code"] for r in paged} == {"6011", "6012", "6013"}
    _get(api, f"{url}&page=4&page_size=2", status=404)


def test_ledger_unknown_account_gives_404(books, api):
    _get(api, f"{BASE}/ledger/?account_code=999", status=404)
    _get(api, f"{BASE}/ledger/?account=999999999", status=404)


def test_trial_balance_response(books, api):
    data = _get(api, REPORTS["trial-balance"])
    totals = data["totals"]
    assert tuple(totals.values()) == EXPECTED_TOTALS
    rows = {r["code"]: r for r in data["rows"]}
    assert rows["6"] == {
        "account": books["accounts"]["6"].pk,
        "code": "6",
        "name": "Gastos",
        "level": 1,
        "depth": 1,
        "is_leaf": False,
        "is_active": True,
        "allows_posting": True,
        "opening_debit": "1000",
        "opening_credit": "0",
        "period_debit": "700",
        "period_credit": "0",
        "closing_debit": "1700",
        "closing_credit": "0",
    }
    assert "8" not in rows and data["include_zero"] is False and data["max_level"] is None


def test_trial_balance_include_zero_and_max_level(books, api):
    full = _get(api, REPORTS["trial-balance"] + "&include_zero=true")
    assert "8" in {r["code"] for r in full["rows"]} and full["include_zero"] is True
    explicit_false = _get(api, REPORTS["trial-balance"] + "&include_zero=false")
    assert "8" not in {r["code"] for r in explicit_false["rows"]}
    level2 = _get(api, REPORTS["trial-balance"] + "&max_level=2")
    assert [r["code"] for r in level2["rows"]] == ["5", "52", "57", "6", "60", "7", "70"]
    assert level2["totals"] == full["totals"] and level2["max_level"] == 2


def test_trial_balance_accounts_with_movement(books, api):
    """KPI de la pantalla: cuentas contabilizadas con saldo inicial o líneas en el
    periodo, sin contar las de agrupación y sin depender de los filtros de filas."""
    default = _get(api, REPORTS["trial-balance"])
    leaves = [r for r in default["rows"] if r["is_leaf"]]
    assert default["accounts_with_movement"] == len(leaves) > 0
    for query in ("&include_zero=true", "&max_level=1", "&max_level=2"):
        other = _get(api, REPORTS["trial-balance"] + query)
        assert other["accounts_with_movement"] == default["accounts_with_movement"]


def test_trial_balance_accounts_with_movement_empty_company(api):
    assert _get(api, REPORTS["trial-balance"])["accounts_with_movement"] == 0


def test_reports_leave_no_audit_records(books, api, company_a):
    with company_context(company_a):
        before = AuditLog.objects.count()
    for url in REPORTS.values():
        _get(api, url)
    with company_context(company_a):
        assert AuditLog.objects.count() == before


def test_entries_list_order_parameter(books, client_for, admin_a, company_a):
    api = _client(client_for, admin_a, company_a)
    base = "/api/accounting/entries/?date_from=2026-01-01&date_to=2026-03-31"
    by_registration = [
        e["registration_number"] for e in _get(api, f"{base}&order=registration")["results"]
    ]
    assert by_registration == sorted(by_registration)
    by_date = [
        (e["date"], e["registration_number"]) for e in _get(api, f"{base}&order=date")["results"]
    ]
    assert by_date == sorted(by_date)
    assert by_date != sorted(by_date, key=lambda x: x[1])
    _get(api, f"{base}&order=journal", status=400)


# --------------------------------------------------------------------------- aislamiento


@pytest.fixture
def books_b(company_b, admin_b):
    """Empresa B con las mismas cuentas (mismos códigos) y asientos distintos."""
    with company_context(company_b):
        acc = make_chart(
            admin_b,
            [
                ("5", "Fin. B"),
                ("571", "Caja B"),
                ("6", "Gastos B"),
                ("601", "Compras B"),
                ("999", "Solo en B"),
            ],
        )
        for _ in range(3):
            post(
                admin_b,
                [line(acc["601"], debit="777777"), line(acc["571"], credit="777777")],
                date=datetime.date(2026, 2, 15),
            )
    return acc


@pytest.mark.parametrize("report", list(REPORTS))
def test_company_b_data_never_appears_in_company_a(books, books_b, api, report):
    body = api.get(REPORTS[report]).content.decode()
    assert "777777" not in body and "Caja B" not in body and "Gastos B" not in body
    for account in books_b.values():
        assert f'"account":{account.pk},' not in body.replace(" ", "")


def test_company_a_reports_unchanged_by_company_b(books, api, company_b, admin_b):
    before = {name: _get(api, url) for name, url in REPORTS.items()}
    with company_context(company_b):
        acc = make_chart(admin_b, [("571", "Caja B"), ("601", "Compras B")])
        simple_entry(admin_b, acc["601"], acc["571"], amount="5", date=datetime.date(2026, 3, 1))
    assert {name: _get(api, url) for name, url in REPORTS.items()} == before


def test_ledger_of_another_company_account_gives_404(books, books_b, api):
    _get(api, f"{BASE}/ledger/?account={books_b['571'].pk}", status=404)
    _get(api, f"{BASE}/ledger/?account={books_b['999'].pk}", status=404)
    _get(api, f"{BASE}/ledger/?account_code=999", status=404)


def test_company_b_sees_only_its_own_data(books, books_b, company_b, admin_b, client_for):
    api_b = _client(client_for, admin_b, company_b)
    data = _get(api_b, REPORTS["trial-balance"])
    assert [r["code"] for r in data["rows"]] == ["5", "571", "6", "601"]
    assert data["totals"]["period_debit"] == "2333331"
    ledger = _get(api_b, REPORTS["ledger"])
    assert ledger["account"]["id"] == books_b["571"].pk and ledger["count"] == 3


# --------------------------------------------------------------------- número de consultas


def _count(api, url):
    with CaptureQueriesContext(connection) as ctx:
        _get(api, url)
    return len(ctx.captured_queries)


@pytest.mark.parametrize(
    "url",
    [
        f"{BASE}/general-journal/?{PERIOD}&page_size=100",
        f"{BASE}/centralization/?{PERIOD}",
        f"{BASE}/ledger/?{PERIOD}&account_code=6&page_size=500",
        f"{BASE}/trial-balance/?{PERIOD}&include_zero=true",
        f"{BASE}/trial-balance/",
    ],
)
def test_query_count_does_not_grow_with_data(api, company_a, admin_a, url):
    with company_context(company_a):
        acc = make_chart(
            admin_a, [("5", "F"), ("571", "Caja"), ("6", "G"), ("601", "C"), ("6011", "A")]
        )
        journal = services.create_journal(code="VEN", name="Ventas", user=admin_a)
        simple_entry(admin_a, acc["6011"], acc["571"], date=datetime.date(2026, 1, 5))
    one = _count(api, url)
    with company_context(company_a):
        more = make_chart(admin_a, [("6012", "B"), ("6013", "C"), ("52", "Bancos"), ("521", "B")])
        for month in (1, 2, 3):
            for account in (acc["6011"], more["6012"], more["6013"]):
                entry = post(
                    admin_a,
                    [
                        line(account, debit="10"),
                        line(more["521"], debit="5"),
                        line(acc["571"], credit="15"),
                    ],
                    date=datetime.date(2026, month, 10),
                    journal=journal,
                )
        services.reverse_entry(entry, date=entry.date, user=admin_a, document_reference="CORR-1")
        services.set_journal_active(journal, is_active=False, user=admin_a)
    assert _count(api, url) == one


# --------------------------------------------------------------------------- búsqueda


def test_general_journal_search_keeps_the_period_totals(books, api):
    url = REPORTS["general-journal"]
    everything = _get(api, url)
    entry = books["entries"]["E2"]
    found = _get(api, f"{url}&search={entry.number.lower()}")
    assert [row["number"] for row in found["results"]] == [entry.number]
    assert found["count"] == 1 < everything["count"]
    assert found["totals"] == everything["totals"]
    nothing = _get(api, f"{url}&search=no-existe")
    assert (nothing["count"], nothing["results"]) == (0, [])
    assert nothing["totals"] == everything["totals"]
    _get(api, f"{url}&search={'x' * 201}", status=400)
    _get(api, f"{url}&search=%00", status=400)
