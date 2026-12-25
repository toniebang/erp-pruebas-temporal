"""API de facturación (/api/invoicing/): permisos por rol, entrada estricta, idempotencia,
lector sin dirección del cliente, aislamiento entre empresas y libro registro."""

import datetime

import pytest

from apps.core.models import AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import Invoice, InvoiceStatus
from apps.parties.services import edit_party
from tests.conftest import company_host

from .helpers import DAY, draft, issue

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
INVOICES = BASE + "invoices/"
SETTINGS = BASE + "settings/"
PROFILE = BASE + "company-profile/"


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


def _payload(scene, **extra):
    return {
        "customer": scene.customer.pk,
        "issue_date": DAY.isoformat(),
        "lines": [
            {"description": "Consultoría", "quantity": "2", "unit_price": "1500.5"},
            {
                "description": "Material",
                "quantity": "1",
                "unit_price": "999",
                "discount_percent": "50",
                "account": scene.accounts["706"].pk,
            },
        ],
        **extra,
    }


def test_edit_lock_and_list_actor(api, scene, admin_a, accountant_a, viewer_a):
    admin, other = api(admin_a), api(accountant_a)
    pk = admin.post(INVOICES, _payload(scene), format="json").data["id"]
    url = f"{INVOICES}{pk}/"
    token = "12345678-0000-4000-8000-000000000001"
    lock = {"operation": "acquire", "token": token}
    lock_url = url + "edit-lock/"
    assert api(viewer_a).post(lock_url, lock, format="json").status_code == 403
    assert admin.post(lock_url, lock, format="json").status_code == 200
    assert admin.post(lock_url, {**lock, "operation": "renew"}, format="json").status_code == 200
    blocked = other.post(lock_url, lock, format="json")
    assert blocked.status_code == 409 and blocked.data["code"] == "invoice_locked"
    assert blocked.data["editor"] == (admin_a.full_name.strip() or admin_a.email)
    assert other.get(url).status_code == 200
    assert other.get(INVOICES).data["results"][0]["recorded_by"] == blocked.data["editor"]
    assert "recorded_by" not in api(viewer_a).get(INVOICES).data["results"][0]
    other.post(lock_url, {**lock, "operation": "release"}, format="json")
    edit = {"expected_version": 1, "notes": "Cambio"}
    assert other.post(url + "edit/", edit, format="json").status_code == 409
    assert other.delete(url, {"expected_version": 1}, format="json").status_code == 409
    assert other.post(url + "issue/", {"expected_version": 1}, format="json").status_code == 409
    assert admin.post(url + "edit/", edit, format="json", HTTP_X_EDIT_LOCK=token).status_code == 200
    assert other.post(lock_url, lock, format="json").status_code == 200
    assert other.post(lock_url, {**lock, "operation": "release"}, format="json").status_code == 204
    expired = other.post(
        url + "edit/", {**edit, "expected_version": 2}, format="json", HTTP_X_EDIT_LOCK=token
    )
    assert expired.status_code == 409 and expired.data["code"] == "edit_lock_expired"


def test_create_edit_issue_flow(api, scene, admin_a):
    client = api(admin_a)
    response = client.post(INVOICES, _payload(scene), format="json")
    assert response.status_code == 201, response.data
    data = response.data
    assert data["status"] == "draft" and data["number"] is None
    assert data["total"] == "3501"  # 3001 + 500 (499.5 -> 500), XAF sin decimales
    assert [line["amount"] for line in data["lines"]] == ["3001", "500"]
    assert data["customer_name"] == "Cliente Uno SL"
    assert data["customer_data_is_snapshot"] is False

    pk = data["id"]
    response = client.post(
        f"{INVOICES}{pk}/edit/", {"expected_version": 1, "notes": "Pedido 12"}, format="json"
    )
    assert response.status_code == 200 and response.data["notes"] == "Pedido 12"
    assert response.data["version"] == 2

    response = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 2}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["number"] == "FV-2026-000001"
    # Siempre el aviso de que la factura no lleva IVA (decisión del usuario).
    # Sin fecha de entrega: aviso no bloqueante (P30, POR VERIFICAR).
    assert response.data["warnings"] == [
        services.VAT_NOT_INCLUDED_WARNING,
        services.DELIVERY_DATE_MISSING_WARNING,
    ]
    assert response.data["warning_codes"] == ["vat_not_included", "delivery_date_missing"]
    assert response.data["customer_data_is_snapshot"] is True
    assert response.data["journal_entry_number"].startswith("VEN-2026-")
    assert response.data["issuer_share_capital"] == "10000000"


