"""Pruebas adversariales de la API de facturas de compra (función 6b).

Complementan ``test_purchase_api.py``: entrada estricta (campos extra, tipos, importes
como número, notación científica, negativos, demasiados decimales, espacios, cifras no
ASCII), fechas, número del proveedor, permisos por rol y membresía desactivada, lector
sin campos internos también en borradores, aislamiento entre empresas por subdominio,
Idempotency-Key (otro cuerpo, otro usuario, otra empresa, otra factura, reintento tras
un error) y reversión del asiento de compra por la API.

Los defectos encontrados se marcaban ``xfail(strict=True)``; los dos de este archivo
(importe con salto de línea final y número del proveedor como número JSON) están
corregidos y sus pruebas son normales, con las mismas aserciones.
"""

import pytest

from apps.core.models import Membership, Role
from apps.core.tenancy import company_context
from apps.invoicing.models import PurchaseInvoice, PurchaseInvoiceStatus
from tests.conftest import access_token_for, company_host

from .purchase_helpers import DAY, SUPPLIER_DAY, pdraft, register

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
PURCHASES = BASE + "purchase-invoices/"
SETTINGS = BASE + "purchase-settings/"
BOOK = BASE + "reports/received-invoices/"
ENTRIES = "/api/accounting/entries/"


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
    return {"description": "Material", "quantity": "1", "unit_price": "1000", **extra}


def _payload(scene, lines=None, **extra):
    return {
        "supplier": scene.supplier.pk,
        "supplier_invoice_number": "F-2026/77",
        "supplier_invoice_date": SUPPLIER_DAY.isoformat(),
        "registration_date": DAY.isoformat(),
        "supplier_total": "1000",
        "lines": [_line()] if lines is None else lines,
        **extra,
    }


def _count(company, **filters):
    with company_context(company):
        return PurchaseInvoice.objects.filter(**filters).count()


# ============================================================ entrada estricta


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", 1),
        ("quantity", 1.5),
        ("unit_price", 1000.0),
        ("quantity", True),
        ("quantity", None),
        ("quantity", "1e3"),
        ("unit_price", "1E3"),
        ("quantity", "-1"),
        ("unit_price", "-1000"),
        ("quantity", "+1"),
        ("quantity", "1.00001"),
        ("unit_price", "1000.00001"),
        ("discount_percent", "10.001"),
        ("discount_percent", "-5"),
        ("discount_percent", "1000"),
        ("quantity", " 1"),
        ("quantity", "1 "),
        ("quantity", "1,5"),
        ("quantity", "\u0661"),  # cifra arábigo-índica
        ("quantity", "１"),  # cifra de ancho completo
        ("quantity", "0x10"),
        ("quantity", "NaN"),
        ("unit_price", "Infinity"),
        ("quantity", ""),
        ("quantity", "."),
        ("quantity", "1."),
        ("quantity", ".5"),
        ("quantity", "123456789012345"),  # 15 enteros
        ("unit_price", "12345678901234567"),  # 17 enteros
        ("quantity", "0"),
        ("discount_percent", "100.01"),
        ("account", "1"),
        ("account", 1.0),
        ("account", True),
        ("account", 0),
        ("account", -1),
        ("account", 2**63),
        ("amount", "1000"),  # campo de salida
        ("line_no", 1),
        ("company", 1),
    ],
)
def test_bad_line_values_are_rejected_without_creating_anything(
    api, pscene, admin_a, company_a, field, value
):
    response = api(admin_a).post(
        PURCHASES, _payload(pscene, lines=[_line(**{field: value})]), format="json"
    )
    assert response.status_code == 400, (field, value, response.data)
    assert _count(company_a) == 0


