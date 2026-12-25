"""Pruebas de ataque del control de concurrencia optimista de los borradores (venta y
compra). Completan ``test_draft_version.py`` sin repetirlo:

- ``expected_version`` con tipos y valores raros en TODAS las acciones (editar, emitir,
  registrar y borrar), también en JSON crudo (``1e0``, ``NaN``, ``-0``...): 400 y nada
  cambia; el máximo 2^31-1 es válido (409, no 400 ni 500).
- Cuerpos con claves repetidas: manda el último valor, igual para la comprobación de la
  versión que para la huella de ``Idempotency-Key``.
- ``Idempotency-Key`` reutilizada con otra versión: 422 sin aplicar nada (ni asiento, ni
  número, ni auditoría); tras un 409 la clave sigue libre.
- Orden rol -> empresa -> estado -> versión: un lector, otra empresa o una factura ya
  emitida/registrada nunca reciben ``current_version``.
- SQL directo con el rol de la aplicación contra el trigger de versión (NULL, 0, saltos,
  desactivar o sustituir el trigger, ``session_replication_role``) y contra otra empresa.
- Auditoría: registra el cambio que se aplica y nada de la petición rechazada.
"""

import json

import pytest
from django.db import connection

from apps.accounting.models import JournalEntry
from apps.core.models import AuditAction, AuditLog, IdempotencyKey
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services, services
from apps.invoicing.models import Invoice, InvoiceStatus, PurchaseInvoice
from apps.invoicing.purchase_models import PurchaseInvoiceStatus

from ..accounting.helpers import (
    CHECK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    sql,
)
from .helpers import draft, issue
from .purchase_helpers import pdraft, register

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
PURCHASES = "/api/invoicing/purchase-invoices/"
MAX_VERSION = 2**31 - 1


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


def _audit(model, pk, action):
    return AuditLog.objects.filter(
        object_type=f"invoicing.{model}", object_id=str(pk), action=action
    ).count()


def _entries():
    return JournalEntry.objects.count()


def _snapshot_sale(pk):
    invoice = Invoice.objects.filter(pk=pk).first()
    if invoice is None:
        return None
    lines = [(li.description, li.quantity, li.unit_price) for li in invoice.lines.all()]
    return (invoice.status, invoice.version, invoice.notes, invoice.number, lines)


def _snapshot_purchase(pk):
    invoice = PurchaseInvoice.objects.filter(pk=pk).first()
    if invoice is None:
        return None
    lines = [(li.description, li.quantity, li.unit_price) for li in invoice.lines.all()]
    return (invoice.status, invoice.version, invoice.notes, invoice.number, lines)


def _make(request, kind):
    """Borrador de venta ("sale") o de compra ("purchase") en la empresa A. Los dos
    escenarios crean las mismas cuentas, así que cada prueba usa solo uno."""
    if kind == "sale":
        return draft(request.getfixturevalue("ctx")).pk
    return pdraft(request.getfixturevalue("pctx")).pk


KIND_URL = {"sale": INVOICES, "purchase": PURCHASES}
KIND_MODEL = {"sale": Invoice, "purchase": PurchaseInvoice}
KIND_TABLE = {"sale": "invoicing_invoice", "purchase": "invoicing_purchaseinvoice"}


def _send(client, method, url, body):
    if method == "delete":
        return client.delete(url, body, format="json")
    return client.post(url, body, format="json")


def _raw(client, method, url, raw, **extra):
    return getattr(client, method)(url, raw, content_type="application/json", **extra)


# Acciones con ``expected_version`` (todas obligatorias). ``body`` añade lo demás.
SALE_ACTIONS = [
    ("post", "edit/", {"notes": "x"}),
    ("post", "issue/", {}),
    ("delete", "", {}),
]
PURCHASE_ACTIONS = [
    ("post", "edit/", {"notes": "x"}),
    ("post", "register/", {}),
    ("delete", "", {}),
]

