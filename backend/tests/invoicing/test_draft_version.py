"""Control de concurrencia optimista de los borradores (hallazgo menor 5 de la F6):
``version`` en facturas de venta y de compra, ``expected_version`` en la API, 409
``version_conflict``, garantías de la base y aislamiento entre empresas."""

import datetime

import pytest

from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services, services
from apps.invoicing.models import Invoice, InvoiceStatus, PurchaseInvoice
from apps.invoicing.services import VersionConflictError

from ..accounting.helpers import CHECK_VIOLATION, db_accepts, db_rejects, sql
from .helpers import DAY, draft, issue, ln
from .purchase_helpers import pdraft, register

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
PURCHASES = "/api/invoicing/purchase-invoices/"


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


@pytest.fixture
def pctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def _invoice(pk):
    return Invoice.objects.get(pk=pk)


def _updates(model, pk):
    return AuditLog.objects.filter(
        object_type=f"invoicing.{model}", object_id=str(pk), action=AuditAction.UPDATE
    ).count()


def _assert_conflict(response, current):
    assert response.status_code == 409, response.data
    assert response.data["code"] == "version_conflict"
    assert response.data["field"] == "expected_version"
    assert response.data["current_version"] == current
    assert response.data["detail"]


# ------------------------------------------------------------------------ ventas: API


def test_new_draft_has_version_1_in_detail_and_list(api, ctx):
    invoice = draft(ctx)
    assert api.get(f"{INVOICES}{invoice.pk}/").data["version"] == 1
    rows = api.get(INVOICES).data["results"]
    assert [row["version"] for row in rows if row["id"] == invoice.pk] == [1]


def test_edit_bumps_version_on_header_and_on_lines(api, ctx):
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/edit/"
    response = api.post(url, {"notes": "a", "expected_version": 1}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["version"] == 2
    lines = [{"description": "Otra", "quantity": "2", "unit_price": "10"}]
    response = api.post(url, {"lines": lines, "expected_version": 2}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["version"] == 3
    assert response.data["total"] == "20"
    assert _invoice(pk).version == 3


def test_edit_without_real_change_keeps_version(api, ctx):
    pk = draft(ctx, notes="igual").pk
    response = api.post(
        f"{INVOICES}{pk}/edit/", {"notes": "igual", "expected_version": 1}, format="json"
    )
    assert response.status_code == 200, response.data
    assert response.data["version"] == 1
    assert _updates("Invoice", pk) == 0


def test_second_edit_with_same_expected_version_gets_409_and_changes_nothing(api, ctx):
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/edit/"
    first = api.post(url, {"notes": "Ana", "expected_version": 1}, format="json")
    assert first.status_code == 200, first.data
    lines = [{"description": "Pisada", "quantity": "9", "unit_price": "9"}]
    second = api.post(url, {"notes": "Luis", "lines": lines, "expected_version": 1}, format="json")
    _assert_conflict(second, 2)
    fresh = _invoice(pk)
    assert fresh.notes == "Ana" and fresh.version == 2
    assert [line.description for line in fresh.lines.all()] == ["Servicio"]
    assert _updates("Invoice", pk) == 1


def test_expected_version_from_the_future_is_a_conflict(api, ctx):
    pk = draft(ctx).pk
    response = api.post(
        f"{INVOICES}{pk}/edit/", {"notes": "x", "expected_version": 7}, format="json"
    )
    _assert_conflict(response, 1)


def test_edit_requires_expected_version(api, ctx):
    pk = draft(ctx).pk
    response = api.post(f"{INVOICES}{pk}/edit/", {"notes": "x"}, format="json")
    assert response.status_code == 400
    assert "expected_version" in response.data
    assert _invoice(pk).notes == ""


def test_expected_version_alone_is_not_a_change(api, ctx):
    pk = draft(ctx).pk
    response = api.post(f"{INVOICES}{pk}/edit/", {"expected_version": 1}, format="json")
    assert response.status_code == 400


@pytest.mark.parametrize("value", ["1", 1.0, True, 0, -1, None, 2**31, [1], {"v": 1}])
def test_expected_version_must_be_a_positive_json_integer(api, ctx, value):
    pk = draft(ctx).pk
    response = api.post(
        f"{INVOICES}{pk}/edit/", {"notes": "x", "expected_version": value}, format="json"
    )
    assert response.status_code == 400, response.data
    assert "expected_version" in response.data
    assert _invoice(pk).notes == ""


@pytest.mark.parametrize("field", ["version", "Version"])
def test_version_cannot_be_set_from_the_api(api, ctx, scene, field):
    created = api.post(
        INVOICES,
        {
            "customer": scene.customer.pk,
            "lines": [{"description": "S", "quantity": "1", "unit_price": "1"}],
            field: 50,
        },
        format="json",
    )
    assert created.status_code == 400
    pk = draft(ctx).pk
    response = api.post(
        f"{INVOICES}{pk}/edit/", {"notes": "x", field: 50, "expected_version": 1}, format="json"
    )
    assert response.status_code == 400
    assert _invoice(pk).version == 1


def test_create_rejects_expected_version(api, scene):
    response = api.post(
        INVOICES,
        {"customer": scene.customer.pk, "expected_version": 1},
        format="json",
    )
    assert response.status_code == 400
    assert "expected_version" in response.data


def test_issue_requires_and_checks_expected_version(api, ctx):
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/issue/"
    missing = api.post(url, {}, format="json")
    assert missing.status_code == 400 and "expected_version" in missing.data
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "x", "expected_version": 1}, format="json")
    stale = api.post(url, {"expected_version": 1}, format="json")
    _assert_conflict(stale, 2)
    assert _invoice(pk).status == InvoiceStatus.DRAFT
    done = api.post(url, {"expected_version": 2}, format="json")
    assert done.status_code == 200, done.data
    assert done.data["status"] == "issued" and done.data["version"] == 3