def test_amounts_must_be_strings(api, scene, admin_a, company_a):
    payload = _payload(scene)
    payload["lines"][0]["unit_price"] = 1500.5
    response = api(admin_a).post(INVOICES, payload, format="json")
    assert response.status_code == 400
    with company_context(company_a):
        assert not Invoice.objects.exists()


def test_unknown_fields_and_params_are_rejected(api, scene, admin_a):
    client = api(admin_a)
    assert client.post(INVOICES, _payload(scene, tax="15"), format="json").status_code == 400
    assert client.get(INVOICES, {"foo": "1"}).status_code == 400
    assert client.get(INVOICES, {"date_from": "2026-3-1"}).status_code == 400


def test_issue_error_is_clear_and_rolls_back(api, scene, admin_a):
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene, lines=[]), format="json").data["id"]
    response = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 400
    assert "no tiene líneas" in response.data["detail"]


def test_issue_idempotency_key_replays(api, scene, admin_a):
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    first = client.post(
        f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="k1"
    )
    again = client.post(
        f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="k1"
    )
    assert first.status_code == again.status_code == 200
    assert again["Idempotent-Replayed"] == "true"
    assert again.json()["number"] == first.json()["number"]


def test_create_idempotency_key_creates_once(api, scene, admin_a):
    client = api(admin_a)
    for _ in range(2):
        response = client.post(
            INVOICES, _payload(scene), format="json", HTTP_IDEMPOTENCY_KEY="crear-1"
        )
        assert response.status_code == 201
    with company_context(scene.customer.company_id):
        assert Invoice.objects.count() == 1


def test_delete_draft_and_not_issued(api, scene, admin_a, company_a):
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    deleted = client.delete(f"{INVOICES}{pk}/", {"expected_version": 1}, format="json")
    assert deleted.status_code == 204
    with company_context(company_a):
        issued = issue(scene, draft(scene)).invoice
    response = client.delete(f"{INVOICES}{issued.pk}/", {"expected_version": 2}, format="json")
    assert response.status_code == 400 and "emitida" in response.data["detail"]


def test_put_patch_are_denied(api, scene, admin_a, company_a):
    with company_context(company_a):
        invoice = draft(scene)
    client = api(admin_a)
    assert client.put(f"{INVOICES}{invoice.pk}/", {}, format="json").status_code in (403, 405)
    assert client.patch(f"{INVOICES}{invoice.pk}/", {}, format="json").status_code in (403, 405)


def test_viewer_reads_without_customer_address_and_cannot_write(api, scene, viewer_a, company_a):
    with company_context(company_a):
        invoice = issue(scene, draft(scene)).invoice
    client = api(viewer_a)
    detail = client.get(f"{INVOICES}{invoice.pk}/")
    assert detail.status_code == 200
    assert "customer_address" not in detail.data
    assert detail.data["customer_tax_id"] == "C-001"
    assert client.get(INVOICES).status_code == 200
    assert client.post(INVOICES, _payload(scene), format="json").status_code == 403
    assert (
        client.post(
            f"{INVOICES}{invoice.pk}/issue/", {"expected_version": 1}, format="json"
        ).status_code
        == 403
    )
    assert client.delete(f"{INVOICES}{invoice.pk}/").status_code == 403
    for url, body in ((SETTINGS, {"sales_journal": None}), (PROFILE, {"city": "Bata"})):
        assert client.post(url, body, format="json").status_code == 403
    assert client.get(BASE + "settings/").status_code == 200
    assert client.get(BASE + "company-profile/").status_code == 200


def test_accountant_sees_customer_address_and_issues(api, scene, accountant_a):
    client = api(accountant_a)
    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    response = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 200
    assert response.data["customer_address"] == "Avenida 3"
    assert client.post(PROFILE, {"city": "Bata"}, format="json").status_code == 403
    # Configuración de facturación: también el contador (decisión del usuario).
    response = client.post(
        SETTINGS, {"default_revenue_account": scene.accounts["706"].pk}, format="json"
    )
    assert response.status_code == 200
    assert response.data["default_revenue_account_code"] == "706"


