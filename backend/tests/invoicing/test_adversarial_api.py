"""Pruebas adversariales de la API de facturación (función 6a).

Complementan ``test_api.py``: entrada estricta (importes, fechas, líneas), ids de otra
empresa en cada campo y filtro, permisos por rol con la regla vigente (configuración:
admin y contador; datos fiscales: solo admin), lector sin dirección del cliente también
en borradores, Idempotency-Key (otro cuerpo, clave inválida, reintento tras un error) y
libro registro (parámetros estrictos, totales, paginación, aislamiento).
"""

import datetime

import pytest

from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.invoicing.models import Invoice, InvoiceStatus
from tests.conftest import company_host

from .helpers import DAY, draft, issue

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
INVOICES = BASE + "invoices/"
SETTINGS = BASE + "settings/"
PROFILE = BASE + "company-profile/"
BOOK = BASE + "reports/issued-invoices/"
MARCH = {"date_from": "2026-03-01", "date_to": "2026-03-31"}


@pytest.fixture
def api(client_for, company_a):
    def _api(user, company=None):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company or company_a),
        )
        return client

    return _api


def _line(**extra):
    return {"description": "Servicio", "quantity": "1", "unit_price": "1000", **extra}


def _payload(scene, lines=None, **extra):
    return {
        "customer": scene.customer.pk,
        "issue_date": DAY.isoformat(),
        "lines": [_line()] if lines is None else lines,
        **extra,
    }


def _count(company):
    with company_context(company):
        return Invoice.objects.count()


# ----------------------------------------------------------------- entrada estricta


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", "-1"),
        ("quantity", "1.00001"),
        ("quantity", "1e3"),
        ("quantity", " 1"),
        ("quantity", "1,5"),
        ("quantity", "NaN"),
        ("quantity", "Infinity"),
        ("quantity", "0"),
        ("quantity", "0.0000"),
        ("quantity", 1),
        ("quantity", 1.5),
        ("quantity", True),
        ("unit_price", "-0.01"),
        ("unit_price", "100000000000000000"),
        ("unit_price", "1.12345"),
        ("discount_percent", "100.01"),
        ("discount_percent", "101"),
        ("discount_percent", "-1"),
        ("discount_percent", "10.123"),
        ("discount_percent", 10),
        ("description", ""),
        ("description", "a" * 256),
        ("description", "con\x00nulo"),
        ("account", "abc"),
        ("account", 0),
    ],
)
def test_invalid_line_values_are_rejected_without_creating_anything(
    api, scene, admin_a, company_a, field, value
):
    response = api(admin_a).post(
        INVOICES, _payload(scene, [_line(**{field: value})]), format="json"
    )
    assert response.status_code == 400, response.data
    assert _count(company_a) == 0


def test_unknown_line_field_is_rejected(api, scene, admin_a, company_a):
    response = api(admin_a).post(INVOICES, _payload(scene, [_line(vat_rate="15")]), format="json")
    assert response.status_code == 400
    assert _count(company_a) == 0


@pytest.mark.parametrize(
    "value", ["2026-03-10T00:00:00", "10/03/2026", "2026-02-30", "2026-3-10", 20260310]
)
def test_invalid_dates_are_rejected(api, scene, admin_a, company_a, value):
    for field in ("issue_date", "due_date"):
        response = api(admin_a).post(INVOICES, _payload(scene, **{field: value}), format="json")
        assert response.status_code == 400, (field, value)
    assert _count(company_a) == 0


def test_more_than_200_lines_is_400_and_200_is_accepted(api, scene, admin_a, company_a):
    client = api(admin_a)
    response = client.post(INVOICES, _payload(scene, [_line()] * 201), format="json")
    assert response.status_code == 400
    response = client.post(INVOICES, _payload(scene, [_line()] * 200), format="json")
    assert response.status_code == 201
    assert response.data["total"] == "200000"
    assert len(response.data["lines"]) == 200


def test_huge_amounts_are_exact_in_the_response(api, scene, admin_a):
    client = api(admin_a)
    payload = _payload(scene, [_line(quantity="100", unit_price="9999999999999999.99")])
    response = client.post(INVOICES, payload, format="json")
    assert response.status_code == 201, response.data
    assert response.data["total"] == "999999999999999999"
    issued = client.post(
        f"{INVOICES}{response.data['id']}/issue/", {"expected_version": 1}, format="json"
    )
    assert issued.status_code == 200, issued.data
    assert issued.data["total"] == "999999999999999999"
    over = _payload(scene, [_line(quantity="100", unit_price="9999999999999999.995")])
    assert client.post(INVOICES, over, format="json").status_code == 400