WEIRD_VALUES = [
    pytest.param("1", id="texto-numerico"),
    pytest.param(" 1", id="texto-con-espacio"),
    pytest.param("", id="texto-vacio"),
    pytest.param(1.0, id="float-1.0"),
    pytest.param(2.0, id="float-2.0"),
    pytest.param(1.5, id="float-1.5"),
    pytest.param(None, id="null"),
    pytest.param(0, id="cero"),
    pytest.param(-1, id="negativo"),
    pytest.param(-(2**31), id="minimo-int32"),
    pytest.param(2**31, id="2^31"),
    pytest.param(2**63, id="2^63"),
    pytest.param(10**40, id="10^40"),
    pytest.param([1], id="lista"),
    pytest.param([], id="lista-vacia"),
    pytest.param({"v": 1}, id="objeto"),
    pytest.param({}, id="objeto-vacio"),
    pytest.param(True, id="true"),
    pytest.param(False, id="false"),
]


# ------------------------------------------------------- tipos raros en cada acción


@pytest.mark.parametrize("value", WEIRD_VALUES)
@pytest.mark.parametrize(("method", "suffix", "extra"), SALE_ACTIONS)
def test_sale_actions_reject_weird_expected_version_without_changes(
    api, ctx, method, suffix, extra, value
):
    pk = draft(ctx).pk
    before, entries = _snapshot_sale(pk), _entries()
    response = _send(api, method, f"{INVOICES}{pk}/{suffix}", {**extra, "expected_version": value})
    assert response.status_code == 400, response.data
    assert "expected_version" in response.data
    assert "current_version" not in response.data
    assert _snapshot_sale(pk) == before
    assert _entries() == entries


@pytest.mark.parametrize("value", WEIRD_VALUES)
@pytest.mark.parametrize(("method", "suffix", "extra"), PURCHASE_ACTIONS)
def test_purchase_actions_reject_weird_expected_version_without_changes(
    api, pctx, method, suffix, extra, value
):
    pk = pdraft(pctx).pk
    before, entries = _snapshot_purchase(pk), _entries()
    response = _send(api, method, f"{PURCHASES}{pk}/{suffix}", {**extra, "expected_version": value})
    assert response.status_code == 400, response.data
    assert "expected_version" in response.data
    assert "current_version" not in response.data
    assert _snapshot_purchase(pk) == before
    assert _entries() == entries


@pytest.mark.parametrize(
    "literal", ["1e0", "1.0", "1E+0", "-0", "NaN", "Infinity", "-Infinity", "0.99999999999999999"]
)
@pytest.mark.parametrize(("method", "suffix", "extra"), SALE_ACTIONS)
def test_raw_json_number_forms_are_not_integers(api, ctx, method, suffix, extra, literal):
    """JSON crudo: ``1e0`` o ``1.0`` son decimales para Python (no se aceptan como 1);
    ``NaN``/``Infinity`` no son JSON estricto; ``-0`` es 0. Siempre 400, nunca 500."""
    pk = draft(ctx).pk
    before = _snapshot_sale(pk)
    body = json.dumps(extra)[:-1] + (", " if extra else "") + f'"expected_version": {literal}}}'
    response = _raw(api, method, f"{INVOICES}{pk}/{suffix}", body)
    assert response.status_code == 400, response.content
    assert _snapshot_sale(pk) == before


@pytest.mark.parametrize("literal", ["01", "0x1", "+1", "1_0", "'1'"])
def test_malformed_json_version_is_a_parse_error(api, ctx, literal):
    pk = draft(ctx).pk
    response = _raw(api, "post", f"{INVOICES}{pk}/issue/", f'{{"expected_version": {literal}}}')
    assert response.status_code == 400
    assert _invoice_status(pk) == InvoiceStatus.DRAFT


def _invoice_status(pk):
    return Invoice.objects.get(pk=pk).status


@pytest.mark.parametrize(("method", "suffix", "extra"), SALE_ACTIONS)
def test_max_int32_version_is_valid_but_stale_conflict_not_error(api, ctx, method, suffix, extra):
    pk = draft(ctx).pk
    response = _send(
        api, method, f"{INVOICES}{pk}/{suffix}", {**extra, "expected_version": MAX_VERSION}
    )
    assert response.status_code == 409, response.data
    assert response.data["current_version"] == 1
    assert _snapshot_sale(pk)[1] == 1


@pytest.mark.parametrize(("method", "suffix", "extra"), PURCHASE_ACTIONS)
def test_purchase_max_int32_version_is_a_conflict(api, pctx, method, suffix, extra):
    pk = pdraft(pctx).pk
    response = _send(
        api, method, f"{PURCHASES}{pk}/{suffix}", {**extra, "expected_version": MAX_VERSION}
    )
    assert response.status_code == 409, response.data
    assert response.data["current_version"] == 1