def test_idempotent_issue_retry_is_replayed_not_409(api, ctx):
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/issue/"
    body = {"expected_version": 1}
    first = api.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="emitir-v1")
    assert first.status_code == 200, first.data
    again = api.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="emitir-v1")
    assert again.status_code == 200, again.data
    assert again["Idempotent-Replayed"] == "true"
    assert again.json()["number"] == first.data["number"]
    assert again.json()["version"] == first.data["version"] == 2


def test_failed_conflict_does_not_consume_the_idempotency_key(api, ctx):
    """Un 409 no se guarda: con la misma clave y la versión corregida (otro cuerpo, otra
    huella) la clave aún está libre... salvo que el cuerpo cambie, que es 422. Con el
    MISMO cuerpo desfasado se vuelve a evaluar y sigue dando 409."""
    pk = draft(ctx).pk
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "x", "expected_version": 1}, format="json")
    url = f"{INVOICES}{pk}/issue/"
    stale = {"expected_version": 1}
    _assert_conflict(api.post(url, stale, format="json", HTTP_IDEMPOTENCY_KEY="k-409"), 2)
    _assert_conflict(api.post(url, stale, format="json", HTTP_IDEMPOTENCY_KEY="k-409"), 2)
    ok = api.post(url, {"expected_version": 2}, format="json", HTTP_IDEMPOTENCY_KEY="k-ok")
    assert ok.status_code == 200, ok.data


def test_issued_invoice_stays_immutable_and_edit_says_already_issued(api, ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    assert invoice.version == 2
    response = api.post(
        f"{INVOICES}{invoice.pk}/edit/", {"notes": "x", "expected_version": 2}, format="json"
    )
    assert response.status_code == 400 and response.data["code"] == "already_issued"
    again = api.post(f"{INVOICES}{invoice.pk}/issue/", {"expected_version": 2}, format="json")
    assert again.status_code == 400 and again.data["code"] == "already_issued"
    assert _invoice(invoice.pk).version == 2


def test_delete_requires_and_checks_expected_version(api, ctx):
    stale = draft(ctx)
    api.post(f"{INVOICES}{stale.pk}/edit/", {"notes": "x", "expected_version": 1}, format="json")
    response = api.delete(f"{INVOICES}{stale.pk}/", {"expected_version": 1}, format="json")
    _assert_conflict(response, 2)
    assert Invoice.objects.filter(pk=stale.pk).exists()
    ok = api.delete(f"{INVOICES}{stale.pk}/", {"expected_version": 2}, format="json")
    assert ok.status_code == 204
    # Hallazgo bajo 1 de la revisión de seguridad: sin versión, 400 y no se borra.
    without = draft(ctx)
    response = api.delete(f"{INVOICES}{without.pk}/")
    assert response.status_code == 400
    assert response.data["error_codes"]["expected_version"] == ["required"]
    assert Invoice.objects.filter(pk=without.pk).exists()
    bad = draft(ctx)
    response = api.delete(f"{INVOICES}{bad.pk}/", {"expected_version": "1"}, format="json")
    assert response.status_code == 400


def test_audit_keeps_recording_versioned_edits(api, ctx):
    pk = draft(ctx).pk
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "a", "expected_version": 1}, format="json")
    log = AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(pk), action=AuditAction.UPDATE
    )
    assert log.changes == {"notes": ["", "a"]}


# ------------------------------------------------------------------ ventas: servicio