def test_issue_with_a_body_is_rejected(api, scene, admin_a, company_a):
    with company_context(company_a):
        invoice = draft(scene)
    response = api(admin_a).post(
        f"{INVOICES}{invoice.pk}/issue/", {"number": "FV-2026-000099"}, format="json"
    )
    assert response.status_code == 400
    with company_context(company_a):
        assert Invoice.objects.get(pk=invoice.pk).status == InvoiceStatus.DRAFT


def test_edit_cannot_set_status_number_or_total(api, scene, admin_a, company_a):
    with company_context(company_a):
        invoice = draft(scene)
    client = api(admin_a)
    for body in ({"status": "issued"}, {"number": "FV-2026-000001"}, {"total": "1"}, {}):
        response = client.post(f"{INVOICES}{invoice.pk}/edit/", body, format="json")
        assert response.status_code == 400, body


def test_issue_errors_are_400_with_a_clear_message(api, scene, admin_a, company_a):
    client = api(admin_a)
    future = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    pk = client.post(INVOICES, _payload(scene, issue_date=future), format="json").data["id"]
    response = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 400
    assert "posterior a hoy" in response.data["detail"]
    with company_context(company_a):
        assert not AuditLog.objects.filter(action=AuditAction.ISSUE).exists()


# ---------------------------------------------------------------- multiempresa


def test_ids_of_another_company_are_rejected_in_every_field(
    api, scene, scene_b, admin_a, company_a, company_b
):
    client = api(admin_a)
    foreign_line = [_line(account=scene_b.accounts["701"].pk)]
    assert client.post(INVOICES, _payload(scene, foreign_line), format="json").status_code == 400
    response = client.post(INVOICES, _payload(scene, customer=scene_b.customer.pk), format="json")
    assert response.status_code == 400
    assert _count(company_a) == 0

    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    for body in ({"customer": scene_b.customer.pk}, {"lines": foreign_line}):
        assert client.post(f"{INVOICES}{pk}/edit/", body, format="json").status_code == 400
    for body in (
        {"sales_journal": scene_b.journal.pk},
        {"receivable_account": scene_b.accounts["411"].pk},
        {"default_revenue_account": scene_b.accounts["701"].pk},
    ):
        response = client.post(SETTINGS, body, format="json")
        assert response.status_code == 400, body
    assert client.get(SETTINGS).data["sales_journal_code"] == "VEN"
    with company_context(company_a):
        invoice = Invoice.objects.get(pk=pk)
        assert invoice.customer_id == scene.customer.pk
        assert list(invoice.lines.values_list("account__code", flat=True)) == ["701"]


def test_invoices_of_another_company_never_leak(api, scene, scene_b, admin_a, company_a, company_b):
    with company_context(company_b):
        foreign_draft = draft(scene_b)
        foreign_issued = issue(scene_b, draft(scene_b)).invoice
    with company_context(company_a):
        issue(scene, draft(scene))
    client = api(admin_a)
    listing = client.get(INVOICES)
    assert listing.data["count"] == 1
    assert client.get(INVOICES, {"customer": str(scene_b.customer.pk)}).data["count"] == 0
    for invoice in (foreign_draft, foreign_issued):
        assert client.get(f"{INVOICES}{invoice.pk}/").status_code == 404
        response = client.post(
            f"{INVOICES}{invoice.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
        )
        assert response.status_code == 404
    book = client.get(BOOK, MARCH).data
    assert book["totals"] == {"count": 1, "total": "1000"}
    assert [row["customer"] for row in book["results"]] == [scene.customer.pk]


def test_user_of_company_a_cannot_select_company_b(api, scene, scene_b, admin_a, company_b):
    client = api(admin_a, company=company_b)
    for url in (INVOICES, SETTINGS, PROFILE, BOOK):
        assert client.get(url).status_code in (403, 404), url
    assert client.post(INVOICES, _payload(scene_b), format="json").status_code in (403, 404)
    assert _count(company_b) == 0


# ---------------------------------------------------------------------- permisos