def test_string_version_equal_to_current_is_still_rejected(api, ctx):
    """ "2" cuando la versión guardada es 2: no se convierte en silencio."""
    pk = draft(ctx).pk
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "a", "expected_version": 1}, format="json")
    for value in ("2", 2.0):
        response = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": value}, format="json")
        assert response.status_code == 400, response.data
    assert _invoice_status(pk) == InvoiceStatus.DRAFT


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_delete_with_explicit_null_is_not_treated_as_missing(api, request, kind):
    pk = _make(request, kind)
    url = f"{KIND_URL[kind]}{pk}/"
    response = api.delete(url, {"expected_version": None}, format="json")
    assert response.status_code == 400 and "expected_version" in response.data
    assert KIND_MODEL[kind].objects.filter(pk=pk).exists()


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_delete_without_version_is_rejected_as_required(api, request, kind):
    """Hallazgo bajo 1 de la revisión de seguridad: DELETE sin versión -> 400
    ``required`` y no se borra (sin cuerpo, con cuerpo vacío o con otro campo)."""
    pk = _make(request, kind)
    url = f"{KIND_URL[kind]}{pk}/"
    for response in (api.delete(url), api.delete(url, {}, format="json")):
        assert response.status_code == 400, response.data
        assert response.data["error_codes"]["expected_version"] == ["required"]
    assert api.delete(url, {"version": 1}, format="json").status_code == 400
    assert KIND_MODEL[kind].objects.filter(pk=pk).exists()
    model = "Invoice" if kind == "sale" else "PurchaseInvoice"
    assert _audit(model, pk, AuditAction.DELETE) == 0


# ---------------------------------------------------------------- claves repetidas


def test_duplicate_expected_version_keys_last_value_wins(api, ctx):
    pk = draft(ctx).pk
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "a", "expected_version": 1}, format="json")
    url = f"{INVOICES}{pk}/issue/"
    stale_last = _raw(api, "post", url, '{"expected_version": 2, "expected_version": 1}')
    assert stale_last.status_code == 409 and stale_last.data["current_version"] == 2
    assert _invoice_status(pk) == InvoiceStatus.DRAFT
    bad_last = _raw(api, "post", url, '{"expected_version": 2, "expected_version": "2"}')
    assert bad_last.status_code == 400
    assert _invoice_status(pk) == InvoiceStatus.DRAFT
    ok = _raw(api, "post", url, '{"expected_version": 1, "expected_version": 2}')
    assert ok.status_code == 200, ok.data
    assert ok.data["status"] == "issued" and ok.data["version"] == 3


def test_duplicate_keys_fingerprint_uses_the_same_value_the_check_uses(api, ctx):
    """La huella de ``Idempotency-Key`` se calcula sobre el JSON ya interpretado: un
    cuerpo con la clave repetida equivale al cuerpo con su último valor, y otro último
    valor es otra petición (422), aunque el primer valor coincida."""
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/issue/"
    key = {"HTTP_IDEMPOTENCY_KEY": "dup-1"}
    first = _raw(api, "post", url, '{"expected_version": 7, "expected_version": 1}', **key)
    assert first.status_code == 200, first.data
    same = _raw(api, "post", url, '{"expected_version": 1}', **key)
    assert same.status_code == 200 and same["Idempotent-Replayed"] == "true"
    other = _raw(api, "post", url, '{"expected_version": 1, "expected_version": 2}', **key)
    assert other.status_code == 422
    assert _entries() == 1


def test_duplicate_field_in_edit_applies_once_with_last_value(api, ctx):
    pk = draft(ctx).pk
    response = _raw(
        api,
        "post",
        f"{INVOICES}{pk}/edit/",
        '{"notes": "primero", "notes": "último", "expected_version": 1}',
    )
    assert response.status_code == 200, response.data
    fresh = Invoice.objects.get(pk=pk)
    assert fresh.notes == "último" and fresh.version == 2
    assert _audit("Invoice", pk, AuditAction.UPDATE) == 1


# ------------------------------------------------------- Idempotency-Key reutilizada


