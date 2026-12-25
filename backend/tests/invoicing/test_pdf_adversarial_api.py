"""Pruebas adversariales del endpoint ``GET /api/invoicing/invoices/{id}/pdf/``:
parámetros, métodos, Accept, HEAD/OPTIONS, Range, identificadores raros, permisos y
aislamiento por subdominio, límite de peticiones, nombre de archivo, cabecera
``X-Issuer-Data-Missing`` y que la API de facturas (6a) y las compras (6b) no han
cambiado salvo el campo ``language``."""

import io
import re
from decimal import Decimal

import pytest
from pypdf import PdfReader

from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.invoicing import printing, services
from apps.invoicing.models import Invoice, InvoiceStatus
from apps.invoicing.serializers import InvoiceInternalListSerializer
from apps.parties import services as party_services

from .helpers import draft, issue, ln
from .purchase_helpers import DAY as PDAY
from .purchase_helpers import SUPPLIER_DAY

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
PURCHASES = "/api/invoicing/purchase-invoices/"
STREET = "Avenida 3"


def _text(content: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)


def _url(pk, query=""):
    return f"{INVOICES}{pk}/pdf/{query}"


@pytest.fixture
def issued(company_a, scene):
    with company_context(company_a):
        return issue(scene, draft(scene, [ln("Servicio", price="1500")])).invoice


@pytest.fixture
def api(client_for, company_a):
    return lambda user: client_for(user, company_a)


# ------------------------------------------------------------------- parámetros


@pytest.mark.parametrize(
    "query",
    [
        "?inline=",
        "?inline=%201",
        "?inline=1%20",
        "?inline=01",
        "?inline=%EF%BC%91",  # "1" de ancho completo
        "?inline=1%00",
        "?inline=yes",
        "?inline=on",
        "?inline=-1",
        "?inline=1&inline=0",
        "?INLINE=1",
        "?inline[]=1",
        "?download=1",
        "?inline=1&x=",
    ],
)
def test_invalid_query_params_give_json_400(api, issued, admin_a, query):
    response = api(admin_a).get(_url(issued.pk, query))
    assert response.status_code == 400, query
    assert response["Content-Type"].startswith("application/json")
    assert "Content-Disposition" not in response


def test_format_override_param_never_returns_500(api, issued, admin_a):
    for query in ("?format=json", "?format=pdf", "?format=xml", "?format=api"):
        response = api(admin_a).get(_url(issued.pk, query))
        assert response.status_code in (400, 404), (query, response.status_code)


@pytest.mark.parametrize(
    "pk", ["abc", "0", "-1", "1.0", "1e3", "99999999999999999999999", "%20", "１"]
)
def test_weird_ids_are_404_not_500(api, issued, admin_a, pk):
    response = api(admin_a).get(f"{INVOICES}{pk}/pdf/")
    assert response.status_code == 404, pk


# -------------------------------------------------------------- métodos y cabeceras


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_write_methods_not_allowed(api, issued, admin_a, method):
    """Solo GET (y HEAD). Hoy el permiso por acción responde antes que el método (403
    "Tu rol no permite esta acción." incluso al administrador); se admite 403 o 405."""
    response = getattr(api(admin_a), method)(_url(issued.pk), {}, format="json")
    assert response.status_code in (403, 405)
    assert response["Content-Type"].startswith("application/json")
    assert api(admin_a).get(f"{INVOICES}{issued.pk}/").data["status"] == "issued"


def test_head_returns_headers_without_body(api, issued, admin_a):
    response = api(admin_a).head(_url(issued.pk))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'attachment; filename="FV-2026-000001.pdf"'
    assert response.content == b""


def test_options_does_not_return_the_pdf(api, issued, admin_a):
    response = api(admin_a).options(_url(issued.pk))
    assert response.status_code in (200, 403, 405)
    assert not response.content.startswith(b"%PDF")
    assert "Content-Disposition" not in response


def test_range_header_is_ignored_full_document(api, issued, admin_a):
    full = api(admin_a).get(_url(issued.pk)).content
    response = api(admin_a).get(_url(issued.pk), HTTP_RANGE="bytes=0-10")
    assert response.status_code == 200
    assert response.content == full


@pytest.mark.parametrize(
    "accept",
    [
        "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,*/*;q=0.8",
        "*/*",
        "application/pdf;q=0.5, application/json;q=0.1",
        "application/*",
    ],
)
def test_browser_like_accept_headers_get_the_pdf(api, issued, admin_a, accept):
    response = api(admin_a).get(_url(issued.pk), HTTP_ACCEPT=accept)
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")


