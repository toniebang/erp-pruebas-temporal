"""API de facturas de compra (función 6b): flujo, entrada estricta, idempotencia, avisos de
número repetido, permisos por rol, lector sin datos internos, aislamiento entre empresas,
configuración de compras y libro registro de facturas recibidas."""

import pytest

from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services as services
from apps.invoicing.models import PurchaseInvoice, PurchaseInvoiceStatus
from apps.parties.services import edit_party
from tests.conftest import company_host

from .purchase_helpers import DAY, SUPPLIER_DAY, D, pdraft, register

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
PURCHASES = BASE + "purchase-invoices/"
SETTINGS = BASE + "purchase-settings/"
BOOK = BASE + "reports/received-invoices/"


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
        "supplier": scene.supplier.pk,
        "supplier_invoice_number": "F-2026/77",
        "supplier_invoice_date": SUPPLIER_DAY.isoformat(),
        "registration_date": DAY.isoformat(),
        "supplier_total": "3501",
        "lines": [
            {"description": "Mercancía", "quantity": "2", "unit_price": "1500.5"},
            {
                "description": "Alquiler",
                "quantity": "1",
                "unit_price": "999",
                "discount_percent": "50",
                "account": scene.accounts["622"].pk,
            },
        ],
        **extra,
    }


def test_edit_lock_and_list_actor(api, pscene, admin_a, accountant_a, viewer_a):
    admin, other = api(admin_a), api(accountant_a)
    pk = admin.post(PURCHASES, _payload(pscene), format="json").data["id"]
    url = f"{PURCHASES}{pk}/"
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
    assert other.get(PURCHASES).data["results"][0]["recorded_by"] == blocked.data["editor"]
    assert "recorded_by" not in api(viewer_a).get(PURCHASES).data["results"][0]
    other.post(lock_url, {**lock, "operation": "release"}, format="json")
    edit = {"expected_version": 1, "notes": "Cambio"}
    assert other.post(url + "edit/", edit, format="json").status_code == 409
    assert other.delete(url, {"expected_version": 1}, format="json").status_code == 409
    assert other.post(url + "register/", {"expected_version": 1}, format="json").status_code == 409
    assert admin.post(url + "edit/", edit, format="json", HTTP_X_EDIT_LOCK=token).status_code == 200
    assert other.post(lock_url, lock, format="json").status_code == 200
    assert other.post(lock_url, {**lock, "operation": "release"}, format="json").status_code == 204
    expired = other.post(
        url + "edit/", {**edit, "expected_version": 2}, format="json", HTTP_X_EDIT_LOCK=token
    )
    assert expired.status_code == 409 and expired.data["code"] == "edit_lock_expired"