def test_issue_key_reused_with_other_version_is_422_and_applies_nothing(api, ctx):
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/issue/"
    first = api.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="k1")
    assert first.status_code == 200, first.data
    before = _snapshot_sale(pk)
    entries = _entries()
    issues = _audit("Invoice", pk, AuditAction.ISSUE)
    for version in (2, 3, MAX_VERSION):
        reused = api.post(
            url, {"expected_version": version}, format="json", HTTP_IDEMPOTENCY_KEY="k1"
        )
        assert reused.status_code == 422, reused.data
        assert "current_version" not in reused.data
    assert _snapshot_sale(pk) == before
    assert _entries() == entries
    assert _audit("Invoice", pk, AuditAction.ISSUE) == issues == 1
    assert IdempotencyKey.objects.filter(key="k1").count() == 1


def test_issue_key_reused_with_invalid_version_type_is_422_not_400(api, ctx):
    """La huella se comprueba antes de validar el cuerpo: un cuerpo distinto con la misma
    clave ya usada es 422 aunque además sea inválido; y no se aplica nada."""
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/issue/"
    assert (
        api.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="k2").status_code
        == 200
    )
    reused = api.post(url, {"expected_version": "1"}, format="json", HTTP_IDEMPOTENCY_KEY="k2")
    assert reused.status_code == 422
    assert _entries() == 1


def test_key_after_conflict_is_still_free_for_the_corrected_version(api, ctx):
    """Un 409 no consume la clave: la misma clave con la versión corregida emite (una sola
    vez) y después repite esa respuesta."""
    pk = draft(ctx).pk
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "a", "expected_version": 1}, format="json")
    url = f"{INVOICES}{pk}/issue/"
    stale = api.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="k3")
    assert stale.status_code == 409
    assert not IdempotencyKey.objects.filter(key="k3").exists()
    ok = api.post(url, {"expected_version": 2}, format="json", HTTP_IDEMPOTENCY_KEY="k3")
    assert ok.status_code == 200, ok.data
    again = api.post(url, {"expected_version": 2}, format="json", HTTP_IDEMPOTENCY_KEY="k3")
    assert again.status_code == 200 and again["Idempotent-Replayed"] == "true"
    back = api.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="k3")
    assert back.status_code == 422
    assert _entries() == 1


def test_register_key_reused_with_other_version_is_422_and_applies_nothing(api, pctx):
    pk = pdraft(pctx).pk
    url = f"{PURCHASES}{pk}/register/"
    first = api.post(url, {"expected_version": 1}, format="json", HTTP_IDEMPOTENCY_KEY="r1")
    assert first.status_code == 200, first.data
    before, entries = _snapshot_purchase(pk), _entries()
    reused = api.post(url, {"expected_version": 2}, format="json", HTTP_IDEMPOTENCY_KEY="r1")
    assert reused.status_code == 422, reused.data
    assert _snapshot_purchase(pk) == before
    assert _entries() == entries == 1
    assert _audit("PurchaseInvoice", pk, AuditAction.REGISTER) == 1


def test_edit_ignores_idempotency_key_so_a_resend_gets_409_not_a_replay(api, ctx):
    """Editar no es idempotente por clave: reenviar la misma edición (misma versión) tras
    aplicarse da 409, no repite la respuesta ni vuelve a aplicar nada."""
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/edit/"
    body = {"notes": "a", "expected_version": 1}
    first = api.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="e1")
    assert first.status_code == 200
    again = api.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="e1")
    assert again.status_code == 409 and again.data["current_version"] == 2
    assert not again.has_header("Idempotent-Replayed")
    assert _audit("Invoice", pk, AuditAction.UPDATE) == 1


# ------------------------------------------------ rol, empresa y estado antes que versión


@pytest.mark.parametrize("version", [1, 99, "x", None])
@pytest.mark.parametrize(("method", "suffix", "extra"), SALE_ACTIONS)
def test_viewer_gets_403_without_current_version_on_sales(
    client_for, viewer_a, company_a, ctx, method, suffix, extra, version
):
    pk = draft(ctx).pk
    viewer = client_for(viewer_a, company_a)
    before = _snapshot_sale(pk)
    response = _send(
        viewer, method, f"{INVOICES}{pk}/{suffix}", {**extra, "expected_version": version}
    )
    assert response.status_code == 403, response.data
    assert "current_version" not in response.data
    assert "expected_version" not in response.data
    assert _snapshot_sale(pk) == before