@pytest.mark.parametrize("value", ["1000\n", "1\n"])
def test_amount_with_trailing_newline_is_rejected(api, pscene, admin_a, company_a, value):
    response = api(admin_a).post(
        PURCHASES, _payload(pscene, lines=[_line(unit_price=value)]), format="json"
    )
    assert response.status_code == 400
    assert _count(company_a) == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("status", "registered"),
        ("number", "FC-2026-000001"),
        ("total", "1000"),
        ("currency", "EUR"),
        ("company", 1),
        ("journal_entry", 1),
        ("fiscal_year", 1),
        ("sequence_number", 1),
        ("supplier_name", "Otro"),
        ("supplier_invoice_number_normalized", "X"),
        ("registered_by", 1),
        ("created_by", 1),
        ("id", 999),
    ],
)
def test_unknown_or_protected_top_level_fields_are_rejected(
    api, pscene, admin_a, company_a, field, value
):
    client = api(admin_a)
    response = client.post(PURCHASES, _payload(pscene, **{field: value}), format="json")
    assert response.status_code == 400, response.data
    assert _count(company_a) == 0
    with company_context(company_a):
        draft = pdraft(pscene)
    edit = client.post(
        f"{PURCHASES}{draft.pk}/edit/", {"expected_version": 1, field: value}, format="json"
    )
    assert edit.status_code == 400


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("supplier", "abc"),
        ("supplier", None),
        ("supplier", 0),
        ("supplier", -1),
        ("supplier", True),
        ("supplier", [1]),
        ("supplier_invoice_date", "2026-3-5"),
        ("supplier_invoice_date", "05/03/2026"),
        ("supplier_invoice_date", "20260305"),
        ("supplier_invoice_date", "2026-W10-4"),
        ("supplier_invoice_date", "2026-03-05T00:00:00"),
        ("supplier_invoice_date", "２０２６-03-05"),
        ("supplier_invoice_date", None),
        ("supplier_invoice_date", "2026-02-30"),
        ("registration_date", "2026-03-04"),  # anterior a la del proveedor
        ("due_date", "2026-03-04"),
        ("supplier_invoice_number", ""),
        ("supplier_invoice_number", "   "),
        ("supplier_invoice_number", "F\u200b1"),
        ("supplier_invoice_number", "F\u202e1"),
        ("supplier_invoice_number", "F\x001"),
        ("supplier_invoice_number", "x" * 61),
        ("supplier_invoice_number", None),
        ("supplier_invoice_number", ["F-1"]),
        ("supplier_invoice_number", {"n": "F-1"}),
        ("notes", "a\nb"),
        ("notes", "x" * 501),
        ("lines", {"description": "x"}),
        ("lines", "x"),
        ("lines", [_line()] * 201),
    ],
)
def test_bad_header_values_are_rejected(api, pscene, admin_a, company_a, field, value):
    response = api(admin_a).post(PURCHASES, _payload(pscene, **{field: value}), format="json")
    assert response.status_code == 400, (field, response.data)
    assert _count(company_a) == 0


@pytest.mark.parametrize("value", [123, 1.10])
def test_supplier_number_sent_as_json_number_is_rejected(api, pscene, admin_a, company_a, value):
    response = api(admin_a).post(
        PURCHASES, _payload(pscene, supplier_invoice_number=value), format="json"
    )
    assert response.status_code == 400
    assert _count(company_a) == 0


def test_supplier_number_is_trimmed_and_kept_otherwise_unchanged(api, pscene, admin_a):
    response = api(admin_a).post(
        PURCHASES,
        _payload(pscene, supplier_invoice_number="  Ｆ-001/b  "),
        format="json",
    )
    assert response.status_code == 201, response.data
    assert response.data["supplier_invoice_number"] == "Ｆ-001/b"


def test_future_supplier_date_is_rejected(api, pscene, admin_a, company_a):
    response = api(admin_a).post(
        PURCHASES,
        _payload(pscene, supplier_invoice_date="2099-01-01", registration_date=None),
        format="json",
    )
    assert response.status_code == 400 and "posterior a hoy" in response.data["detail"]


def test_edit_rejects_nulls_and_empty_body(api, pscene, admin_a, company_a):
    with company_context(company_a):
        invoice = pdraft(pscene)
    client = api(admin_a)
    url = f"{PURCHASES}{invoice.pk}/edit/"
    for body in ({}, {"supplier": None}, {"lines": None}, {"supplier_invoice_number": None}):
        body = {**body, "expected_version": 1}
        assert client.post(url, body, format="json").status_code == 400, body
    # registration_date y due_date sí admiten null (vuelven a "sin indicar").
    response = client.post(
        url, {"registration_date": None, "due_date": None, "expected_version": 1}, format="json"
    )
    assert response.status_code == 200
    assert response.data["registration_date"] is None