def test_empty_accept_behaves_like_invoice_detail(api, issued, admin_a):
    """Accept vacío: el PDF responde igual que el detalle de la factura (misma
    negociación de DRF), sin 500."""
    pdf = api(admin_a).get(_url(issued.pk), HTTP_ACCEPT="")
    detail = api(admin_a).get(f"{INVOICES}{issued.pk}/", HTTP_ACCEPT="")
    assert pdf.status_code == detail.status_code
    assert pdf["Content-Type"].startswith("application/json") or pdf.status_code == 200


def test_unacceptable_accept_gives_json_406(api, issued, admin_a):
    response = api(admin_a).get(_url(issued.pk), HTTP_ACCEPT="image/png")
    assert response.status_code == 406
    assert response["Content-Type"].startswith("application/json")


def test_security_headers_on_pdf(api, issued, admin_a):
    response = api(admin_a).get(_url(issued.pk, "?inline=1"))
    assert "no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Type"] == "application/pdf"


# ----------------------------------------------------------- nombre de archivo


def test_content_disposition_is_strict_ascii(api, company_a, scene, admin_a):
    with company_context(company_a):
        invoices = [issue(scene, draft(scene)).invoice for _ in range(3)] + [draft(scene)]
    for invoice in invoices:
        value = api(admin_a).get(_url(invoice.pk, "?inline=1"))["Content-Disposition"]
        assert re.fullmatch(r'inline; filename="(FV-\d{4}-\d{6}|borrador-\d+)\.pdf"', value)


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ('FV-2026-000001"; x=y\r\nSet-Cookie: a=b', "FV-2026-000001xySet-Cookieab.pdf"),
        ("../../etc/passwd", "etcpasswd.pdf"),
        ("FV-2026-ÑÑ0001", "FV-2026-0001.pdf"),
        ("FV‐ 2026", "FV2026.pdf"),
    ],
)
def test_filename_sanitizes_any_number(number, expected):
    invoice = Invoice(pk=7, status=InvoiceStatus.ISSUED, number=number)
    assert printing.pdf_filename(invoice) == expected


def test_draft_filename_uses_integer_pk():
    assert printing.pdf_filename(Invoice(pk=42, status=InvoiceStatus.DRAFT)) == "borrador-42.pdf"


# ------------------------------------------------- permisos y aislamiento por Host


def test_other_company_draft_and_issued_are_404(api, admin_a, company_b, scene_b):
    with company_context(company_b):
        foreign_draft = draft(scene_b)
        foreign_issued = issue(scene_b, draft(scene_b)).invoice
    for invoice in (foreign_draft, foreign_issued):
        response = api(admin_a).get(_url(invoice.pk))
        assert response.status_code == 404
        assert not response.content.startswith(b"%PDF")


def test_token_of_company_a_on_host_of_company_b(client_for, issued, admin_a, company_b):
    """Mismo usuario, Host de otra empresa: el token (claim cid) no vale allí."""
    client = client_for(admin_a, company_b)
    assert client.get(_url(issued.pk)).status_code in (401, 403, 404)


def test_member_of_both_companies_sees_each_only_on_its_host(
    client_for, issued, admin_a, company_a, company_b, scene_b
):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    with company_context(company_b):
        foreign = issue(scene_b, draft(scene_b)).invoice
    on_a = client_for(admin_a, company_a)
    on_b = client_for(admin_a, company_b)
    assert on_a.get(_url(issued.pk)).status_code == 200
    assert on_a.get(_url(foreign.pk)).status_code == 404
    assert on_b.get(_url(foreign.pk)).status_code == 200
    assert on_b.get(_url(issued.pk)).status_code == 404


def test_root_domain_and_unknown_subdomain(client_for, issued, admin_a):
    for host in ("erp.test", "noexiste.erp.test", "testserver"):
        response = client_for(admin_a, host).get(_url(issued.pk))
        assert response.status_code in (400, 401, 403, 404), host
        assert not response.content.startswith(b"%PDF")


def test_inactive_membership_cannot_download(api, issued, member, company_a):
    accountant = member(Role.ACCOUNTANT)
    client = api(accountant)
    assert client.get(_url(issued.pk)).status_code == 200
    Membership.objects.filter(user=accountant, company=company_a).update(is_active=False)
    response = client.get(_url(issued.pk))
    assert response.status_code in (401, 403)
    assert not response.content.startswith(b"%PDF")


def test_inactive_user_cannot_download(api, issued, viewer_a):
    viewer_a.is_active = False
    viewer_a.save(update_fields=["is_active"])
    assert api(viewer_a).get(_url(issued.pk)).status_code in (401, 403)