@pytest.mark.parametrize("version", [1, 99, "x", None])
@pytest.mark.parametrize(("method", "suffix", "extra"), PURCHASE_ACTIONS)
def test_viewer_gets_403_without_current_version_on_purchases(
    client_for, viewer_a, company_a, pctx, method, suffix, extra, version
):
    pk = pdraft(pctx).pk
    viewer = client_for(viewer_a, company_a)
    before = _snapshot_purchase(pk)
    response = _send(
        viewer, method, f"{PURCHASES}{pk}/{suffix}", {**extra, "expected_version": version}
    )
    assert response.status_code == 403, response.data
    assert "current_version" not in response.data
    assert "expected_version" not in response.data
    assert _snapshot_purchase(pk) == before


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_viewer_without_body_on_delete_gets_403_not_400(
    client_for, viewer_a, company_a, request, kind
):
    """El rol va antes que la validación: el lector no aprende qué campos se exigen."""
    viewer = client_for(viewer_a, company_a)
    pk = _make(request, kind)
    response = viewer.delete(f"{KIND_URL[kind]}{pk}/")
    assert response.status_code == 403, response.data
    assert KIND_MODEL[kind].objects.filter(pk=pk).exists()


@pytest.mark.parametrize("version", [1, 99, "x", None, [1]])
@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_other_company_gets_the_same_404_as_a_missing_invoice(
    client_for, admin_b, company_b, request, kind, version
):
    """Desde otra empresa, la respuesta es idéntica a la de un id que no existe, con
    cualquier versión (también inválida) o sin ella: ni 400, ni 409, ni
    ``current_version``."""
    other = client_for(admin_b, company_b)
    pk = _make(request, kind)
    base = KIND_URL[kind]
    missing = 10**9
    for method, suffix, extra in SALE_ACTIONS if kind == "sale" else PURCHASE_ACTIONS:
        for body in ({**extra, "expected_version": version}, extra):
            real = _send(other, method, f"{base}{pk}/{suffix}", body)
            ghost = _send(other, method, f"{base}{missing}/{suffix}", body)
            assert real.status_code == ghost.status_code == 404, (suffix, real.data)
            assert real.data == ghost.data
            assert "current_version" not in real.data
    assert KIND_MODEL[kind].objects.get(pk=pk).version == 1


@pytest.mark.parametrize("version", [1, 2, 99])
def test_issued_invoice_answers_already_issued_never_version_conflict(api, ctx, version):
    invoice = issue(ctx, draft(ctx)).invoice
    for method, suffix, extra in SALE_ACTIONS:
        response = _send(
            api, method, f"{INVOICES}{invoice.pk}/{suffix}", {**extra, "expected_version": version}
        )
        assert response.status_code == 400, (suffix, response.data)
        assert response.data["code"] == "already_issued"
        assert "current_version" not in response.data
    assert Invoice.objects.get(pk=invoice.pk).version == 2


@pytest.mark.parametrize("version", [1, 2, 99])
def test_registered_purchase_answers_already_registered_never_version_conflict(api, pctx, version):
    invoice = register(pctx, pdraft(pctx)).invoice
    for method, suffix, extra in PURCHASE_ACTIONS:
        response = _send(
            api, method, f"{PURCHASES}{invoice.pk}/{suffix}", {**extra, "expected_version": version}
        )
        assert response.status_code == 400, (suffix, response.data)
        assert response.data["code"] != "version_conflict"
        assert "current_version" not in response.data
    fresh = PurchaseInvoice.objects.get(pk=invoice.pk)
    assert fresh.version == 2 and fresh.status == PurchaseInvoiceStatus.REGISTERED


def test_deleted_draft_answers_404_without_version(api, ctx):
    pk = draft(ctx).pk
    assert api.delete(f"{INVOICES}{pk}/", {"expected_version": 1}, format="json").status_code == 204
    for method, suffix, extra in SALE_ACTIONS:
        response = _send(api, method, f"{INVOICES}{pk}/{suffix}", {**extra, "expected_version": 1})
        assert response.status_code == 404
        assert "current_version" not in response.data


def test_conflict_body_only_carries_the_documented_keys(api, ctx):
    pk = draft(ctx).pk
    response = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 5}, format="json")
    assert response.status_code == 409
    assert set(response.data) == {"detail", "code", "field", "current_version"}


# ----------------------------------------------- auditoría: cambio sí, rechazo no