def test_create_edit_register_flow(api, pscene, admin_a):
    client = api(admin_a)
    response = client.post(PURCHASES, _payload(pscene), format="json")
    assert response.status_code == 201, response.data
    data = response.data
    assert data["status"] == "draft" and data["number"] is None
    assert data["supplier_invoice_number"] == "F-2026/77"
    assert data["total"] == "3501"
    assert data["warnings"] == []
    assert data["supplier_data_is_snapshot"] is False

    pk = data["id"]
    response = client.post(
        f"{PURCHASES}{pk}/edit/", {"expected_version": 1, "notes": "Pedido 9"}, format="json"
    )
    assert response.status_code == 200 and response.data["notes"] == "Pedido 9"

    response = client.post(f"{PURCHASES}{pk}/register/", {"expected_version": 2}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["number"] == "FC-2026-000001"
    assert response.data["warnings"] == [services.VAT_NOT_REGISTERED_WARNING]
    assert response.data["supplier_data_is_snapshot"] is True
    assert response.data["journal_entry_number"].startswith("ACH-2026-")
    assert response.data["due_date"] == "2026-04-04"  # 5 de marzo + 30 días


def test_required_fields_on_create(api, pscene, admin_a):
    client = api(admin_a)
    for missing in ("supplier", "supplier_invoice_number", "supplier_invoice_date"):
        payload = _payload(pscene)
        del payload[missing]
        response = client.post(PURCHASES, payload, format="json")
        assert response.status_code == 400 and missing in response.data


def test_amounts_must_be_strings_and_unknown_fields_rejected(api, pscene, admin_a, company_a):
    client = api(admin_a)
    payload = _payload(pscene)
    payload["lines"][0]["unit_price"] = 1500.5
    assert client.post(PURCHASES, payload, format="json").status_code == 400
    assert client.post(PURCHASES, _payload(pscene, vat="15"), format="json").status_code == 400
    assert client.get(PURCHASES, {"foo": "1"}).status_code == 400
    assert client.get(PURCHASES, {"date_from": "2026-3-1"}).status_code == 400
    assert client.get(PURCHASES, {"status": "issued"}).status_code == 400
    with company_context(company_a):
        assert not PurchaseInvoice.objects.exists()


def test_duplicate_supplier_number_warns_then_blocks(api, pscene, admin_a, company_a):
    client = api(admin_a)
    first = client.post(PURCHASES, _payload(pscene), format="json").data
    second = client.post(
        PURCHASES, _payload(pscene, supplier_invoice_number="f 2026 77"), format="json"
    )
    assert second.status_code == 201
    assert len(second.data["warnings"]) == 1 and str(first["id"]) in second.data["warnings"][0]
    assert (
        client.post(
            f"{PURCHASES}{first['id']}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 200
    )
    response = client.post(
        f"{PURCHASES}{second.data['id']}/register/", {"expected_version": 1}, format="json"
    )
    assert response.status_code == 400
    assert "ya tiene registrada" in response.data["detail"]
    with company_context(company_a):
        assert (
            PurchaseInvoice.objects.get(pk=second.data["id"]).status == PurchaseInvoiceStatus.DRAFT
        )


def test_late_purchase_rechecks_period_before_numbering(api, pscene, admin_a, company_a):
    client = api(admin_a)
    payload = _payload(pscene, supplier_invoice_date="2026-01-15", registration_date=None)
    pk = client.post(PURCHASES, payload, format="json").data["id"]
    url = f"{PURCHASES}{pk}/register/"
    with company_context(company_a):
        for period in AccountingPeriod.objects.filter(start_date__lte="2026-02-01").order_by(
            "start_date"
        ):
            accounting.close_period(period, user=admin_a)
    # El usuario había visto febrero, pero ya se cerró al confirmar.
    body = {"expected_version": 1, "confirmed_posting_date": "2026-02-01"}
    assert client.post(url, body, format="json").status_code == 400
    assert client.get(f"{PURCHASES}{pk}/").data["status"] == "draft"
    body["confirmed_posting_date"] = "2026-03-01"
    result = client.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="late")
    assert result.status_code == 200, result.data
    assert result.data["registration_date"] == "2026-03-01"
    assert result.data["supplier_invoice_date"] == "2026-01-15"
    assert result.data["number"] == "FC-2026-000001"
    replay = client.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="late")
    assert replay["Idempotent-Replayed"] == "true"


def test_register_idempotency_key_replays(api, pscene, admin_a):
    client = api(admin_a)
    pk = client.post(PURCHASES, _payload(pscene), format="json").data["id"]
    url = f"{PURCHASES}{pk}/register/"
    first = client.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="r1")
    again = client.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="r1")
    assert first.status_code == again.status_code == 200
    assert again["Idempotent-Replayed"] == "true"
    assert again.json()["number"] == first.json()["number"]
    # Sin clave, un segundo registro es un error de negocio, no una segunda factura.
    retry = client.post(url, {"expected_version": 1}, format="json")
    assert retry.status_code == 400 and retry.data["code"] == "already_registered"


def test_create_idempotency_key_creates_once(api, pscene, admin_a, company_a):
    client = api(admin_a)
    for _ in range(2):
        response = client.post(
            PURCHASES, _payload(pscene), format="json", HTTP_IDEMPOTENCY_KEY="crear-c1"
        )
        assert response.status_code == 201
    other = client.post(
        PURCHASES,
        _payload(pscene, notes="otro"),
        format="json",
        HTTP_IDEMPOTENCY_KEY="crear-c1",
    )
    assert other.status_code == 422
    with company_context(company_a):
        assert PurchaseInvoice.objects.count() == 1