def test_service_conflict_is_an_invoicing_error_with_current_version(ctx):
    invoice = draft(ctx)
    services.edit_draft(invoice, user=ctx.admin, notes="a", expected_version=1)
    with pytest.raises(VersionConflictError) as excinfo:
        services.edit_draft(invoice, user=ctx.admin, notes="b", expected_version=1)
    error = excinfo.value
    assert isinstance(error, services.InvoicingError)
    assert error.code == "version_conflict" and error.extra == {"current_version": 2}
    assert _invoice(invoice.pk).notes == "a"


def test_service_rejects_non_integer_expected_version(ctx):
    invoice = draft(ctx)
    for value in ("1", True, 1.0):
        with pytest.raises(TypeError):
            services.edit_draft(invoice, user=ctx.admin, notes="b", expected_version=value)


def test_service_without_expected_version_still_bumps(ctx):
    invoice = draft(ctx)
    services.edit_draft(invoice, user=ctx.admin, lines=[ln(price="5")])
    services.edit_draft(invoice, user=ctx.admin, issue_date=DAY - datetime.timedelta(days=1))
    assert _invoice(invoice.pk).version == 3


# ----------------------------------------------------------------------- ventas: base


def test_database_creates_with_version_1_only(ctx):
    invoice = draft(ctx)
    assert db_rejects(
        lambda: sql(
            "INSERT INTO invoicing_invoice (company_id, status, customer_id, currency, "
            "total, notes, created_at, updated_at, created_by_id, version) "
            "SELECT company_id, 'draft', customer_id, currency, 0, '', now(), now(), "
            "created_by_id, 5 FROM invoicing_invoice WHERE id = %s",
            [invoice.pk],
        )
    ) in (CHECK_VIOLATION, "23502")


@pytest.mark.parametrize("value", ["version + 2", "version - 1", "1", "100"])
def test_database_rejects_version_jumps_and_rollbacks(ctx, value):
    invoice = draft(ctx)
    services.edit_draft(invoice, user=ctx.admin, notes="a")  # versión 2
    statement = f"UPDATE invoicing_invoice SET version = {value} WHERE id = %s"  # noqa: S608
    assert db_rejects(lambda: sql(statement, [invoice.pk])) == CHECK_VIOLATION
    assert _invoice(invoice.pk).version == 2


def test_database_lets_the_app_role_bump_version_by_one_on_a_draft(ctx):
    """Control positivo: el rol de la aplicación tiene UPDATE de la columna (0011)."""
    invoice = draft(ctx)
    db_accepts(
        lambda: sql(
            "UPDATE invoicing_invoice SET version = version + 1 WHERE id = %s", [invoice.pk]
        )
    )


def test_database_rejects_version_change_on_issued_invoice(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_invoice SET version = version + 1 WHERE id = %s", [invoice.pk]
            )
        )
        == CHECK_VIOLATION
    )


# ----------------------------------------------------------------------- aislamiento


def _probe(other, urls):
    """Ni la versión correcta ni una incorrecta revelan nada: siempre 404, sin
    ``current_version`` (el 409 solo llega tras resolver la factura en la empresa)."""
    for url, body in urls:
        response = other.post(url, body, format="json")
        assert response.status_code == 404, (url, response.data)
        assert "current_version" not in response.data


def test_other_company_cannot_probe_or_use_the_version(client_for, admin_b, company_b, ctx):
    invoice = draft(ctx)
    other = client_for(admin_b, company_b)
    _probe(
        other,
        [
            (f"{INVOICES}{invoice.pk}/edit/", {"notes": "x", "expected_version": 1}),
            (f"{INVOICES}{invoice.pk}/edit/", {"notes": "x", "expected_version": 99}),
            (f"{INVOICES}{invoice.pk}/issue/", {"expected_version": 1}),
            (f"{INVOICES}{invoice.pk}/issue/", {"expected_version": 99}),
        ],
    )
    response = other.delete(f"{INVOICES}{invoice.pk}/", {"expected_version": 99}, format="json")
    assert response.status_code == 404 and "current_version" not in response.data
    assert other.get(f"{INVOICES}{invoice.pk}/").status_code == 404
    assert invoice.pk not in [row["id"] for row in other.get(INVOICES).data["results"]]
    with company_context(company_b):
        assert not Invoice.objects.filter(pk=invoice.pk).exists()
    fresh = _invoice(invoice.pk)
    assert fresh.version == 1 and fresh.notes == "" and fresh.status == InvoiceStatus.DRAFT