def test_register_and_delete_reject_a_body_and_query_params(api, pscene, admin_a, company_a):
    with company_context(company_a):
        invoice = pdraft(pscene)
    client = api(admin_a)
    url = f"{PURCHASES}{invoice.pk}/register/"
    assert client.post(url, {"force": True}, format="json").status_code == 400
    assert client.post(url + "?force=1", {}, format="json").status_code == 400
    assert client.delete(f"{PURCHASES}{invoice.pk}/", {"x": 1}, format="json").status_code == 400
    assert client.get(f"{PURCHASES}{invoice.pk}/?x=1").status_code == 400
    assert _count(company_a, status=PurchaseInvoiceStatus.DRAFT) == 1


@pytest.mark.parametrize(
    "params",
    [
        {"status": "cancelled"},
        {"supplier": "abc"},
        {"supplier": "1.0"},
        {"date_from": "2026-03-31", "date_to": "2026-03-01"},
        {"date_from": "20260301"},
        {"page": "0"},
        {"ordering": "-total"},
        {"search": "x" * 201},
    ],
)
def test_list_filters_are_strict(api, pscene, admin_a, params):
    assert api(admin_a).get(PURCHASES, params).status_code == 400


def test_registered_invoice_cannot_be_edited_or_deleted_by_api(api, pscene, admin_a, company_a):
    with company_context(company_a):
        invoice = register(pscene, pdraft(pscene)).invoice
    client = api(admin_a)
    response = client.post(
        f"{PURCHASES}{invoice.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
    )
    assert response.status_code == 400 and "registrada" in response.data["detail"]
    deleted = client.delete(f"{PURCHASES}{invoice.pk}/", {"expected_version": 2}, format="json")
    assert deleted.status_code == 400
    for method in ("put", "patch"):
        assert getattr(client, method)(
            f"{PURCHASES}{invoice.pk}/", {"notes": "x"}, format="json"
        ).status_code in (403, 405)
    with company_context(company_a):
        assert PurchaseInvoice.objects.get(pk=invoice.pk).notes == ""


def test_purchase_entry_cannot_be_reversed_through_the_api(api, pscene, admin_a, company_a):
    with company_context(company_a):
        invoice = register(pscene, pdraft(pscene)).invoice
    response = api(admin_a).post(
        f"{ENTRIES}{invoice.journal_entry_id}/reverse/",
        {"date": DAY.isoformat(), "document_reference": "ANUL-1"},
        format="json",
    )
    assert response.status_code == 400
    assert "factura de compra" in response.data["detail"]


# ====================================================================== permisos


def test_viewer_does_not_see_internal_fields_in_drafts_or_list(api, pscene, viewer_a, company_a):
    with company_context(company_a):
        draft = pdraft(pscene, notes="nota interna")
    client = api(viewer_a)
    detail = client.get(f"{PURCHASES}{draft.pk}/").data
    for hidden in ("supplier_address", "notes", "created_by_email", "registered_by_email"):
        assert hidden not in detail
    assert "Calle Proveedor 7" not in str(detail) and "nota interna" not in str(detail)
    listing = client.get(PURCHASES).data
    assert "nota interna" not in str(listing) and "Calle Proveedor 7" not in str(listing)
    assert admin_a_email_not_in(listing, pscene)


def admin_a_email_not_in(data, scene) -> bool:
    return scene.admin.email not in str(data)


def test_viewer_book_has_no_address_or_notes(api, pscene, viewer_a, company_a):
    with company_context(company_a):
        register(pscene, pdraft(pscene, notes="nota interna"))
    data = api(viewer_a).get(BOOK, {"date_from": "2026-03-01", "date_to": "2026-03-31"}).data
    assert data["totals"]["count"] == 1
    assert "nota interna" not in str(data) and "Calle Proveedor 7" not in str(data)


def test_inactive_membership_cannot_read_or_write(api, pscene, member, company_a):
    accountant = member(Role.ACCOUNTANT)
    with company_context(company_a):
        draft = pdraft(pscene)
    Membership.objects.filter(user=accountant, company=company_a).update(is_active=False)
    client = api(accountant)
    assert client.get(PURCHASES).status_code in (401, 403)
    assert client.post(
        f"{PURCHASES}{draft.pk}/register/", {"expected_version": 1}, format="json"
    ).status_code in (
        401,
        403,
    )
    assert _count(company_a, status=PurchaseInvoiceStatus.REGISTERED) == 0