def test_rejected_issue_leaves_no_audit_no_entry_and_no_number(api, ctx):
    pk = draft(ctx).pk
    api.post(f"{INVOICES}{pk}/edit/", {"notes": "a", "expected_version": 1}, format="json")
    logs = AuditLog.objects.count()
    response = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 409
    assert AuditLog.objects.count() == logs
    assert _entries() == 0
    ok = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 2}, format="json")
    assert ok.status_code == 200
    # El rechazo no consumió número: la serie sigue sin huecos.
    assert ok.data["number"] == "FV-2026-000001"
    assert _audit("Invoice", pk, AuditAction.ISSUE) == 1


def test_rejected_edit_delete_leave_no_audit_successful_ones_do(api, ctx):
    pk = draft(ctx).pk
    url = f"{INVOICES}{pk}/"
    logs = AuditLog.objects.count()
    lines = [{"description": "Nueva", "quantity": "3", "unit_price": "5"}]
    assert (
        api.post(f"{url}edit/", {"lines": lines, "expected_version": 9}, format="json").status_code
        == 409
    )
    assert api.delete(url, {"expected_version": 9}, format="json").status_code == 409
    assert (
        api.post(
            f"{url}edit/", {"lines": lines, "expected_version": "1"}, format="json"
        ).status_code
        == 400
    )
    assert AuditLog.objects.count() == logs
    done = api.post(f"{url}edit/", {"lines": lines, "expected_version": 1}, format="json")
    assert done.status_code == 200 and done.data["version"] == 2
    log = AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(pk), action=AuditAction.UPDATE
    )
    assert "version" not in log.changes and "lines" in log.changes
    assert log.user_id is not None
    assert api.delete(url, {"expected_version": 2}, format="json").status_code == 204
    deleted = AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(pk), action=AuditAction.DELETE
    )
    assert [line["description"] for line in deleted.changes["lines"]] == ["Nueva"]


def test_rejected_register_leaves_no_audit_no_entry_and_no_number(api, pctx):
    pk = pdraft(pctx).pk
    api.post(f"{PURCHASES}{pk}/edit/", {"notes": "a", "expected_version": 1}, format="json")
    logs = AuditLog.objects.count()
    for body in ({"expected_version": 1}, {"expected_version": 3}):
        assert api.post(f"{PURCHASES}{pk}/register/", body, format="json").status_code == 409
    assert (
        api.delete(f"{PURCHASES}{pk}/", {"expected_version": 1}, format="json").status_code == 409
    )
    assert AuditLog.objects.count() == logs
    assert _entries() == 0
    ok = api.post(f"{PURCHASES}{pk}/register/", {"expected_version": 2}, format="json")
    assert ok.status_code == 200, ok.data
    assert ok.data["number"] == "FC-2026-000001"
    assert _audit("PurchaseInvoice", pk, AuditAction.REGISTER) == 1


# --------------------------------------------- SQL directo con el rol de la aplicación


def _bump_sql(table, value):
    return f"UPDATE {table} SET version = {value} WHERE id = %s"  # noqa: S608


@pytest.mark.parametrize("kind", ["sale", "purchase"])
@pytest.mark.parametrize("value", ["0", "-1", "version - 2", "2147483647", "version * 2 + 1"])
def test_sql_cannot_lower_zero_or_jump_the_version(request, kind, value):
    pk, table = _make(request, kind), KIND_TABLE[kind]
    sql(f"UPDATE {table} SET version = version + 1 WHERE id = %s", [pk])  # noqa: S608
    sql(f"UPDATE {table} SET version = version + 1 WHERE id = %s", [pk])  # noqa: S608
    assert db_rejects(lambda: sql(_bump_sql(table, value), [pk])) == CHECK_VIOLATION
    assert sql(f"SELECT version FROM {table} WHERE id = %s", [pk]) == [(3,)]  # noqa: S608


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_sql_cannot_null_the_version(request, kind):
    pk, table = _make(request, kind), KIND_TABLE[kind]
    assert db_rejects(lambda: sql(_bump_sql(table, "NULL"), [pk])) in (CHECK_VIOLATION, "23502")


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_sql_same_version_update_is_allowed_control(request, kind):
    """Control: un UPDATE que deja la versión igual sigue permitido."""
    pk, table = _make(request, kind), KIND_TABLE[kind]
    db_accepts(lambda: sql(_bump_sql(table, "version"), [pk]))