def test_viewer_never_gets_customer_street_issued_or_draft(api, company_a, scene, viewer_a):
    with company_context(company_a):
        issued = issue(scene, draft(scene)).invoice
        preview = draft(scene)
    for invoice in (issued, preview):
        content = api(viewer_a).get(_url(invoice.pk)).content
        text = _text(content)
        assert STREET not in text and STREET.replace(" ", "") not in text.replace(" ", "")
        assert STREET.encode() not in content
        meta = PdfReader(io.BytesIO(content)).metadata
        assert all(STREET not in str(value) for value in meta.values())


def test_viewer_street_hidden_even_when_street_looks_like_city(
    api, company_a, scene, admin_a, viewer_a
):
    with company_context(company_a):
        party_services.edit_party(scene.customer, user=admin_a, address="Calle Secreta 99")
        invoice = draft(scene)
    assert "Calle Secreta 99" in _text(api(admin_a).get(_url(invoice.pk)).content)
    assert "Calle Secreta 99" not in _text(api(viewer_a).get(_url(invoice.pk)).content)


def test_demoted_to_viewer_mid_session_loses_street(api, issued, member, company_a):
    accountant = member(Role.ACCOUNTANT)
    client = api(accountant)
    assert STREET in _text(client.get(_url(issued.pk)).content)
    Membership.objects.filter(user=accountant, company=company_a).update(role=Role.VIEWER)
    assert STREET not in _text(client.get(_url(issued.pk)).content)


def test_service_rejects_purchase_invoice_with_same_pk(company_a, admin_a, pscene):
    """Un objeto que no es una factura de venta (p. ej. una compra) no se imprime."""
    from apps.invoicing import purchase_services

    from .purchase_helpers import pln

    with company_context(company_a):
        purchase = purchase_services.create_purchase_draft(
            user=admin_a,
            supplier=pscene.supplier,
            supplier_invoice_number="F-1",
            supplier_invoice_date=SUPPLIER_DAY,
            registration_date=PDAY,
            supplier_total=pln().unit_price,
            lines=[pln()],
        )
        with pytest.raises(services.InvoicingError):
            printing.invoice_pdf(purchase, user=admin_a)


# ---------------------------------------------------------------------- límite


def test_throttle_counts_only_successes_and_is_per_user(api, issued, admin_a, viewer_a, settings):
    settings.ACCOUNTING_REPORT_THROTTLE_RATE = "2/min"
    client = api(admin_a)
    for _ in range(3):
        assert client.get(_url(issued.pk, "?bad=1")).status_code == 400
        assert client.get(_url(999999999)).status_code == 404
    assert client.get(_url(issued.pk)).status_code == 200
    assert client.get(_url(issued.pk)).status_code == 200
    blocked = client.get(_url(issued.pk))
    assert blocked.status_code == 429
    assert "Retry-After" in blocked
    # Otro usuario de la misma empresa tiene su propio contador.
    assert api(viewer_a).get(_url(issued.pk)).status_code == 200


def test_throttle_counter_is_per_company(
    client_for, issued, admin_a, company_a, company_b, scene_b, settings
):
    settings.ACCOUNTING_REPORT_THROTTLE_RATE = "1/min"
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    with company_context(company_b):
        foreign = issue(scene_b, draft(scene_b)).invoice
    on_a = client_for(admin_a, company_a)
    assert on_a.get(_url(issued.pk)).status_code == 200
    assert on_a.get(_url(issued.pk)).status_code == 429
    assert client_for(admin_a, company_b).get(_url(foreign.pk)).status_code == 200


def test_head_counts_against_the_limit(api, issued, admin_a, settings):
    settings.ACCOUNTING_REPORT_THROTTLE_RATE = "1/min"
    client = api(admin_a)
    assert client.head(_url(issued.pk)).status_code == 200
    assert client.get(_url(issued.pk)).status_code == 429


# -------------------------------------------------- datos del emisor incompletos


def test_missing_header_on_issued_uses_snapshot_not_current_profile(api, company_a, scene, admin_a):
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_form="", share_capital=None)
        incomplete = issue(scene, draft(scene)).invoice
        preview = draft(scene)
    assert api(admin_a).get(_url(incomplete.pk))["X-Issuer-Data-Missing"] == (
        "legal_form,share_capital"
    )
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a, legal_form="SA", share_capital=Decimal("1000000")
        )
    # La emitida conserva su copia fija; el borrador sigue el perfil actual.
    assert api(admin_a).get(_url(incomplete.pk))["X-Issuer-Data-Missing"] == (
        "legal_form,share_capital"
    )
    assert "X-Issuer-Data-Missing" not in api(admin_a).get(_url(preview.pk))


def test_missing_header_for_viewer_and_head(api, company_a, scene, admin_a, viewer_a):
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, trade_register_place="")
        invoice = draft(scene)
    assert api(viewer_a).get(_url(invoice.pk))["X-Issuer-Data-Missing"] == "trade_register_place"
    assert api(admin_a).head(_url(invoice.pk))["X-Issuer-Data-Missing"] == "trade_register_place"