def test_viewer_promoted_mid_session_gets_the_new_permissions(api, pscene, member, company_a):
    viewer = member(Role.VIEWER)
    with company_context(company_a):
        draft = pdraft(pscene)
    client = api(viewer)
    assert (
        client.post(
            f"{PURCHASES}{draft.pk}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 403
    )
    Membership.objects.filter(user=viewer, company=company_a).update(role=Role.ACCOUNTANT)
    assert (
        client.post(
            f"{PURCHASES}{draft.pk}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 200
    )


def test_accountant_demoted_to_viewer_cannot_register_anymore(api, pscene, member, company_a):
    accountant = member(Role.ACCOUNTANT)
    with company_context(company_a):
        draft = pdraft(pscene)
    client = api(accountant)
    Membership.objects.filter(user=accountant, company=company_a).update(role=Role.VIEWER)
    assert (
        client.post(
            f"{PURCHASES}{draft.pk}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 403
    )
    assert client.post(SETTINGS, {"extra_expense_prefixes": []}, format="json").status_code == 403


# ============================================= aislamiento entre empresas (Host)


@pytest.fixture
def admin_ab(admin_a, company_b):
    """El administrador de A también es administrador de B."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    return admin_a


def test_same_user_cannot_reach_company_a_invoice_through_company_b_host(
    api, pscene, pscene_b, admin_ab, company_a, company_b
):
    with company_context(company_a):
        invoice = pdraft(pscene)
    client_b = api(admin_ab, company_b)
    assert client_b.get(f"{PURCHASES}{invoice.pk}/").status_code == 404
    assert (
        client_b.post(
            f"{PURCHASES}{invoice.pk}/register/", {"expected_version": 1}, format="json"
        ).status_code
        == 404
    )
    assert (
        client_b.post(
            f"{PURCHASES}{invoice.pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
        ).status_code
        == 404
    )
    assert client_b.delete(f"{PURCHASES}{invoice.pk}/").status_code == 404
    # Crear en B con el proveedor de A: no existe en B.
    response = client_b.post(PURCHASES, _payload(pscene), format="json")
    assert response.status_code == 400 and "supplier" in response.data
    assert client_b.get(PURCHASES, {"supplier": pscene.supplier.pk}).data["count"] == 0
    with company_context(company_a):
        assert PurchaseInvoice.objects.get(pk=invoice.pk).status == PurchaseInvoiceStatus.DRAFT


def test_token_of_company_a_is_not_valid_on_company_b_host(
    client_for, pscene, admin_ab, company_a, company_b
):
    from rest_framework.test import APIClient

    client = APIClient()
    token = access_token_for(admin_ab, company_a)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_HOST=company_host(company_b))
    assert client.get(PURCHASES).status_code in (401, 403)
    assert client.post(PURCHASES, {}, format="json").status_code in (401, 403)


def test_company_b_settings_cannot_point_to_company_a_objects(
    api, pscene, pscene_b, admin_ab, company_b
):
    client_b = api(admin_ab, company_b)
    for field, value in (
        ("purchase_journal", pscene.journal.pk),
        ("payable_account", pscene.accounts["401"].pk),
        ("default_expense_account", pscene.accounts["605"].pk),
    ):
        response = client_b.post(SETTINGS, {field: value}, format="json")
        assert response.status_code == 400, field
    data = client_b.get(SETTINGS).data
    assert data["payable_account"] == pscene_b.accounts["401"].pk


# ============================================================ Idempotency-Key


def test_same_key_and_body_by_another_user_creates_its_own_invoice(
    api, pscene, admin_a, accountant_a, company_a
):
    body = _payload(pscene)
    first = api(admin_a).post(PURCHASES, body, format="json", HTTP_IDEMPOTENCY_KEY="k-1")
    second = api(accountant_a).post(PURCHASES, body, format="json", HTTP_IDEMPOTENCY_KEY="k-1")
    assert first.status_code == second.status_code == 201
    assert second.get("Idempotent-Replayed") is None
    assert first.data["id"] != second.data["id"]
    assert _count(company_a) == 2


def test_same_key_in_another_company_is_independent(
    api, pscene, pscene_b, admin_ab, company_a, company_b
):
    a = api(admin_ab).post(PURCHASES, _payload(pscene), format="json", HTTP_IDEMPOTENCY_KEY="k")
    b = api(admin_ab, company_b).post(
        PURCHASES, _payload(pscene_b), format="json", HTTP_IDEMPOTENCY_KEY="k"
    )
    assert a.status_code == b.status_code == 201, b.data
    assert b.get("Idempotent-Replayed") is None
    assert _count(company_a) == 1 and _count(company_b) == 1
    with company_context(company_b):
        assert PurchaseInvoice.objects.get().supplier_id == pscene_b.supplier.pk


def test_same_key_with_another_body_is_422_and_creates_nothing(api, pscene, admin_a, company_a):
    client = api(admin_a)
    ok = client.post(PURCHASES, _payload(pscene), format="json", HTTP_IDEMPOTENCY_KEY="k-2")
    assert ok.status_code == 201
    for body in (
        _payload(pscene, supplier_invoice_number="F-2026/78"),
        _payload(pscene, lines=[_line(unit_price="1001")]),
        _payload(pscene, registration_date=None),
    ):
        response = client.post(PURCHASES, body, format="json", HTTP_IDEMPOTENCY_KEY="k-2")
        assert response.status_code == 422
    assert _count(company_a) == 1


def test_same_key_on_register_of_another_invoice_registers_it(api, pscene, admin_a, company_a):
    with company_context(company_a):
        a = pdraft(pscene, number="A")
        b = pdraft(pscene, number="B")
    client = api(admin_a)
    ra = client.post(
        f"{PURCHASES}{a.pk}/register/",
        {"expected_version": 1},
        format="json",
        HTTP_IDEMPOTENCY_KEY="r",
    )
    rb = client.post(
        f"{PURCHASES}{b.pk}/register/",
        {"expected_version": 1},
        format="json",
        HTTP_IDEMPOTENCY_KEY="r",
    )
    assert ra.status_code == rb.status_code == 200
    assert rb.get("Idempotent-Replayed") is None
    assert {ra.data["number"], rb.data["number"]} == {"FC-2026-000001", "FC-2026-000002"}


def test_failed_register_does_not_store_the_key(api, pscene, admin_a, company_a):
    with company_context(company_a):
        register(pscene, pdraft(pscene, number="DUP"))
        twin = pdraft(pscene, number="dup")
    client = api(admin_a)
    url = f"{PURCHASES}{twin.pk}/register/"
    first = client.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="retry-1")
    assert first.status_code == 400 and first.data["code"] == "duplicate_supplier_number"
    fixed = client.post(
        f"{PURCHASES}{twin.pk}/edit/",
        {"expected_version": 1, "supplier_invoice_number": "DUP-2"},
        format="json",
    )
    assert fixed.status_code == 200
    # Otra huella (versión 2): si la clave se hubiera guardado, daría 422.
    again = client.post(url, {"expected_version": 2}, format="json", HTTP_IDEMPOTENCY_KEY="retry-1")
    assert again.status_code == 200 and again.get("Idempotent-Replayed") is None
    assert again.data["number"] == "FC-2026-000002"


def test_register_replay_does_not_register_twice_nor_audit_twice(api, pscene, admin_a, company_a):
    from apps.core.models import AuditAction, AuditLog

    with company_context(company_a):
        invoice = pdraft(pscene)
    client = api(admin_a)
    url = f"{PURCHASES}{invoice.pk}/register/"
    for _ in range(3):
        response = client.post(
            url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="once"
        )
        assert response.status_code == 200
    with company_context(company_a):
        assert (
            AuditLog.objects.filter(action=AuditAction.REGISTER, object_id=str(invoice.pk)).count()
            == 1
        )
        assert PurchaseInvoice.objects.filter(status="registered").count() == 1


@pytest.mark.parametrize("key", ["", " ", "a b", "ñ", "x" * 256, "k\n"])
def test_invalid_idempotency_keys_are_rejected(api, pscene, admin_a, company_a, key):
    response = api(admin_a).post(
        PURCHASES, _payload(pscene), format="json", HTTP_IDEMPOTENCY_KEY=key
    )
    assert response.status_code == 400
    assert _count(company_a) == 0
