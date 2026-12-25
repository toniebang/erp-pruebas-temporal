"""Peticiones de lectura del frontend (sesión corta de backend): ``has_entries``,
``search`` y ``page_size`` en ``accounts/``; ``total_debit``, ``total_credit`` y
``source`` en ``entries/``. Contrato, número de consultas constante y aislamiento entre
empresas. El origen "factura" está en ``tests/invoicing/test_entry_source.py``."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting import services
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import line, post, reverse_entry, simple_entry

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"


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


@pytest.fixture
def api(api_for, admin_a):
    return api_for(admin_a)


def _codes(response):
    assert response.status_code == 200, response.data
    return [a["code"] for a in response.json()["results"]]


# --------------------------------------------------------------------------- cuentas


def test_accounts_has_entries(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="1000")
    results = {a["code"]: a["has_entries"] for a in api.get(f"{BASE}/accounts/").json()["results"]}
    assert results == {"521": False, "571": True, "601": True, "701": False}
    # También en el detalle y en las respuestas de las acciones.
    detail = api.get(f"{BASE}/accounts/{ledger_a['601'].pk}/").json()
    assert detail["has_entries"] is True
    url = f"{BASE}/accounts/{ledger_a['521'].pk}/rename/"
    renamed = api.post(url, {"name": "Banco"}, format="json")
    assert renamed.status_code == 200, renamed.data
    assert renamed.json()["has_entries"] is False


def test_accounts_has_entries_counts_reversed_entries(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        reverse_entry(entry, date=entry.date, user=admin_a)
    detail = api.get(f"{BASE}/accounts/{ledger_a['571'].pk}/").json()
    assert detail["has_entries"] is True


def test_accounts_has_entries_ignores_other_company(
    api, company_a, company_b, ledger_a, ledger_b, admin_b
):
    """Los asientos de B en su 601 no marcan la 601 de A (mismo código)."""
    with company_context(company_b):
        simple_entry(admin_b, ledger_b["601"], ledger_b["571"], amount="7000")
    results = api.get(f"{BASE}/accounts/").json()["results"]
    assert all(a["has_entries"] is False for a in results)


def test_accounts_list_queries_do_not_grow_with_accounts(api, company_a, ledger_a, admin_a):
    def count():
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(f"{BASE}/accounts/").status_code == 200
        return len(ctx.captured_queries)

    before = count()
    with company_context(company_a):
        for code in ("101", "102", "103"):
            services.create_account(code=code, name=f"Cuenta {code}", user=admin_a)
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    assert count() == before


def test_accounts_search_by_code_prefix_or_name(api, ledger_a):
    assert _codes(api.get(f"{BASE}/accounts/", {"search": "57"})) == ["571"]
    # Nombre, sin distinguir mayúsculas, en cualquier parte.
    assert _codes(api.get(f"{BASE}/accounts/", {"search": "MERCAD"})) == ["601", "701"]
    # El código empieza por el texto: "01" no casa con 601/701 por código (ni por nombre).
    assert _codes(api.get(f"{BASE}/accounts/", {"search": "01"})) == []
    # Vacío o solo espacios: sin filtro.
    assert len(_codes(api.get(f"{BASE}/accounts/", {"search": "  "}))) == 4
    # Los comodines de LIKE son literales.
    assert _codes(api.get(f"{BASE}/accounts/", {"search": "%"})) == []
    assert _codes(api.get(f"{BASE}/accounts/", {"search": "_"})) == []


def test_accounts_search_combines_with_other_filters(api, ledger_a):
    query = {"search": "a", "code_prefix": "5"}
    assert _codes(api.get(f"{BASE}/accounts/", query)) == ["521", "571"]


def test_accounts_search_is_isolated_by_company(
    api_for, admin_b, company_b, company_a, ledger_a, admin_a
):
    with company_context(company_a):
        services.create_account(code="999", name="Secreta de A", user=admin_a)
    other = api_for(admin_b, company_b)
    assert _codes(other.get(f"{BASE}/accounts/", {"search": "Secreta"})) == []
    assert _codes(other.get(f"{BASE}/accounts/", {"search": "999"})) == []


@pytest.mark.parametrize("search", ["a\x00b", "a‮b", "x" * 201])
def test_accounts_search_rejects_invalid_text(api, ledger_a, search):
    assert api.get(f"{BASE}/accounts/", {"search": search}).status_code == 400


def test_accounts_page_size(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        for i in range(60):
            services.create_account(code=f"8{i:02d}", name=f"Cuenta {i}", user=admin_a)
    # Por defecto, 50 (sin cambios).
    assert len(api.get(f"{BASE}/accounts/").json()["results"]) == 50
    body = api.get(f"{BASE}/accounts/", {"page_size": "500"}).json()
    assert body["count"] == 64 and len(body["results"]) == 64 and body["next"] is None
    body = api.get(f"{BASE}/accounts/", {"page_size": "10", "page": "2"}).json()
    assert len(body["results"]) == 10
    assert "page_size=10" in body["next"]


@pytest.mark.parametrize("value", ["0", "501", "x", "1.5", "-1", " 10"])
def test_accounts_rejects_invalid_page_size(api, ledger_a, value):
    assert api.get(f"{BASE}/accounts/", {"page_size": value}).status_code == 400


# --------------------------------------------------------------------------- asientos


def test_entries_list_totals_as_decimal_strings(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        post(
            admin_a,
            [
                line(ledger_a["601"], debit="700"),
                line(ledger_a["521"], debit="300"),
                line(ledger_a["571"], credit="1000"),
            ],
        )
    (entry,) = api.get(f"{BASE}/entries/").json()["results"]
    assert entry["total_debit"] == "1000.00"
    assert entry["total_credit"] == "1000.00"
    assert isinstance(entry["total_debit"], str)
    assert entry["source"] is None


def test_entries_detail_has_totals_and_source(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="1500")
        reversal = reverse_entry(entry, date=entry.date, user=admin_a)
    # El storno (0021) suma en negativo en cada columna: Debe = Haber = -1500.
    expected = {entry.pk: "1500.00", reversal.pk: "-1500.00"}
    for pk, total in expected.items():
        body = api.get(f"{BASE}/entries/{pk}/").json()
        assert (body["total_debit"], body["total_credit"]) == (total, total)
        assert body["source"] is None


def test_entries_list_queries_do_not_grow_with_entries(api, company_a, ledger_a, admin_a):
    def count():
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(f"{BASE}/entries/").status_code == 200
        return len(ctx.captured_queries)

    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    before = count()
    with company_context(company_a):
        for _ in range(3):
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    assert count() == before


def test_entries_totals_are_isolated_by_company(
    api, company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="1000")
    with company_context(company_b):
        simple_entry(admin_b, ledger_b["601"], ledger_b["571"], amount="7000")
    results = api.get(f"{BASE}/entries/").json()["results"]
    assert [(e["total_debit"], e["total_credit"]) for e in results] == [("1000.00", "1000.00")]


def test_search_entries(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        first = simple_entry(
            admin_a,
            ledger_a["601"],
            ledger_a["571"],
            description="Pago de servicios",
            document_reference="FAC-038",
        )
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    url = f"{BASE}/entries/"
    for term in (first.number.lower(), "SERVICIOS", "fac-038"):
        data = api.get(url, {"search": term}).json()
        assert data["count"] == 1
        assert data["results"][0]["id"] == first.pk
    assert api.get(url, {"search": "xyz"}).json()["count"] == 0
    assert api.get(url, {"search": "z" * 201}).status_code == 400