def test_delete_draft_but_not_registered(api, pscene, admin_a, company_a):
    client = api(admin_a)
    pk = client.post(PURCHASES, _payload(pscene), format="json").data["id"]
    deleted = client.delete(f"{PURCHASES}{pk}/", {"expected_version": 1}, format="json")
    assert deleted.status_code == 204
    with company_context(company_a):
        registered = register(pscene, pdraft(pscene)).invoice
        assert AuditLog.objects.filter(action=AuditAction.DELETE, object_id=str(pk)).exists()
    response = client.delete(f"{PURCHASES}{registered.pk}/", {"expected_version": 2}, format="json")
    assert response.status_code == 400 and "registrada" in response.data["detail"]


def test_put_patch_options_are_denied(api, pscene, admin_a, company_a):
    with company_context(company_a):
        invoice = pdraft(pscene)
    client = api(admin_a)
    assert client.put(f"{PURCHASES}{invoice.pk}/", {}, format="json").status_code in (403, 405)
    assert client.patch(f"{PURCHASES}{invoice.pk}/", {}, format="json").status_code in (403, 405)
    assert client.options(PURCHASES).status_code == 403


def test_viewer_reads_without_internal_data_and_cannot_write(api, pscene, viewer_a, company_a):
    with company_context(company_a):
        invoice = register(pscene, pdraft(pscene, notes="interna")).invoice
        draft = pdraft(pscene, number="otra")
    client = api(viewer_a)
    detail = client.get(f"{PURCHASES}{invoice.pk}/")
    assert detail.status_code == 200
    for hidden in ("supplier_address", "notes", "created_by_email", "registered_by_email"):
        assert hidden not in detail.data
    assert detail.data["supplier_city"] == "Bata"
    assert client.get(PURCHASES).status_code == 200
    assert client.post(PURCHASES, _payload(pscene), format="json").status_code == 403
    assert (
        client.post(
            f"{PURCHASES}{draft.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
        ).status_code
        == 403
    )
    assert client.delete(f"{PURCHASES}{draft.pk}/").status_code == 403
    assert (
        client.post(
            f"{PURCHASES}{draft.pk}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 403
    )
    assert client.post(SETTINGS, {"extra_expense_prefixes": []}, format="json").status_code == 403
    settings = client.get(SETTINGS)
    assert settings.status_code == 200 and "updated_by_email" not in settings.data
    assert client.get(BOOK).status_code == 200


def test_accountant_sees_internal_data_and_registers(api, pscene, accountant_a, company_a):
    with company_context(company_a):
        invoice = pdraft(pscene, notes="interna")
    client = api(accountant_a)
    detail = client.get(f"{PURCHASES}{invoice.pk}/").data
    assert detail["supplier_address"] == "Calle Proveedor 7" and detail["notes"] == "interna"
    assert detail["created_by_email"]
    response = client.post(
        f"{PURCHASES}{invoice.pk}/register/", {"expected_version": 1}, format="json"
    )
    assert response.status_code == 200
    assert response.data["registered_by_email"] == accountant_a.email
    assert (
        client.post(SETTINGS, {"extra_expense_prefixes": ["64"]}, format="json").status_code == 200
    )


def test_list_filters(api, pscene, admin_a, company_a):
    with company_context(company_a):
        register(pscene, pdraft(pscene, number="A"))
        pdraft(pscene, number="B", registration_date=None)
    client = api(admin_a)
    assert client.get(PURCHASES).data["count"] == 2
    assert client.get(PURCHASES, {"status": "registered"}).data["count"] == 1
    assert client.get(PURCHASES, {"status": "draft"}).data["count"] == 1
    assert client.get(PURCHASES, {"supplier": pscene.supplier.pk}).data["count"] == 2
    assert client.get(PURCHASES, {"date_from": "2026-03-10"}).data["count"] == 1
    assert client.get(PURCHASES, {"date_to": "2026-03-09"}).data["count"] == 0


def test_other_company_invoice_is_404_and_foreign_ids_rejected(
    api, pscene, pscene_b, admin_a, company_b
):
    with company_context(company_b):
        foreign = pdraft(pscene_b)
    client = api(admin_a)
    assert client.get(f"{PURCHASES}{foreign.pk}/").status_code == 404
    assert (
        client.post(
            f"{PURCHASES}{foreign.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{PURCHASES}{foreign.pk}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 404
    )
    assert client.delete(f"{PURCHASES}{foreign.pk}/").status_code == 404
    # Proveedor y cuenta de otra empresa: el mismo error que inexistentes.
    response = client.post(
        PURCHASES, _payload(pscene, supplier=pscene_b.supplier.pk), format="json"
    )
    assert response.status_code == 400 and "supplier" in response.data
    payload = _payload(pscene)
    payload["lines"][1]["account"] = pscene_b.accounts["622"].pk
    assert client.post(PURCHASES, payload, format="json").status_code == 400
    response = client.post(
        SETTINGS, {"payable_account": pscene_b.accounts["401"].pk}, format="json"
    )
    assert response.status_code == 400
    assert client.get(PURCHASES).data["count"] == 0


def test_settings_endpoint(api, pscene, admin_a):
    client = api(admin_a)
    data = client.get(SETTINGS).data
    assert data["purchase_journal_code"] == "ACH"
    assert data["payable_account_code"] == "401"
    assert data["default_expense_account_code"] == "601"
    assert data["extra_expense_prefixes"] == []
    assert "603" in data["expense_rule"]
    assert data["updated_by_email"] == admin_a.email
    bad = client.post(SETTINGS, {"extra_expense_prefixes": ["68"]}, format="json")
    assert bad.status_code == 400
    assert client.post(SETTINGS, {"extra_expense_prefixes": [64]}, format="json").status_code == 400
    assert client.post(SETTINGS, {}, format="json").status_code == 400
    response = client.post(SETTINGS, {"payable_account": pscene.accounts["411"].pk}, format="json")
    assert response.status_code == 400 and "40" in response.data["detail"]
    ok = client.post(SETTINGS, {"extra_expense_prefixes": ["64", "65"]}, format="json")
    assert ok.status_code == 200 and ok.data["extra_expense_prefixes"] == ["64", "65"]


def test_received_invoices_book(api, pscene, viewer_a, company_a):
    with company_context(company_a):
        register(pscene, pdraft(pscene, number="A"))
        register(pscene, pdraft(pscene, number="B"))
        pdraft(pscene, number="C")  # borrador: no entra
        # Movimiento manual a la 401 en el diario de compras: se lista aparte.
        accounting.create_entry(
            journal=pscene.journal,
            date=DAY,
            description="Anticipo",
            document_reference="ANT-1",
            lines=[
                accounting.LineInput(
                    account=pscene.accounts["401"], debit=D("300"), party=pscene.supplier
                ),
                accounting.LineInput(account=pscene.accounts["571"], credit=D("300")),
            ],
            user=pscene.admin,
        )
    response = api(viewer_a).get(BOOK, {"date_from": "2026-03-01", "date_to": "2026-03-31"})
    assert response.status_code == 200, response.data
    data = response.data
    assert "POR VERIFICAR" in data["notice"]
    assert data["totals"] == {"count": 2, "base": "2000", "total": "2000"}
    assert [row["number"] for row in data["results"]] == ["FC-2026-000001", "FC-2026-000002"]
    row = data["results"][0]
    assert row["supplier_invoice_number"] == "A"
    assert row["supplier_invoice_date"] == "2026-03-05"
    assert row["registration_date"] == "2026-03-10"
    assert row["supplier_name"] == "Proveedor Uno SL" and row["supplier_tax_id"] == "P-001"
    assert row["base"] == row["total"] == "1000"
    check = data["ledger_check"]
    assert check["balanced"] is True
    assert check["invoice_entries_credit"] == "2000" and check["difference"] == "0"
    assert check["journal_code"] == "ACH"
    manual = check["manual_movements"]
    assert manual["count"] == 1 and manual["debit_total"] == "300" and manual["net"] == "300"
    assert manual["results"][0]["document_reference"] == "ANT-1"


def test_book_search_only_chooses_rows(api, pscene, admin_a, company_a):
    with company_context(company_a):
        first = register(pscene, pdraft(pscene, number="AAA-1")).invoice
        register(pscene, pdraft(pscene, number="BBB-2"))
    client = api(admin_a)
    period = {"date_from": "2026-03-01", "date_to": "2026-03-31"}
    whole = client.get(BOOK, period).data

    def book(term):
        return client.get(BOOK, {**period, "search": term}).data

    for term in ("aaa-1", first.number.lower()):
        data = book(term)
        assert [row["number"] for row in data["results"]] == [first.number]
        assert data["totals"] == whole["totals"] and data["totals"]["count"] == 2
        assert data["ledger_check"] == whole["ledger_check"]
    assert len(book("proveedor uno")["results"]) == 2
    assert book("no existe")["results"] == []
    assert client.get(BOOK, {**period, "search": "x" * 201}).status_code == 400


def test_book_is_empty_outside_period_and_strict_params(api, pscene, admin_a, company_a):
    with company_context(company_a):
        register(pscene, pdraft(pscene))
    client = api(admin_a)
    data = client.get(BOOK, {"date_from": "2026-04-01", "date_to": "2026-04-30"}).data
    assert data["totals"]["count"] == 0 and data["ledger_check"]["balanced"] is True
    assert client.get(BOOK, {"foo": "1"}).status_code == 400
    assert client.get(BOOK, {"page_size": "501"}).status_code == 400


def test_book_of_other_company_is_not_visible(api, pscene, pscene_b, admin_a, company_b):
    with company_context(company_b):
        register(pscene_b, pdraft(pscene_b))
    data = api(admin_a).get(BOOK, {"date_from": "2026-01-01", "date_to": "2026-12-31"}).data
    assert data["totals"]["count"] == 0
    assert data["ledger_check"]["manual_movements"]["count"] == 0


# ------------------------------------------------------------------ límites de frecuencia


def test_purchase_reads_have_their_own_limit(api, pscene, admin_a, company_a, settings):
    """Mismo valor que las facturas de venta (``INVOICE_READ_THROTTLE_RATE``) pero
    contador propio: agotar el de compras no afecta a las ventas."""
    settings.INVOICE_READ_THROTTLE_RATE = "2/min"
    with company_context(company_a):
        invoice = pdraft(pscene)
    client = api(admin_a)
    assert client.get(PURCHASES).status_code == 200
    assert client.get(f"{PURCHASES}{invoice.pk}/").status_code == 200
    response = client.get(PURCHASES)
    assert response.status_code == 429 and "Retry-After" in response
    assert client.get(BASE + "invoices/").status_code == 200
    # Las escrituras no usan el límite de lectura.
    edit = client.post(
        f"{PURCHASES}{invoice.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
    )
    assert edit.status_code == 200


def test_purchase_settings_reads_have_their_own_limit(api, pscene, admin_a, settings):
    settings.INVOICING_CONFIG_READ_THROTTLE_RATE = "1/min"
    client = api(admin_a)
    assert client.get(SETTINGS).status_code == 200
    assert client.get(SETTINGS).status_code == 429
    assert client.get(BASE + "settings/").status_code == 200  # contador de ventas aparte
    assert client.post(SETTINGS, {"extra_expense_prefixes": []}, format="json").status_code == 200


def test_writes_use_the_write_limit(api, pscene, admin_a, settings):
    settings.ACCOUNTING_WRITE_THROTTLE_RATE = "1/min"
    client = api(admin_a)
    assert client.post(PURCHASES, _payload(pscene), format="json").status_code == 201
    response = client.post(PURCHASES, _payload(pscene, notes="2"), format="json")
    assert response.status_code == 429


def test_book_uses_the_report_limit(api, pscene, admin_a, settings):
    settings.ACCOUNTING_REPORT_THROTTLE_RATE = "1/min"
    client = api(admin_a)
    assert client.get(BOOK).status_code == 200
    assert client.get(BOOK).status_code == 429


# ------------------------------------------------------------ matriz de permisos


@pytest.mark.parametrize(
    ("role", "allowed"),
    [("admin", True), ("accountant", True), ("viewer", False)],
)
def test_write_permission_matrix(api, pscene, member, company_a, role, allowed):
    user = pscene.admin if role == "admin" else member(role)
    with company_context(company_a):
        edit_me, delete_me, register_me = (pdraft(pscene, number=f"M-{n}") for n in range(3))
    client = api(user)
    expected_create = 201 if allowed else 403
    expected_ok = 200 if allowed else 403
    assert client.post(PURCHASES, _payload(pscene), format="json").status_code == expected_create
    edit = client.post(
        f"{PURCHASES}{edit_me.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
    )
    assert edit.status_code == expected_ok
    deleted = client.delete(f"{PURCHASES}{delete_me.pk}/", {"expected_version": 1}, format="json")
    assert deleted.status_code == (204 if allowed else 403)
    reg = client.post(
        f"{PURCHASES}{register_me.pk}/register/", {"expected_version": 1}, format="json"
    )
    assert reg.status_code == expected_ok
    settings_post = client.post(SETTINGS, {"extra_expense_prefixes": ["65"]}, format="json")
    assert settings_post.status_code == expected_ok
    for url in (PURCHASES, f"{PURCHASES}{edit_me.pk}/", SETTINGS, BOOK):
        assert client.get(url).status_code == 200


def test_user_without_membership_gets_403(api, pscene, make_user):
    outsider = make_user("outsider.purchases@example.com")
    client = api(outsider)
    assert client.get(PURCHASES).status_code == 403
    assert client.get(BOOK).status_code == 403


def test_list_has_no_n_plus_one(api, pscene, admin_a, company_a):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    client = api(admin_a)
    with company_context(company_a):
        register(pscene, pdraft(pscene, number="Q-0"))
    with CaptureQueriesContext(connection) as one:
        assert client.get(PURCHASES).status_code == 200
    with company_context(company_a):
        for n in range(1, 5):
            register(pscene, pdraft(pscene, number=f"Q-{n}"))
    with CaptureQueriesContext(connection) as five:
        assert client.get(PURCHASES).data["count"] == 5
    assert len(five) == len(one)


def test_preview_matches_draft_without_writing(api, pscene, admin_a, viewer_a, company_a):
    client = api(admin_a)
    url = PURCHASES + "preview/"
    payload = _payload(pscene)
    values = {
        "lines": [
            {k: v for k, v in line.items() if k in ("quantity", "unit_price", "discount_percent")}
            for line in payload["lines"]
        ]
    }
    assert api(viewer_a).post(url, values, format="json").status_code == 403
    preview = client.post(url, values, format="json")
    assert preview.status_code == 200, preview.data
    assert preview.data == {"amounts": ["3001", "500"], "currency": "XAF", "total": "3501"}
    with company_context(company_a):
        assert not PurchaseInvoice.objects.exists()
    created = client.post(PURCHASES, payload, format="json").data
    assert preview.data["total"] == created["total"]
    assert preview.data["amounts"] == [line["amount"] for line in created["lines"]]
    values["lines"][0]["unit_price"] = 42
    invalid = client.post(url, values, format="json")
    assert invalid.status_code == 400
    assert invalid.data["error_codes"]["lines"][0]["unit_price"]
    values["lines"][0] = {"quantity": "99999999999999", "unit_price": "9999999999999999"}
    overflow = client.post(url, values, format="json")
    assert overflow.status_code == 400
    assert overflow.data["code"] == "amount_limit"
    assert overflow.data["field"] == "lines.0"
    settings = client.get(SETTINGS).data
    assert settings["max_amount"] == str(accounting.MAX_AMOUNT)
    assert "603" in settings["expense_rule_data"]["excluded_prefixes"]
    assert "60x9" in settings["expense_rule_data"]["excluded_patterns"]


def test_draft_notices_search_and_total_check(api, pscene, admin_a, company_a):
    client = api(admin_a)
    first = client.post(PURCHASES, _payload(pscene), format="json").data
    second = client.post(PURCHASES, _payload(pscene, supplier_total="5000"), format="json").data
    url = PURCHASES + str(second["id"]) + "/"
    notices = client.get(url).data
    assert (
        notices["warning_codes"]
        == second["warning_codes"]
        == ["duplicate_draft", "supplier_total_mismatch"]
    )
    assert notices["warnings"] == second["warnings"]
    assert client.get(PURCHASES, {"search": "f-2026/77"}).data["count"] == 2
    assert client.get(PURCHASES, {"search": "no_encontrado"}).data["count"] == 0
    assert client.get(PURCHASES, {"search": first["supplier_name"]}).data["count"] == 2
    path = PURCHASES + str(first["id"]) + "/register/"
    stale = client.post(path, {"expected_total": "3499", "expected_version": 1}, format="json")
    assert stale.status_code == 400 and stale.data["code"] == "stale_total"
    assert stale.data["field"] == "expected_total"
    done = client.post(path, {"expected_total": "3501", "expected_version": 1}, format="json")
    assert done.status_code == 200 and done.data["warning_codes"][0] == "vat_not_registered"
    assert done.data["number"] == "FC-2026-000001"
    assert client.get(PURCHASES, {"search": done.data["number"]}).data["count"] == 1
    assert client.get(url).data["warning_codes"][0] == "duplicate_registered"
    with company_context(company_a):
        edit_party(pscene.supplier, name="Nuevo nombre del proveedor", user=admin_a)
    # Las registradas conservan el nombre original y los borradores siguen al tercero.
    old = client.get(PURCHASES, {"search": first["supplier_name"]}).data
    assert [row["id"] for row in old["results"]] == [first["id"]]
    new = client.get(PURCHASES, {"search": "nuevo nombre"}).data
    assert [row["id"] for row in new["results"]] == [second["id"]]
    assert (
        client.get(PURCHASES, {"search": "nuevo nombre", "status": "registered"}).data["count"] == 0
    )


def test_close_status_links_purchases(api, pscene, admin_a, company_a):
    from apps.accounting.models import FiscalYear

    with company_context(company_a):
        year = FiscalYear.objects.get(start_date__lte=DAY, end_date__gte=DAY)
        invoice = pdraft(pscene)
    url = f"/api/accounting/fiscal-years/{year.pk}/close-status/"
    client = api(admin_a)

    def status():
        response = client.get(url)
        assert response.status_code == 200, response.content
        return {item["key"]: item for item in response.json()["tasks"]}

    pending = status()["purchases"]
    assert pending["status"] == "pending"
    assert pending["items"][0]["id"] == invoice.pk
    with company_context(company_a):
        register(pscene, invoice)
    tasks = status()
    assert tasks["purchases"]["status"] == "done"
    assert tasks["issued"]["status"] == tasks["received"]["status"] == "done"
    assert tasks["parties"]["status"] == "done"


def test_close_status_pagination_and_chronology(api, pscene, admin_a, company_a):
    from datetime import timedelta

    from apps.accounting.models import FiscalYear

    with company_context(company_a):
        year = FiscalYear.objects.get(start_date__lte=DAY, end_date__gte=DAY)
        register(pscene, pdraft(pscene, number="FC-A"))
        late = register(
            pscene, pdraft(pscene, number="FC-B", registration_date=DAY - timedelta(days=1))
        ).invoice
        drafts = [pdraft(pscene, number=f"N-{i}") for i in range(13)]
        pdraft(pscene, number="out", registration_date=year.end_date + timedelta(days=1))

    url = f"/api/accounting/fiscal-years/{year.pk}/close-status/"
    response = api(admin_a).get(url, {"task": "purchases", "page": 2})
    assert response.status_code == 200, response.content
    tasks = {item["key"]: item for item in response.json()["tasks"]}
    assert tasks["purchases"]["count"] == 13
    assert tasks["purchases"]["items"] == [{"id": drafts[-1].pk, "label": "N-12"}]
    assert tasks["chronology"]["status"] == "pending"
    assert tasks["chronology"]["items"] == [{"id": late.pk, "label": late.number}]