def test_sql_two_bumps_in_one_statement_are_rejected(ctx):
    """Un salto de 2 calculado en una CTE se rechaza igual que uno literal."""
    pk = draft(ctx).pk
    statement = (
        "WITH v AS (SELECT version + 1 AS next FROM invoicing_invoice WHERE id = %s) "
        "UPDATE invoicing_invoice SET version = (SELECT next FROM v) + 1 WHERE id = %s"
    )
    assert db_rejects(lambda: sql(statement, [pk, pk])) == CHECK_VIOLATION


def test_sql_multirow_rollback_attempt_changes_no_row(ctx):
    """Un UPDATE masivo que intenta devolver todas las facturas a la versión 1 falla
    entero: tampoco cambia las filas en las que sí sería válido."""
    a, b = draft(ctx), draft(ctx)
    services.edit_draft(a, user=ctx.admin, notes="a")
    assert (
        db_rejects(lambda: sql("UPDATE invoicing_invoice SET version = 1, notes = 'pisado'"))
        == CHECK_VIOLATION
    )
    assert Invoice.objects.get(pk=a.pk).version == 2
    assert Invoice.objects.get(pk=b.pk).notes == ""


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE invoicing_invoice DISABLE TRIGGER invoicing_invoice_version_guard",
        "ALTER TABLE invoicing_purchaseinvoice DISABLE TRIGGER ALL",
        "DROP TRIGGER invoicing_invoice_version_guard ON invoicing_invoice",
        "DROP FUNCTION invoicing_document_version_guard() CASCADE",
        "CREATE OR REPLACE FUNCTION invoicing_document_version_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "SET session_replication_role = replica",
        "ALTER TABLE invoicing_invoice DROP CONSTRAINT invoice_version_positive",
        "ALTER TABLE invoicing_invoice ALTER COLUMN version SET DEFAULT 5",
    ],
)
def test_app_role_cannot_disable_or_replace_the_version_guard(ctx, statement):
    pk = draft(ctx).pk
    assert db_rejects(lambda: sql(statement)) == INSUFFICIENT_PRIVILEGE
    # El guarda sigue activo después del intento.
    assert (
        db_rejects(lambda: sql(_bump_sql("invoicing_invoice", "version + 5"), [pk]))
        == CHECK_VIOLATION
    )


def test_sql_from_company_a_cannot_touch_or_read_company_b_version(ctx, scene_b, company_b):
    with company_context(company_b):
        foreign = draft(scene_b)
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE invoicing_invoice SET version = version + 1 WHERE id = %s", [foreign.pk]
        )
        assert cursor.rowcount == 0
        cursor.execute("SELECT version FROM invoicing_invoice WHERE id = %s", [foreign.pk])
        assert cursor.fetchall() == []
    with company_context(company_b):
        assert Invoice.objects.get(pk=foreign.pk).version == 1


def test_service_ignores_a_stale_in_memory_version(ctx):
    """El servicio compara con la fila bloqueada y releída, no con el objeto que recibe:
    un objeto en memoria con la versión vieja no "coincide" con su propia copia."""
    invoice = draft(ctx)
    stale_copy = Invoice.objects.get(pk=invoice.pk)
    services.edit_draft(invoice, user=ctx.admin, notes="a", expected_version=1)
    assert stale_copy.version == 1
    with pytest.raises(services.VersionConflictError):
        services.edit_draft(
            stale_copy, user=ctx.admin, notes="b", expected_version=stale_copy.version
        )
    stale_copy.version = 2  # aunque el objeto mienta en sentido contrario
    services.edit_draft(stale_copy, user=ctx.admin, notes="c", expected_version=2)
    assert Invoice.objects.get(pk=invoice.pk).version == 3


def test_purchase_service_conflict_then_delete_with_right_version(pctx):
    invoice = pdraft(pctx)
    purchase_services.edit_purchase_draft(invoice, user=pctx.admin, notes="a", expected_version=1)
    with pytest.raises(services.VersionConflictError):
        purchase_services.delete_purchase_draft(invoice, user=pctx.admin, expected_version=1)
    purchase_services.delete_purchase_draft(invoice, user=pctx.admin, expected_version=2)
    assert not PurchaseInvoice.objects.filter(pk=invoice.pk).exists()