def test_other_company_cannot_probe_purchase_version(client_for, admin_b, company_b, pctx):
    purchase = pdraft(pctx)
    other = client_for(admin_b, company_b)
    _probe(
        other,
        [
            (f"{PURCHASES}{purchase.pk}/edit/", {"notes": "x", "expected_version": 1}),
            (f"{PURCHASES}{purchase.pk}/edit/", {"notes": "x", "expected_version": 99}),
            (f"{PURCHASES}{purchase.pk}/register/", {"expected_version": 1}),
            (f"{PURCHASES}{purchase.pk}/register/", {"expected_version": 99}),
        ],
    )
    response = other.delete(f"{PURCHASES}{purchase.pk}/", {"expected_version": 99}, format="json")
    assert response.status_code == 404 and "current_version" not in response.data
    fresh = PurchaseInvoice.objects.get(pk=purchase.pk)
    assert fresh.version == 1 and fresh.notes == ""


def test_viewer_cannot_edit_even_with_the_right_version(client_for, viewer_a, company_a, ctx):
    invoice = draft(ctx)
    viewer = client_for(viewer_a, company_a)
    assert viewer.get(f"{INVOICES}{invoice.pk}/").data["version"] == 1
    response = viewer.post(
        f"{INVOICES}{invoice.pk}/edit/", {"notes": "x", "expected_version": 1}, format="json"
    )
    assert response.status_code == 403
    assert _invoice(invoice.pk).version == 1


# ---------------------------------------------------------------------------- compras


def test_purchase_version_flow(api, pctx):
    pk = pdraft(pctx).pk
    assert api.get(f"{PURCHASES}{pk}/").data["version"] == 1
    rows = api.get(PURCHASES).data["results"]
    assert [row["version"] for row in rows if row["id"] == pk] == [1]
    url = f"{PURCHASES}{pk}/edit/"
    assert api.post(url, {"notes": "x"}, format="json").status_code == 400
    first = api.post(url, {"notes": "Ana", "expected_version": 1}, format="json")
    assert first.status_code == 200 and first.data["version"] == 2
    lines = [{"description": "Otra", "quantity": "1", "unit_price": "1000"}]
    second = api.post(url, {"lines": lines, "expected_version": 1}, format="json")
    _assert_conflict(second, 2)
    third = api.post(url, {"lines": lines, "expected_version": 2}, format="json")
    assert third.status_code == 200 and third.data["version"] == 3
    fresh = PurchaseInvoice.objects.get(pk=pk)
    assert fresh.notes == "Ana" and [li.description for li in fresh.lines.all()] == ["Otra"]
    assert _updates("PurchaseInvoice", pk) == 2


def test_purchase_register_requires_and_checks_expected_version(api, pctx):
    pk = pdraft(pctx).pk
    url = f"{PURCHASES}{pk}/register/"
    missing = api.post(url, {}, format="json")
    assert missing.status_code == 400 and "expected_version" in missing.data
    api.post(f"{PURCHASES}{pk}/edit/", {"notes": "x", "expected_version": 1}, format="json")
    _assert_conflict(api.post(url, {"expected_version": 1}, format="json"), 2)
    body = {"expected_version": 2, "expected_total": "1000"}
    first = api.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="registrar-1")
    assert first.status_code == 200, first.data
    assert first.data["status"] == "registered" and first.data["version"] == 3
    again = api.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="registrar-1")
    assert again.status_code == 200 and again["Idempotent-Replayed"] == "true"


def test_purchase_delete_requires_and_checks_expected_version(api, pctx):
    invoice = pdraft(pctx)
    response = api.delete(f"{PURCHASES}{invoice.pk}/", {"expected_version": 3}, format="json")
    _assert_conflict(response, 1)
    ok = api.delete(f"{PURCHASES}{invoice.pk}/", {"expected_version": 1}, format="json")
    assert ok.status_code == 204
    other = pdraft(pctx, number="F-002")
    response = api.delete(f"{PURCHASES}{other.pk}/")
    assert response.status_code == 400
    assert response.data["error_codes"]["expected_version"] == ["required"]
    assert PurchaseInvoice.objects.filter(pk=other.pk).exists()


def test_purchase_database_guard_and_immutability(pctx):
    invoice = pdraft(pctx)
    purchase_services.edit_purchase_draft(invoice, user=pctx.admin, notes="a")
    for value in ("version + 2", "1"):
        statement = f"UPDATE invoicing_purchaseinvoice SET version = {value} WHERE id = %s"  # noqa: S608
        assert db_rejects(lambda s=statement: sql(s, [invoice.pk])) == CHECK_VIOLATION
    db_accepts(
        lambda: sql(
            "UPDATE invoicing_purchaseinvoice SET version = version + 1 WHERE id = %s",
            [invoice.pk],
        )
    )
    registered = register(pctx, pdraft(pctx, number="F-009")).invoice
    assert registered.version == 2
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_purchaseinvoice SET version = version + 1 WHERE id = %s",
                [registered.pk],
            )
        )
        == CHECK_VIOLATION
    )