def test_missing_header_values_are_known_codes(api, company_a, admin_b, company_b, client_for):
    """Empresa sin perfil fiscal: todos los códigos, en el orden de ISSUER_PRINT_FIELDS
    y solo ASCII."""
    from apps.accounting import services as accounting

    with company_context(company_b):
        account = accounting.create_account(code="701", name="Ventas", user=admin_b)
        customer = party_services.create_party(
            user=admin_b, name="Cliente B", kind="individual", is_customer=True
        )
        invoice = services.create_draft(
            user=admin_b, customer=customer, lines=[ln(account=account)]
        )
    response = client_for(admin_b, company_b).get(_url(invoice.pk))
    value = response["X-Issuer-Data-Missing"]
    assert value.split(",") == list(printing.ISSUER_PRINT_FIELDS)
    assert value.isascii()


def test_zero_share_capital_is_reported_missing(api, company_a, scene, admin_a):
    """Decisión del usuario (correcciones del PDF): un capital 0 de una sociedad se avisa
    (antes no se avisaba). Se imprime tal cual."""
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, share_capital=Decimal("0"))
        invoice = draft(scene)
    response = api(admin_a).get(_url(invoice.pk))
    assert response["X-Issuer-Data-Missing"] == "share_capital"
    text = re.sub(r"\s+", " ", _text(response.content))
    assert "Capital social: 0 FCFA" in text
    assert "Faltan datos del emisor: capital social (es 0)" in text


# -------------------------------------------- 6a y 6b sin cambios salvo language


def test_invoice_list_rows_have_no_language(api, issued, admin_a):
    rows = api(admin_a).get(INVOICES).data
    rows = rows["results"] if isinstance(rows, dict) and "results" in rows else rows
    assert rows and set(rows[0]) == set(InvoiceInternalListSerializer.Meta.fields)
    assert "language" not in rows[0]


def test_invoice_detail_adds_only_language(api, issued, admin_a):
    detail = api(admin_a).get(f"{INVOICES}{issued.pk}/").data
    assert detail["language"] == "es"
    assert not any(key.startswith("pdf") for key in detail)


def test_detail_rejects_query_params_still(api, issued, admin_a):
    assert api(admin_a).get(f"{INVOICES}{issued.pk}/?inline=1").status_code == 400


def test_create_audit_includes_language(api, scene, admin_a, company_a):
    response = api(admin_a).post(
        INVOICES, {"customer": scene.customer.pk, "lines": []}, format="json"
    )
    with company_context(company_a):
        log = AuditLog.objects.filter(object_id=str(response.data["id"]), action="create").latest(
            "id"
        )
    assert "language" in str(log.changes)


def test_edit_with_only_language_does_not_touch_other_fields(api, company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, [ln("A", price="10")], notes="n")
    response = api(admin_a).post(
        f"{INVOICES}{invoice.pk}/edit/", {"expected_version": 1, "language": "fr"}, format="json"
    )
    assert response.status_code == 200
    with company_context(company_a):
        log = AuditLog.objects.filter(object_id=str(invoice.pk), action="update").latest("id")
        fresh = Invoice.objects.get(pk=invoice.pk)
    assert set(log.changes) == {"language"}
    assert fresh.notes == "n" and fresh.total == invoice.total


def test_purchase_api_has_no_language_and_no_pdf(api, pscene, admin_a, company_a):
    from .test_purchase_api import _payload

    client = api(admin_a)
    response = client.post(PURCHASES, {**_payload(pscene), "language": "fr"}, format="json")
    assert response.status_code == 400
    response = client.post(PURCHASES, _payload(pscene), format="json")
    assert response.status_code == 201
    assert "language" not in response.data
    pk = response.data["id"]
    assert "language" not in client.get(f"{PURCHASES}{pk}/").data
    assert client.get(f"{PURCHASES}{pk}/pdf/").status_code == 404


def test_issue_flow_unchanged(api, scene, admin_a, company_a):
    client = api(admin_a)
    response = client.post(
        INVOICES,
        {
            "customer": scene.customer.pk,
            "issue_date": "2026-03-10",
            "lines": [
                {"description": "S", "quantity": "2", "unit_price": "1500.5"},
                {
                    "description": "M",
                    "quantity": "1",
                    "unit_price": "999",
                    "discount_percent": "50",
                },
            ],
        },
        format="json",
    )
    pk = response.data["id"]
    issued = client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert issued.status_code == 200
    detail = client.get(f"{INVOICES}{pk}/").data
    assert detail["number"] == "FV-2026-000001"
    assert detail["total"] == "3501"