def test_list_filters(api, scene, admin_a, company_a):
    with company_context(company_a):
        issue(scene, draft(scene))
        draft(scene, issue_date=None)
    client = api(admin_a)
    assert client.get(INVOICES).data["count"] == 2
    assert client.get(INVOICES, {"status": "issued"}).data["count"] == 1
    assert client.get(INVOICES, {"status": "draft"}).data["count"] == 1
    assert client.get(INVOICES, {"customer": str(scene.customer.pk)}).data["count"] == 2
    assert client.get(INVOICES, {"date_from": "2026-03-11"}).data["count"] == 0
    assert client.get(INVOICES, {"status": "void"}).status_code == 400


def test_list_search_uses_the_name_kept_in_the_invoice(api, scene, admin_a, company_a):
    with company_context(company_a):
        issued = issue(scene, draft(scene)).invoice
        pending = draft(scene, issue_date=None)
        old = scene.customer.name
        edit_party(scene.customer, name="Cliente renombrado", user=admin_a)
    client = api(admin_a)

    def found(term):
        return {row["id"] for row in client.get(INVOICES, {"search": term}).data["results"]}

    assert found(issued.number.lower()) == {issued.pk}
    assert found(old) == {issued.pk}
    assert found("RENOMBRADO") == {pending.pk}
    assert found("no existe") == set()
    assert client.get(INVOICES, {"search": "x" * 201}).status_code == 400


def test_other_company_invoice_is_404(api, scene, scene_b, admin_a, company_b):
    with company_context(company_b):
        foreign = draft(scene_b)
    client = api(admin_a)
    assert client.get(f"{INVOICES}{foreign.pk}/").status_code == 404
    assert (
        client.post(
            f"{INVOICES}{foreign.pk}/issue/", {"expected_version": 1}, format="json"
        ).status_code
        == 404
    )
    assert client.delete(f"{INVOICES}{foreign.pk}/").status_code == 404
    response = client.post(INVOICES, _payload(scene, customer=scene_b.customer.pk), format="json")
    assert response.status_code == 400 and "customer" in response.data


def test_settings_and_profile_endpoints(api, scene, admin_a, company_a):
    client = api(admin_a)
    settings = client.get(BASE + "settings/").data
    assert settings["receivable_account_code"] == "411"
    assert settings["sales_journal_code"] == "VEN"
    response = client.post(
        BASE + "settings/", {"default_revenue_account": scene.accounts["706"].pk}, format="json"
    )
    assert response.status_code == 200 and response.data["default_revenue_account_code"] == "706"
    response = client.post(
        BASE + "settings/", {"receivable_account": scene.accounts["601"].pk}, format="json"
    )
    assert response.status_code == 400

    profile = client.get(BASE + "company-profile/").data
    assert profile["legal_name"] == "Empresa Emisora SA"
    assert profile["tax_id"] == "NIF123"
    assert profile["missing_for_issue"] == []
    response = client.post(
        BASE + "company-profile/", {"legal_name": "", "share_capital": "2500"}, format="json"
    )
    assert response.status_code == 200
    assert response.data["missing_for_issue"] == ["razón social"]
    assert response.data["share_capital"] == "2500"
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="invoicing.CompanyFiscalProfile").count() == 2


def test_issued_invoices_book(api, scene, viewer_a, company_a):
    with company_context(company_a):
        issue(scene, draft(scene))
        issue(scene, draft(scene, issue_date=DAY + datetime.timedelta(days=1)))
        draft(scene)  # los borradores no entran
    client = api(viewer_a)
    response = client.get(
        BASE + "reports/issued-invoices/", {"date_from": "2026-03-01", "date_to": "2026-03-31"}
    )
    assert response.status_code == 200, response.data
    data = response.data
    assert data["totals"] == {"count": 2, "total": "2000"}
    assert [row["number"] for row in data["results"]] == ["FV-2026-000001", "FV-2026-000002"]
    assert data["results"][0]["customer_tax_id"] == "C-001"
    assert data["last_registration_number"] >= 2
    assert "customer_address" not in data["results"][0]
    assert client.get(BASE + "reports/issued-invoices/", {"x": "1"}).status_code == 400
    assert client.get(BASE + "reports/issued-invoices/", {"page": "9"}).status_code == 404


