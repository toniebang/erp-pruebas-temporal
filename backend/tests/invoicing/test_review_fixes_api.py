"""Correcciones de las revisiones de la función 6a (API): lector sin datos internos,
límite de lectura de facturas, prefijos de ingresos en la configuración, libro como
informe interno con control de cuadre y capital social que no provoca un 500."""

import pytest
from rest_framework.throttling import BaseThrottle

from apps.core.tenancy import company_context
from apps.invoicing import views
from tests.conftest import company_host

from ..accounting.helpers import sql
from .helpers import draft, issue

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
INVOICES = BASE + "invoices/"
SETTINGS = BASE + "settings/"
PROFILE = BASE + "company-profile/"
BOOK = BASE + "reports/issued-invoices/"
MARCH = {"date_from": "2026-03-01", "date_to": "2026-03-31"}
INTERNAL = ("notes", "created_by_email", "issued_by_email", "customer_address")


@pytest.fixture
def api(client_for, company_a):
    def _api(user):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company_a),
        )
        return client

    return _api


def test_viewer_does_not_see_notes_or_internal_emails(
    api, scene, viewer_a, accountant_a, company_a
):
    with company_context(company_a):
        issued = issue(scene, draft(scene, notes="Nota interna")).invoice
        pending = draft(scene, notes="Otra nota interna")
    viewer = api(viewer_a)
    for invoice in (issued, pending):
        data = viewer.get(f"{INVOICES}{invoice.pk}/").data
        assert not set(INTERNAL) & set(data), data
        assert "interna" not in str(data)
    assert "interna" not in str(viewer.get(INVOICES).data)
    assert "updated_by_email" not in viewer.get(SETTINGS).data

    full = api(accountant_a).get(f"{INVOICES}{issued.pk}/").data
    assert full["notes"] == "Nota interna"
    assert full["created_by_email"] == full["issued_by_email"] == scene.admin.email
    assert api(accountant_a).get(SETTINGS).data["updated_by_email"] == scene.admin.email


def test_invoice_list_and_detail_have_a_read_limit(api, scene, admin_a, company_a, settings):
    settings.INVOICE_READ_THROTTLE_RATE = "2/min"
    with company_context(company_a):
        invoice = draft(scene)
    client = api(admin_a)
    assert client.get(INVOICES).status_code == 200
    assert client.get(f"{INVOICES}{invoice.pk}/").status_code == 200
    response = client.get(INVOICES)
    assert response.status_code == 429 and "Retry-After" in response
    assert client.get(f"{INVOICES}{invoice.pk}/").status_code == 429
    # Las escrituras no usan el límite de lectura.
    edit = client.post(
        f"{INVOICES}{invoice.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
    )
    assert edit.status_code == 200


def test_settings_api_manages_extra_revenue_prefixes(api, scene, accountant_a):
    client = api(accountant_a)
    response = client.post(SETTINGS, {"extra_revenue_prefixes": ["75"]}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["extra_revenue_prefixes"] == ["75"]
    assert "709" in response.data["revenue_rule"] and "75" in response.data["revenue_rule"]
    for bad in ([75], ["80"], "75", ["7"] * 21):
        body = {"extra_revenue_prefixes": bad}
        assert client.post(SETTINGS, body, format="json").status_code == 400, bad
    assert client.get(SETTINGS).data["extra_revenue_prefixes"] == ["75"]


def test_book_api_is_an_internal_report_with_a_ledger_check(api, scene, admin_a, company_a):
    with company_context(company_a):
        issue(scene, draft(scene))
    data = api(admin_a).get(BOOK, MARCH).data
    assert "POR VERIFICAR" in data["notice"] and "interno" in data["notice"]
    assert data["ledger_check"] == {
        "book_total": "1000",
        "invoice_entries_debit": "1000",
        "difference": "0",
        "balanced": True,
        "journal_code": "VEN",
        "manual_movements": {
            "journal_codes": ["VEN"],
            "count": 0,
            "debit_total": "0",
            "credit_total": "0",
            "net": "0",
            "truncated": False,
            "results": [],
        },
    }


def test_profile_with_capital_out_of_currency_decimals_does_not_fail(
    api, scene, admin_a, company_a
):
    with company_context(company_a):
        sql("UPDATE invoicing_companyfiscalprofile SET share_capital = 1.5")
    response = api(admin_a).get(PROFILE)
    assert response.status_code == 200
    assert response.data["share_capital"] == "1.5"


def test_line_discount_is_labelled_as_a_commercial_discount(api, scene, admin_a):
    body = {
        "customer": scene.customer.pk,
        "lines": [
            {"description": "x", "quantity": "1", "unit_price": "1", "discount_percent": "1.234"}
        ],
    }
    response = api(admin_a).post(INVOICES, body, format="json")
    assert response.status_code == 400
    assert "descuento comercial" in str(response.data)


# ------------------------------------------------------ tercera vuelta: límites (S2, S3)


class _AlwaysDeny(BaseThrottle):
    def allow_request(self, request, view):
        return False

    def wait(self):
        return 60


def test_singleton_views_keep_the_general_throttles(api, scene, admin_a, monkeypatch):
    """S3: los límites generales de la API (``throttle_classes``) se suman al propio."""
    monkeypatch.setattr(views.InvoicingSettingsView, "throttle_classes", [_AlwaysDeny])
    monkeypatch.setattr(views.CompanyFiscalProfileView, "throttle_classes", [_AlwaysDeny])
    client = api(admin_a)
    assert client.get(SETTINGS).status_code == 429
    assert client.post(PROFILE, {"city": "Bata"}, format="json").status_code == 429


@pytest.mark.parametrize("query", [{"page": 99}, {"search": "a", "page": 99}])
def test_a_page_that_does_not_exist_counts_against_the_limit(api, scene, admin_a, settings, query):
    """La respuesta 404 deshace la transacción, pero el recuento ya se ha hecho."""
    settings.INVOICE_READ_THROTTLE_RATE = "2/min"
    client = api(admin_a)
    assert client.get(INVOICES, query).status_code == 404
    assert client.get(INVOICES).status_code == 200
    assert client.get(INVOICES).status_code == 429


def test_invalid_reads_do_not_count_against_the_limit(api, scene, admin_a, settings):
    """S2 (documentado): un filtro no válido falla antes de consultar y no cuenta."""
    settings.INVOICE_READ_THROTTLE_RATE = "1/min"
    client = api(admin_a)
    assert client.get(INVOICES, {"status": "nada"}).status_code == 400
    assert client.get(INVOICES).status_code == 200
    assert client.get(INVOICES).status_code == 429