def test_accountant_can_change_settings_but_not_fiscal_profile(api, scene, accountant_a, company_a):
    client = api(accountant_a)
    response = client.post(
        SETTINGS, {"default_revenue_account": scene.accounts["706"].pk}, format="json"
    )
    assert response.status_code == 200, response.data
    assert response.data["default_revenue_account_code"] == "706"
    assert response.data["updated_by_email"] == accountant_a.email
    assert client.post(PROFILE, {"city": "Bata"}, format="json").status_code == 403
    with company_context(company_a):
        log = AuditLog.objects.filter(object_type="invoicing.InvoicingSettings").latest("id")
        assert log.user == accountant_a


def test_viewer_cannot_change_settings_or_profile(api, scene, viewer_a, company_a):
    client = api(viewer_a)
    body = {"default_revenue_account": scene.accounts["706"].pk}
    assert client.post(SETTINGS, body, format="json").status_code == 403
    assert client.post(PROFILE, {"city": "Bata"}, format="json").status_code == 403
    assert client.get(SETTINGS).data["default_revenue_account_code"] == "701"


def test_viewer_cannot_edit_drafts(api, scene, viewer_a, company_a):
    with company_context(company_a):
        invoice = draft(scene)
    client = api(viewer_a)
    response = client.post(
        f"{INVOICES}{invoice.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
    )
    assert response.status_code == 403
    with company_context(company_a):
        assert Invoice.objects.get(pk=invoice.pk).notes == ""


def test_viewer_never_sees_customer_address_in_drafts_list_or_book(api, scene, viewer_a, company_a):
    with company_context(company_a):
        pending = draft(scene)
        issue(scene, draft(scene))
    client = api(viewer_a)
    detail = client.get(f"{INVOICES}{pending.pk}/")
    assert detail.status_code == 200
    assert "customer_address" not in detail.data
    assert "Avenida 3" not in str(detail.data)
    assert "Avenida 3" not in str(client.get(INVOICES).data)
    assert "Avenida 3" not in str(client.get(BOOK, MARCH).data)


def test_admin_and_accountant_see_customer_address_in_draft(api, scene, admin_a, accountant_a):
    with company_context(scene.customer.company_id):
        pending = draft(scene)
    for user in (admin_a, accountant_a):
        assert api(user).get(f"{INVOICES}{pending.pk}/").data["customer_address"] == "Avenida 3"


# -------------------------------------------------------------- Idempotency-Key


def test_same_create_key_with_another_body_is_422(api, scene, admin_a, company_a):
    client = api(admin_a)
    first = client.post(INVOICES, _payload(scene), format="json", HTTP_IDEMPOTENCY_KEY="k-1")
    assert first.status_code == 201
    other = _payload(scene, notes="otra")
    again = client.post(INVOICES, other, format="json", HTTP_IDEMPOTENCY_KEY="k-1")
    assert again.status_code == 422
    assert _count(company_a) == 1


def test_create_replay_does_not_audit_twice(api, scene, admin_a, company_a):
    client = api(admin_a)
    for _ in range(3):
        response = client.post(
            INVOICES, _payload(scene), format="json", HTTP_IDEMPOTENCY_KEY="k-audit"
        )
        assert response.status_code == 201
    with company_context(company_a):
        assert (
            AuditLog.objects.filter(
                object_type="invoicing.Invoice", action=AuditAction.CREATE
            ).count()
            == 1
        )


@pytest.mark.parametrize("key", ["con espacio", "", "a" * 256, "ñ"])
def test_invalid_idempotency_key_is_400(api, scene, admin_a, company_a, key):
    response = api(admin_a).post(INVOICES, _payload(scene), format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert response.status_code == 400
    assert _count(company_a) == 0


def test_failed_issue_does_not_store_the_key_and_retry_succeeds(api, scene, admin_a):
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene, lines=[]), format="json").data["id"]
    url = f"{INVOICES}{pk}/issue/"
    failed = client.post(
        url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="emitir-1"
    )
    assert failed.status_code == 400 and failed.data["code"] == "required"
    assert (
        client.post(
            f"{INVOICES}{pk}/edit/", {"expected_version": 1, "lines": [_line()]}, format="json"
        ).status_code
        == 200
    )
    # Otra huella (versión 2): si la clave se hubiera guardado, daría 422.
    retry = client.post(
        url, {"expected_version": 2}, format="json", HTTP_IDEMPOTENCY_KEY="emitir-1"
    )
    assert retry.status_code == 200, retry.data
    assert "Idempotent-Replayed" not in retry
    assert retry.data["number"] == "FV-2026-000001"