def test_issue_warning_for_company_customer_without_tax_id(api, scene, admin_a, company_a):
    from apps.parties import services as party_services

    with company_context(company_a):
        party_services.edit_party(scene.customer, user=admin_a, tax_id="")
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    response = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 200
    assert len(response.data["warnings"]) == 3  # + delivery_date_missing
    assert response.data["warnings"][0] == services.VAT_NOT_INCLUDED_WARNING
    assert "sin NIF" in response.data["warnings"][1]
    with company_context(company_a):
        assert Invoice.objects.get(pk=pk).status == InvoiceStatus.ISSUED


def test_party_payment_term_through_api(api, scene, admin_a):
    client = api(admin_a)
    url = f"/api/parties/{scene.customer.pk}/edit/"
    response = client.post(url, {"payment_term_days": 45}, format="json")
    assert response.data["payment_term_days"] == 45
    assert client.post(url, {"payment_term_days": "45"}, format="json").status_code == 400
    assert client.post(url, {"payment_term_days": -1}, format="json").status_code == 400
    assert client.post(url, {"payment_term_days": True}, format="json").status_code == 400
    assert client.post(url, {"payment_term_days": None}, format="json").status_code == 200


def test_issuer_type_snapshot(api, scene, admin_a, viewer_a, accountant_a):
    from apps.invoicing.printing import missing_issuer_data

    client = api(admin_a)
    assert client.get(PROFILE).data["issuer_type"] == ""
    for role in (viewer_a, accountant_a):
        assert api(role).post(PROFILE, {"issuer_type": "other"}, format="json").status_code == 403
    assert client.post(PROFILE, {"issuer_type": "sa"}, format="json").status_code == 400
    data = client.post(
        PROFILE,
        {"issuer_type": "individual", "legal_form": "SA", "share_capital": None},
        format="json",
    ).data
    assert data["issuer_type"] == "individual"
    assert "share_capital" not in missing_issuer_data(data)
    assert "share_capital" in missing_issuer_data({**data, "issuer_type": "company"})
    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    issued = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert issued.status_code == 200, issued.data
    assert issued.data["issuer_type"] == "individual"
    assert client.post(PROFILE, {"issuer_type": "other"}, format="json").status_code == 200
    assert client.get(f"{INVOICES}{pk}/").data["issuer_type"] == "individual"


@pytest.mark.parametrize("value", ["1", 1.0, True, 0, -1, 2**63])
def test_body_ids_are_json_integers(value):
    from rest_framework.exceptions import ValidationError

    from apps.accounting.serializers import EntryCreateSerializer, LineInputSerializer
    from apps.invoicing.serializers import InvoiceWriteSerializer

    for serializer, name in [
        (InvoiceWriteSerializer, "customer"),
        (EntryCreateSerializer, "journal"),
        (LineInputSerializer, "account"),
        (LineInputSerializer, "party"),
    ]:
        field = serializer().fields[name]
        with pytest.raises(ValidationError):
            field.run_validation(value)
        assert field.run_validation(1) == 1


def test_close_status_links_sales(api, scene, admin_a, company_a):
    from apps.accounting.models import FiscalYear

    with company_context(company_a):
        year = FiscalYear.objects.get(start_date__lte=DAY, end_date__gte=DAY)
        invoice = draft(scene)
    url = f"/api/accounting/fiscal-years/{year.pk}/close-status/"
    client = api(admin_a)

    def status():
        response = client.get(url)
        assert response.status_code == 200, response.content
        return {item["key"]: item for item in response.json()["tasks"]}

    pending = status()["sales"]
    assert pending["status"] == "pending"
    assert pending["items"][0]["id"] == invoice.pk
    with company_context(company_a):
        issue(scene, invoice)
    tasks = status()
    assert tasks["sales"]["status"] == "done"
    assert tasks["issued"]["status"] == tasks["received"]["status"] == "done"
    assert tasks["parties"]["status"] == "done"
