"""Segunda vuelta de pruebas de la función 6a (API): aviso del IVA primero (también al
repetir con la misma Idempotency-Key), lector sin datos internos en el libro y los datos
fiscales, prefijos de ingresos por la API (permisos y mensajes) y alcance del límite de
lectura de facturas."""

import pytest

from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.parties import services as party_services
from tests.conftest import company_host

from .helpers import DAY, draft, issue, ln

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
INVOICES = BASE + "invoices/"
SETTINGS = BASE + "settings/"
PROFILE = BASE + "company-profile/"
BOOK = BASE + "reports/issued-invoices/"
MARCH = {"date_from": "2026-03-01", "date_to": "2026-03-31"}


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


def test_api_issue_returns_vat_warning_first_also_on_idempotent_replay(
    api, scene, admin_a, company_a
):
    with company_context(company_a):
        customer = party_services.create_party(
            user=admin_a, name="Sin NIF SA", kind="company", is_customer=True
        )
        invoice = services.create_draft(
            user=admin_a, customer=customer, lines=[ln()], issue_date=DAY
        )
    client = api(admin_a)
    url = f"{INVOICES}{invoice.pk}/issue/"
    first = client.post(
        url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="clave-iva-1"
    )
    assert first.status_code == 200, first.data
    assert first.data["warnings"][0] == services.VAT_NOT_INCLUDED_WARNING
    assert len(first.data["warnings"]) == 3  # + delivery_date_missing
    replay = client.post(
        url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="clave-iva-1"
    )
    assert replay.status_code == 200
    assert replay.json()["warnings"] == first.data["warnings"]


def test_viewer_book_has_notice_and_ledger_check_but_no_internal_data(
    api, scene, viewer_a, company_a
):
    with company_context(company_a):
        issue(scene, draft(scene, notes="Nota interna secreta"))
    response = api(viewer_a).get(BOOK, MARCH)
    assert response.status_code == 200
    data = response.data
    assert "POR VERIFICAR" in data["notice"]
    assert data["ledger_check"]["balanced"] is True
    text = str(data)
    assert "secreta" not in text and scene.admin.email not in text
    assert "Avenida 3" not in text  # dirección del cliente


def test_viewer_profile_has_no_internal_emails(api, scene, viewer_a):
    data = api(viewer_a).get(PROFILE).data
    assert scene.admin.email not in str(data)


def test_viewer_cannot_change_extra_prefixes_by_api(api, scene, viewer_a):
    response = api(viewer_a).post(SETTINGS, {"extra_revenue_prefixes": ["75"]}, format="json")
    assert response.status_code == 403


def test_api_rejects_removing_the_prefix_of_the_default_account_with_a_clear_message(
    api, scene, admin_a, company_a
):
    with company_context(company_a):
        other = services.accounting.create_account(code="758", name="Otros", user=admin_a)
    client = api(admin_a)
    body = {"extra_revenue_prefixes": ["75"], "default_revenue_account": other.pk}
    assert client.post(SETTINGS, body, format="json").status_code == 200
    response = client.post(SETTINGS, {"extra_revenue_prefixes": []}, format="json")
    assert response.status_code == 400
    assert "cámbiala antes" in str(response.data)


def test_invoice_read_limit_does_not_apply_to_book_settings_or_profile(
    api, scene, admin_a, settings
):
    settings.INVOICE_READ_THROTTLE_RATE = "1/min"
    client = api(admin_a)
    assert client.get(INVOICES).status_code == 200
    assert client.get(INVOICES).status_code == 429
    assert client.get(BOOK, MARCH).status_code == 200
    assert client.get(SETTINGS).status_code == 200
    assert client.get(PROFILE).status_code == 200


def test_invoice_read_limit_is_per_user(api, scene, admin_a, viewer_a, settings):
    settings.INVOICE_READ_THROTTLE_RATE = "1/min"
    assert api(admin_a).get(INVOICES).status_code == 200
    assert api(admin_a).get(INVOICES).status_code == 429
    assert api(viewer_a).get(INVOICES).status_code == 200


def test_api_rejects_quantity_with_too_many_decimals_or_digits(api, scene, admin_a):
    for quantity in ("1.00000", "1" * 15, "1e3", "1E+3", "-1", " 1"):
        body = {
            "customer": scene.customer.pk,
            "lines": [{"description": "x", "quantity": quantity, "unit_price": "1"}],
        }
        response = api(admin_a).post(INVOICES, body, format="json")
        assert response.status_code == 400, (quantity, response.data)