def test_issue_key_is_scoped_to_the_invoice(api, scene, admin_a):
    client = api(admin_a)
    pks = [client.post(INVOICES, _payload(scene), format="json").data["id"] for _ in range(2)]
    numbers = []
    for pk in pks:
        response = client.post(
            f"{INVOICES}{pk}/issue/",
            {"expected_version": 1},
            format="json",
            HTTP_IDEMPOTENCY_KEY="misma",
        )
        assert response.status_code == 200
        numbers.append(response.data["number"])
    assert numbers == ["FV-2026-000001", "FV-2026-000002"]


def test_issue_replay_does_not_consume_a_second_number(api, scene, admin_a, company_a):
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene), format="json").data["id"]
    for _ in range(3):
        client.post(
            f"{INVOICES}{pk}/issue/",
            {"expected_version": 1},
            format="json",
            HTTP_IDEMPOTENCY_KEY="e",
        )
    other = client.post(INVOICES, _payload(scene), format="json").data["id"]
    response = client.post(f"{INVOICES}{other}/issue/", {"expected_version": 1}, format="json")
    assert response.data["number"] == "FV-2026-000002"
    with company_context(company_a):
        assert AuditLog.objects.filter(action=AuditAction.ISSUE).count() == 2


# ------------------------------------------------------------- libro registro


@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "2026-03-31", "date_to": "2026-03-01"},
        {"page_size": "0"},
        {"page_size": "501"},
        {"page_size": "1.0"},
        {"page": "0"},
        {"page": "-1"},
        {"page": "abc"},
        {"date_from": "2026-3-1"},
        {"date_to": "2026-02-30"},
        {"status": "issued"},
        {"customer": "1"},
    ],
)
def test_book_rejects_invalid_or_unknown_params(api, scene, viewer_a, params):
    assert api(viewer_a).get(BOOK, params).status_code == 400, params


def test_book_rejects_repeated_params(api, scene, viewer_a):
    response = api(viewer_a).get(BOOK + "?date_from=2026-03-01&date_from=2026-03-02")
    assert response.status_code == 400


def test_book_paginates_with_totals_of_the_whole_period(api, scene, accountant_a, company_a):
    with company_context(company_a):
        for n, price in enumerate(("100", "200", "300", "400", "500")):
            issue(scene, draft(scene, [_ln(price)], issue_date=DAY + datetime.timedelta(days=n)))
        draft(scene)  # borrador: no entra
        issue(scene, draft(scene, [_ln("9")], issue_date=datetime.date(2026, 4, 1)))
    client = api(accountant_a)
    pages = [client.get(BOOK, {**MARCH, "page_size": "2", "page": str(p)}).data for p in (1, 2, 3)]
    assert all(page["totals"] == {"count": 5, "total": "1500"} for page in pages)
    numbers = [row["number"] for page in pages for row in page["results"]]
    assert numbers == [f"FV-2026-{n:06d}" for n in range(1, 6)]
    assert [len(page["results"]) for page in pages] == [2, 2, 1]
    assert client.get(BOOK, {**MARCH, "page_size": "2", "page": "4"}).status_code == 404
    assert client.get(BOOK, {**MARCH, "page_size": "500"}).status_code == 200


def test_book_rows_match_invoice_snapshot_and_entry(api, scene, admin_a, company_a):
    with company_context(company_a):
        invoice = issue(scene, draft(scene)).invoice
        from apps.parties import services as party_services

        party_services.edit_party(scene.customer, user=admin_a, name="Renombrado", tax_id="NEW")
    row = api(admin_a).get(BOOK, MARCH).data["results"][0]
    assert row["customer_name"] == "Cliente Uno SL"  # copia fija, no la ficha actual
    assert row["customer_tax_id"] == "C-001"
    assert row["journal_entry"] == invoice.journal_entry_id
    assert row["due_date"] == invoice.due_date.isoformat()
    assert row["total"] == "1000"


def test_book_without_invoices_is_empty_not_an_error(api, scene, viewer_a):
    data = api(viewer_a).get(BOOK, MARCH).data
    assert data["totals"] == {"count": 0, "total": "0"}
    assert data["results"] == []


def _ln(price):
    from .helpers import ln

    return ln(price=price)
