"""PDF de las facturas de venta (``GET /api/invoicing/invoices/{id}/pdf/``) e idioma de la
factura: contenido (texto extraído con pypdf), determinismo, permisos y aislamiento,
borrador frente a emitida, nombre de archivo, caracteres especiales y de control,
varias páginas, datos del emisor incompletos e idioma inmutable desde la emisión."""

import datetime
import io
import re
import time
from decimal import Decimal

import pytest
from pypdf import PdfReader

from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import (
    DEFAULT_INVOICE_LANGUAGE,
    MAX_INVOICE_LINES,
    CompanyFiscalProfile,
    Invoice,
    InvoiceLanguage,
)
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services
from tests.conftest import company_host

from ..accounting.helpers import CHECK_VIOLATION, db_accepts, db_rejects, sql
from .helpers import DAY, D, draft, issue, ln

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
NNBSP = " "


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


def _pdf_url(invoice, query=""):
    return f"{INVOICES}{invoice.pk}/pdf/{query}"


def _text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    return "\n".join(page.extract_text() for page in reader.pages)


def _flat(content: bytes) -> str:
    """Texto extraído con los espacios (también el fino) reducidos a uno."""
    return re.sub(r"[ \t\n ]+", " ", _text(content))


def _pages(content: bytes) -> int:
    return len(PdfReader(io.BytesIO(content)).pages)


@pytest.fixture
def issued(company_a, scene):
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln("Consultoría técnica", quantity="2", price="1500.5"),
                ln("Material", quantity="1", price="999", discount="50"),
            ],
            notes="Nota interna secreta",
        )
        invoice = issue(scene, invoice).invoice
    return invoice


@pytest.fixture
def a_draft(company_a, scene):
    with company_context(company_a):
        return draft(scene, [ln("Servicio de prueba", price="1234567")], notes="Interna")


# ------------------------------------------------------------------ factura emitida


def test_issued_invoice_pdf_content(api, issued, admin_a):
    response = api(admin_a).get(_pdf_url(issued))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == 'attachment; filename="FV-2026-000001.pdf"'
    assert "no-store" in response["Cache-Control"]
    assert "X-Issuer-Data-Missing" not in response
    content = response.content
    assert content.startswith(b"%PDF-")
    text = _flat(content)
    assert "FACTURA" in text
    assert "FV-2026-000001" in text
    assert "10/03/2026" in text  # fecha de expedición
    assert "09/04/2026" in text  # vencimiento: 30 días del cliente
    assert "Moneda FCFA" in text  # XAF se imprime como FCFA (P21)
    assert "Serie FV-2026" in text  # serie (P20)
    # Emisor (copia fija) y menciones mercantiles (FA9: R1, R2).
    assert "Empresa Emisora SA" in text
    assert "Forma jurídica: SA" in text
    assert "Capital social: 10.000.000 FCFA" in text
    assert "Calle Independencia 1, Malabo, Bioko Norte, Guinea Ecuatorial" in text
    assert "NIF: NIF123" in text
    assert "RCCM GQ-MAL-2020-B-1 (inscrita en Malabo)" in text
    # Cliente (copia fija): nombre, dirección y NIF.
    assert "Cliente Uno SL" in text and "Avenida 3" in text and "NIF: C-001" in text
    # Líneas e importes con el formato español.
    assert "Consultoría técnica" in text and "1.500,5" in text and "3.001" in text
    assert "Material" in text and "50" in text and "500" in text
    assert "Total sin IVA (FCFA)" in text and "3.501" in text
    # Marca sin IVA; ni borrador ni observaciones (internas, D-087).
    assert printing.VAT_NOT_INCLUDED_NOTICE[InvoiceLanguage.ES] in text
    assert "BORRADOR" not in text
    assert "Nota interna secreta" not in text
    assert "Página 1 de 1" in text


def test_pdf_metadata_are_fixed(api, issued, admin_a):
    reader = PdfReader(io.BytesIO(api(admin_a).get(_pdf_url(issued)).content))
    meta = reader.metadata
    assert meta["/CreationDate"].startswith("D:20260310000000")
    assert meta["/ModDate"].startswith("D:20260310000000")
    assert meta["/Title"] == "Factura FV-2026-000001"
    assert meta["/Author"] == "Empresa Emisora SA"


def test_pdf_is_deterministic(api, issued, admin_a, company_a):
    client = api(admin_a)
    first = client.get(_pdf_url(issued)).content
    second = client.get(_pdf_url(issued)).content
    assert first == second
    # Y con el servicio directamente (otra transacción, otra instancia).
    with company_context(company_a):
        again = printing.invoice_pdf(Invoice.objects.get(pk=issued.pk), user=admin_a).content
    assert again == first


def test_issued_pdf_uses_snapshot_not_current_data(api, issued, admin_a, company_a, scene):
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_name="Nombre Nuevo SA")
        party_services.edit_party(scene.customer, user=admin_a, name="Cliente Renombrado")
    text = _flat(api(admin_a).get(_pdf_url(issued)).content)
    assert "Empresa Emisora SA" in text and "Nombre Nuevo SA" not in text
    assert "Cliente Uno SL" in text and "Cliente Renombrado" not in text


def test_inline_query_param(api, issued, admin_a):
    client = api(admin_a)
    response = client.get(_pdf_url(issued, "?inline=1"))
    assert response["Content-Disposition"] == 'inline; filename="FV-2026-000001.pdf"'
    response = client.get(_pdf_url(issued, "?inline=0"))
    assert response["Content-Disposition"].startswith("attachment;")
    for query in ("?inline=2", "?inline=true", "?foo=1", "?inline=1&inline=1"):
        response = client.get(_pdf_url(issued, query))
        assert response.status_code == 400, query
        assert response["Content-Type"].startswith("application/json")


def test_accept_header_pdf_and_json(api, issued, admin_a):
    client = api(admin_a)
    assert client.get(_pdf_url(issued), HTTP_ACCEPT="application/pdf").status_code == 200
    assert client.get(_pdf_url(issued), HTTP_ACCEPT="application/json").status_code == 200
    # Un error con Accept: application/pdf sigue siendo JSON.
    response = client.get(f"{INVOICES}999999999/pdf/", HTTP_ACCEPT="application/pdf")
    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")


# ------------------------------------------------------------------------ borrador


def test_draft_pdf_is_a_marked_preview(api, a_draft, admin_a):
    response = api(admin_a).get(_pdf_url(a_draft))
    assert response.status_code == 200
    assert response["Content-Disposition"] == f'attachment; filename="borrador-{a_draft.pk}.pdf"'
    text = _flat(response.content)
    assert "BORRADOR — sin número, no válido" in text
    assert "Sin número (borrador)" in text
    assert printing.VAT_NOT_INCLUDED_NOTICE[InvoiceLanguage.ES] in text
    assert "FV-" not in text
    # Datos actuales del perfil fiscal y del cliente.
    assert "Empresa Emisora SA" in text and "Cliente Uno SL" in text
    assert "1.234.567" in text
    assert "Interna" not in text


def test_draft_without_issue_date(api, company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, issue_date=None)
    text = _flat(api(admin_a).get(_pdf_url(invoice)).content)
    assert "Se fija al emitir" in text


def test_draft_pdf_follows_current_profile(api, a_draft, admin_a, company_a):
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_name="Nombre Nuevo SA")
    text = _flat(api(admin_a).get(_pdf_url(a_draft)).content)
    assert "Nombre Nuevo SA" in text


# ------------------------------------------------------------------------- idioma


def test_french_invoice(api, company_a, scene, admin_a):
    client = api(admin_a)
    payload = {
        "customer": scene.customer.pk,
        "issue_date": DAY.isoformat(),
        "language": "fr",
        "lines": [{"description": "Conseil", "quantity": "1234.5", "unit_price": "1000"}],
    }
    response = client.post(INVOICES, payload, format="json")
    assert response.status_code == 201, response.data
    assert response.data["language"] == "fr"
    pk = response.data["id"]
    assert (
        client.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json").status_code
        == 200
    )
    text = _flat(client.get(f"{INVOICES}{pk}/pdf/").content)
    # P33: "fr" es una factura bilingüe español/francés, el español primero.
    assert "FACTURA / FACTURE" in text
    assert "Fecha de expedición / Date d’émission" in text
    assert "Vencimiento / Échéance" in text
    assert "Descripción / Désignation" in text and "Importe / Montant" in text
    assert "Página 1 de 1 / Page 1 sur 1" in text
    assert printing.VAT_NOT_INCLUDED_NOTICE[InvoiceLanguage.ES] in text
    assert printing.VAT_NOT_INCLUDED_NOTICE[InvoiceLanguage.FR] in text
    assert "Domicilio social / Siège social" in text
    # Números y países con el formato del español (lengua fiscal).
    assert "Guinea Ecuatorial" in text and "Guinée équatoriale" not in text
    assert "1.234.500" in text and "1.234,5" in text and "10.000.000 FCFA" in text
    assert NNBSP not in _text(client.get(f"{INVOICES}{pk}/pdf/").content)


def test_language_default_and_edit(api, company_a, scene, admin_a):
    client = api(admin_a)
    payload = {"customer": scene.customer.pk, "lines": []}
    response = client.post(INVOICES, payload, format="json")
    assert response.data["language"] == DEFAULT_INVOICE_LANGUAGE == "es"
    pk = response.data["id"]
    response = client.post(
        f"{INVOICES}{pk}/edit/", {"expected_version": 1, "language": "fr"}, format="json"
    )
    assert response.status_code == 200 and response.data["language"] == "fr"
    with company_context(company_a):
        log = AuditLog.objects.filter(object_id=str(pk), action="update").latest("id")
    assert log.changes["language"] == ["es", "fr"]
    assert client.get(f"{INVOICES}{pk}/").data["language"] == "fr"
    for bad in ("pt", "ES", "", None, 1, ["es"]):
        response = client.post(
            f"{INVOICES}{pk}/edit/", {"expected_version": 1, "language": bad}, format="json"
        )
        assert response.status_code == 400, bad
    response = client.post(INVOICES, {**payload, "language": "de"}, format="json")
    assert response.status_code == 400


def test_language_service_validation(company_a, scene, admin_a):
    with company_context(company_a):
        for bad in ("pt", 3, "Es", ""):
            with pytest.raises(InvoicingError, match="idioma"):
                draft(scene, language=bad)
        invoice = draft(scene)
        for bad in ("pt", None):
            with pytest.raises(InvoicingError, match="idioma"):
                services.edit_draft(invoice, user=admin_a, language=bad)
        assert draft(scene, language="fr").language == "fr"
        assert draft(scene).language == "es"


def test_language_is_immutable_once_issued(issued, company_a, admin_a):
    with company_context(company_a):
        with pytest.raises(InvoicingError, match="emitida"):
            services.edit_draft(issued, user=admin_a, language="fr")
        # SQL directo con el rol de la aplicación: el trigger lo rechaza (23514).
        assert (
            db_rejects(
                lambda: sql(
                    "UPDATE invoicing_invoice SET language = 'fr' WHERE id = %s", [issued.pk]
                )
            )
            == CHECK_VIOLATION
        )
        assert Invoice.objects.get(pk=issued.pk).language == "es"


def test_language_check_in_database(a_draft, company_a):
    with company_context(company_a):
        db_accepts(
            lambda: sql("UPDATE invoicing_invoice SET language = 'en' WHERE id = %s", [a_draft.pk])
        )
        assert (
            db_rejects(
                lambda: sql(
                    "UPDATE invoicing_invoice SET language = 'pt' WHERE id = %s", [a_draft.pk]
                )
            )
            == CHECK_VIOLATION
        )


def test_every_language_has_texts_and_format():
    """Añadir un idioma a ``InvoiceLanguage`` exige añadir sus textos y su formato."""
    assert set(printing.LANGUAGES) == set(InvoiceLanguage.values)
    for language, profile in printing.LANGUAGES.items():
        assert set(profile.texts) == set(printing.TEXT_KEYS), language
        assert profile.thousands_separator and profile.decimal_separator
    if printing.VAT_NOT_INCLUDED_NOTICE is not None:
        assert set(printing.VAT_NOT_INCLUDED_NOTICE) == set(InvoiceLanguage.values)


# ---------------------------------------------------------------------- permisos


def test_roles_can_download(api, issued, admin_a, accountant_a, viewer_a):
    for user in (admin_a, accountant_a, viewer_a):
        assert api(user).get(_pdf_url(issued)).status_code == 200


def test_viewer_pdf_hides_customer_street(api, issued, admin_a, viewer_a):
    """D-079: el lector no ve la calle del cliente, tampoco en el PDF."""
    viewer_text = _flat(api(viewer_a).get(_pdf_url(issued)).content)
    admin_text = _flat(api(admin_a).get(_pdf_url(issued)).content)
    assert "Avenida 3" in admin_text and "Avenida 3" not in viewer_text
    assert "Cliente Uno SL" in viewer_text and "Bata" in viewer_text


def test_other_company_invoice_is_404(api, scene, scene_b, admin_a, admin_b, company_b):
    with company_context(company_b):
        foreign = issue(scene_b, draft(scene_b)).invoice
    response = api(admin_a).get(_pdf_url(foreign))
    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")


def test_anonymous_and_non_member(client_for, issued, company_a, make_user):
    from rest_framework.test import APIClient

    anonymous = APIClient()
    response = anonymous.get(_pdf_url(issued), HTTP_HOST=company_host(company_a))
    assert response.status_code == 401
    outsider = make_user("outsider.pdf@example.com")
    client = client_for(outsider)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    assert client.get(_pdf_url(issued)).status_code in (401, 403)


def test_service_requires_membership(issued, company_a, make_user):
    outsider = make_user("outsider.pdf2@example.com")
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        printing.invoice_pdf(issued, user=outsider)


def test_service_rejects_other_company_invoice(scene, scene_b, company_a, company_b, admin_a):
    with company_context(company_b):
        foreign = issue(scene_b, draft(scene_b)).invoice
    with company_context(company_a), pytest.raises(InvoicingError):
        printing.invoice_pdf(foreign, user=admin_a)


def test_only_get_is_allowed(api, issued, admin_a):
    client = api(admin_a)
    assert client.post(_pdf_url(issued), {}, format="json").status_code in (403, 405)
    assert client.delete(_pdf_url(issued)).status_code in (403, 405)


def test_pdf_throttle(api, issued, admin_a, settings):
    settings.ACCOUNTING_REPORT_THROTTLE_RATE = "2/min"
    client = api(admin_a)
    assert client.get(_pdf_url(issued)).status_code == 200
    assert client.get(_pdf_url(issued)).status_code == 200
    response = client.get(_pdf_url(issued))
    assert response.status_code == 429
    assert response["Content-Type"].startswith("application/json")
    # Contador propio: el detalle sigue disponible.
    assert client.get(f"{INVOICES}{issued.pk}/").status_code == 200


# ----------------------------------------------------- datos del emisor incompletos


def test_missing_profile_data_draft(api, company_a, scene, admin_a):
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name="",
            legal_form="",
            share_capital=None,
            trade_register_number="",
            trade_register_place="",
        )
        invoice = draft(scene)
    response = api(admin_a).get(_pdf_url(invoice))
    assert response.status_code == 200
    assert response["X-Issuer-Data-Missing"] == (
        "legal_name,legal_form,share_capital,trade_register_number,trade_register_place"
    )
    text = _flat(response.content)
    assert "Faltan datos del emisor: razón social, forma jurídica, capital social" in text


def test_missing_optional_mentions_on_issued(api, company_a, scene, admin_a):
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a, trade_register_number="", trade_register_place=""
        )
        invoice = issue(scene, draft(scene)).invoice
    response = api(admin_a).get(_pdf_url(invoice))
    assert response["X-Issuer-Data-Missing"] == "trade_register_number,trade_register_place"
    text = _flat(response.content)
    # Decisión del usuario: en la emitida no se imprime la instrucción interna (solo la
    # cabecera).
    assert "Faltan datos" not in text
    assert "RCCM" not in text  # sin número ni lugar no hay mención RCCM


def test_company_without_profile(api, company_b, admin_b):
    """Empresa sin perfil fiscal: la vista previa se genera con todos los avisos."""
    from apps.accounting import services as accounting

    with company_context(company_b):
        assert not CompanyFiscalProfile.objects.exists()
        account = accounting.create_account(code="701", name="Ventas", user=admin_b)
        customer = party_services.create_party(
            user=admin_b, name="Cliente B", kind="individual", is_customer=True
        )
        invoice = services.create_draft(
            user=admin_b, customer=customer, lines=[ln(account=account)]
        )
        data = printing.printable_invoice(invoice, show_customer_street=True)
        content = printing.invoice_pdf(invoice, user=admin_b).content
    assert data.missing_issuer_data == printing.ISSUER_PRINT_FIELDS
    assert "Faltan datos del emisor: razón social, NIF, domicilio" in _flat(content)


# -------------------------------------------------------- caracteres especiales


def test_special_characters(api, company_a, scene, admin_a):
    with company_context(company_a):
        customer = party_services.create_party(
            user=admin_a,
            name="Peña & Façade «Ñandú» <b>x</b>",
            kind="company",
            is_customer=True,
            address="Rue de l’Église 5",
            city="Bata",
        )
        invoice = services.create_draft(
            user=admin_a,
            customer=customer,
            lines=[ln("Año ç € — «comillas» 中文 \U0001f600 & <tag>")],
        )
    text = _flat(api(admin_a).get(_pdf_url(invoice)).content)
    assert "Peña & Façade «Ñandú» <b>x</b>" in text
    assert "Rue de l’Église 5" in text
    # Los caracteres que la fuente no tiene salen como "?" (CJK); el resto, tal cual.
    assert "Año ç € — «comillas» ?? " in text
    assert "&amp;" not in text


def test_clean_text_removes_control_and_bidi():
    assert printing.clean_text("a‮b​c⁦d⁩") == "abcd"
    assert printing.clean_text("uno\ndos\tTres cuatro\r\n") == "uno dos Tres cuatro"
    assert printing.clean_text("\x00x\x07y\x1b") == "xy"
    assert printing.clean_text("é") == "é"  # NFC
    assert printing.clean_text("ㅤ⠀z") == "z"
    assert printing.clean_text(None) == ""


def _printable(**changes):
    base = dict(
        language="es",
        texts=printing.LANGUAGES["es"].texts,
        is_draft=False,
        number="FV-2026-000001",
        issue_date="10/03/2026",
        due_date="10/03/2026",
        currency="XAF",
        issuer_name="Emisor SA",
        issuer_lines=("NIF: X",),
        customer_lines=("Cliente",),
        lines=(printing.PrintLine("Línea", "1", "1.000", "", "1.000"),),
        total="1.000",
        notices=(),
        footer="Emisor SA — SA",
        vat_notice=printing.vat_notice("es"),
        document_title="Factura FV-2026-000001",
        metadata_date=datetime.date(2026, 3, 10),
        author="Emisor SA",
        missing_issuer_data=(),
    )
    base.update(changes)
    return printing.PrintableInvoice(**base)


def test_control_characters_never_reach_the_pdf():
    """Aunque un texto llegara sin limpiar (p. ej. datos antiguos), ``clean_text`` lo
    limpia y el dibujo sustituye lo que la fuente no tiene."""
    dirty = "Cliente‮ evil​\x07"
    data = _printable(customer_lines=(printing.clean_text(dirty),))
    text = _text(pdf_layout.render_invoice_pdf(data))
    assert "Cliente evil" in text
    assert "‮" not in text and "​" not in text and "\x07" not in text


def test_long_words_and_texts_wrap():
    long_word = "X" * 255
    data = _printable(
        customer_lines=("C" * 200,),
        lines=(printing.PrintLine(long_word, "1", "1", "", "1"),),
    )
    text = _text(pdf_layout.render_invoice_pdf(data))
    assert text.replace("\n", "").count("X") >= 255
    for line in text.splitlines():
        assert len(line) < 150  # partido en varias líneas
    lines = pdf_layout.wrap(long_word, pdf_layout.FONT, 8.5, 100)
    assert len(lines) > 1 and "".join(lines) == long_word
    for piece in lines:
        assert pdf_layout._width(piece, pdf_layout.FONT, 8.5) <= 100


def test_vat_notice_has_a_single_switch(monkeypatch):
    monkeypatch.setattr(printing, "VAT_NOT_INCLUDED_NOTICE", None)
    assert printing.vat_notice("es") is None
    data = _printable(vat_notice=printing.vat_notice("es"))
    assert "validez fiscal" not in _text(pdf_layout.render_invoice_pdf(data))


# --------------------------------------------------------- varias páginas y coste


@pytest.mark.slow
def test_max_lines_multipage_and_time(api, company_a, scene, admin_a):
    description = ("Descripción larga con acentos y ñ " * 8)[:250]
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln(
                    f"{n:03d} {description}",
                    quantity="12345.6789",
                    price="9999999.9999",
                    discount="12.5",
                )
                for n in range(1, MAX_INVOICE_LINES + 1)
            ],
        )
        invoice = issue(scene, invoice).invoice
        fresh = Invoice.objects.prefetch_related("lines").get(pk=invoice.pk)
        start = time.perf_counter()
        content = printing.invoice_pdf(fresh, user=admin_a).content
        elapsed = time.perf_counter() - start
    # Medido en local: ~1 s con 200 líneas largas. Tope holgado (prueba no exclusiva).
    assert elapsed < 15, elapsed
    pages = _pages(content)
    assert pages > 3
    text = _text(content)
    flat = re.sub(r"\s+", " ", text)
    assert f"Página 1 de {pages}" in flat and f"Página {pages} de {pages}" in flat
    # Cabecera de la tabla y marca sin IVA en cada página; todas las líneas presentes.
    reader = PdfReader(io.BytesIO(content))
    for page in reader.pages:
        page_text = re.sub(r"\s+", " ", page.extract_text())
        assert "Descripción" in page_text and "Importe" in page_text
        assert "Documento sin validez fiscal" in page_text
    for n in (1, 100, MAX_INVOICE_LINES):
        assert f"{n:03d} Descripción" in flat
    assert "(continuación)" in flat
    assert "Total sin IVA (FCFA)" in flat
    response = api(admin_a).get(_pdf_url(invoice))
    assert response.status_code == 200 and response.content == content


# ------------------------------------------------------------------ formato


def test_number_formatting():
    assert printing.localize_number("1234567", "es") == "1.234.567"
    assert printing.localize_number("-1234567.50", "es") == "-1.234.567,50"
    assert printing.localize_number("1234567", "fr") == f"1{NNBSP}234{NNBSP}567"
    assert printing.localize_number("123", "es") == "123"
    assert printing.money_text(D("3501"), "XAF", "es") == "3.501"
    assert printing.money_text(D("1234.5"), "EUR", "fr") == f"1{NNBSP}234,50"
    assert printing.number_text(D("2.5000"), "es") == "2,5"
    assert printing.number_text(D("1E+3"), "es") == "1.000"
    assert isinstance(printing.money_text(Decimal("0"), "XAF", "es"), str)


def test_filenames(issued, a_draft):
    assert printing.pdf_filename(issued) == "FV-2026-000001.pdf"
    assert printing.pdf_filename(a_draft) == f"borrador-{a_draft.pk}.pdf"


# ------------------------------------------- correcciones tras las revisiones


def test_vat_notice_cites_number_and_date_and_total_label(api, issued, admin_a):
    text = _flat(api(admin_a).get(_pdf_url(issued)).content)
    assert (
        "Documento sin validez fiscal: no incluye IVA "
        "(Orden Ministerial núm. 04/2025, de 5 de septiembre)" in text
    )
    assert "Total sin IVA (FCFA) 3.501" in text
    assert printing.total_label("fr", "XAF") == "Total sin IVA / Total HT (FCFA)"
    assert printing.total_label("es", "EUR") == "Total sin IVA (EUR)"
    assert (
        "Orden Ministerial n° 04/2025 du 5 septembre 2025"
        in (printing.VAT_NOT_INCLUDED_NOTICE["fr"])
    )


def test_total_label_follows_the_vat_switch(monkeypatch):
    monkeypatch.setattr(printing, "VAT_NOT_INCLUDED_NOTICE", None)
    assert printing.total_label("es", "XAF") == "Total (FCFA)"
    text = _flat(pdf_layout.render_invoice_pdf(_printable(vat_notice=None)))
    assert "Total (FCFA) 1.000" in text and "sin IVA" not in text


def test_viewer_copy_mark_on_every_page(api, company_a, scene, admin_a, viewer_a):
    with company_context(company_a):
        invoice = issue(scene, draft(scene, [ln(f"Línea {n}") for n in range(60)])).invoice
    viewer = api(viewer_a).get(_pdf_url(invoice)).content
    admin = api(admin_a).get(_pdf_url(invoice)).content
    reader = PdfReader(io.BytesIO(viewer))
    assert len(reader.pages) > 1
    for page in reader.pages:
        assert "Copia de consulta — no válida para el cliente" in re.sub(
            r"\s+", " ", page.extract_text()
        )
    assert "Copia de consulta" not in _flat(admin)
    assert printing.LANGUAGES["fr"].texts["viewer_copy"] == (
        "Copie de consultation — non valable pour le client"
    )


def test_viewer_copy_in_french(api, company_a, scene, viewer_a):
    with company_context(company_a):
        invoice = draft(scene, language="fr")
    text = _flat(api(viewer_a).get(_pdf_url(invoice)).content)
    assert "Copie de consultation — non valable pour le client" in text


def test_missing_data_notice_only_on_draft(api, company_a, scene, admin_a):
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_form="", share_capital=None)
        issued_invoice = issue(scene, draft(scene)).invoice
        preview = draft(scene)
    issued_response = api(admin_a).get(_pdf_url(issued_invoice))
    preview_response = api(admin_a).get(_pdf_url(preview))
    for response in (issued_response, preview_response):
        assert response["X-Issuer-Data-Missing"] == "legal_form,share_capital"
    assert "Faltan datos" not in _flat(issued_response.content)
    assert "Faltan datos del emisor: forma jurídica, capital social." in _flat(
        preview_response.content
    )


@pytest.mark.parametrize(
    ("legal_form", "expected"),
    [
        ("", None),
        ("  ", None),
        ("SA", True),
        ("S.A.R.L.", True),
        ("Sociedad Limitada", True),
        ("Forma rara", True),
        ("Empresario individual", False),
        ("ENTREPRISE INDIVIDUELLE", False),
        ("Persona física", False),
        ("G.I.E.", False),
        ("Asociación cultural", False),
        ("Sucursal de sociedad extranjera", False),
    ],
)
def test_is_company_legal_form(legal_form, expected):
    assert printing.is_company_legal_form(legal_form) is expected


def _issuer(**changes):
    base = {
        "legal_name": "E SA",
        "tax_id": "N1",
        "street_address": "Calle 1",
        "city": "Malabo",
        "country": "GQ",
        "legal_form": "SA",
        "share_capital": D("1000000"),
        "trade_register_number": "R1",
        "trade_register_place": "Malabo",
        "region": "",
    }
    base.update(changes)
    return base


def test_missing_issuer_data_rules():
    assert printing.missing_issuer_data(_issuer()) == ()
    # Capital: vacío o 0 en una sociedad (o forma desconocida); no en una no-sociedad.
    assert printing.missing_issuer_data(_issuer(share_capital=None)) == ("share_capital",)
    assert printing.missing_issuer_data(_issuer(share_capital=D("0"))) == ("share_capital",)
    assert printing.missing_issuer_data(_issuer(legal_form="", share_capital=None)) == (
        "legal_form",
        "share_capital",
    )
    for form in ("Empresario individual", "GIE"):
        assert printing.missing_issuer_data(_issuer(legal_form=form, share_capital=None)) == ()
        assert printing.missing_issuer_data(_issuer(legal_form=form, share_capital=D("0"))) == ()
    # País: vacío, o sin perfil fiscal (el valor por defecto no cuenta).
    assert printing.missing_issuer_data(_issuer(country="")) == ("country",)
    assert printing.missing_issuer_data(_issuer(), has_profile=False) == ("country",)


def test_non_company_issuer_has_no_capital_warning(api, company_a, scene, admin_a):
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a, legal_form="Empresario individual", share_capital=None
        )
        invoice = draft(scene)
    response = api(admin_a).get(_pdf_url(invoice))
    assert "X-Issuer-Data-Missing" not in response
    text = _flat(response.content)
    assert "Faltan datos" not in text and "Capital social" not in text


def test_draft_without_profile_warns_country(company_b, admin_b):
    from apps.accounting import services as accounting

    with company_context(company_b):
        account = accounting.create_account(code="701", name="Ventas", user=admin_b)
        customer = party_services.create_party(
            user=admin_b, name="Cliente B", kind="individual", is_customer=True
        )
        invoice = services.create_draft(
            user=admin_b, customer=customer, lines=[ln(account=account)]
        )
        content = printing.invoice_pdf(invoice, user=admin_b).content
    assert "ciudad, país, forma jurídica" in _flat(content)


def test_share_capital_uses_company_base_currency(company_a, scene, monkeypatch):
    """El capital se formatea y etiqueta con la moneda base de la empresa, aunque la
    factura tuviera otra moneda (hoy no puede: solo XAF)."""
    with company_context(company_a):
        invoice = Invoice.objects.prefetch_related("lines").get(pk=draft(scene).pk)
    invoice.currency = "EUR"  # solo en memoria
    with company_context(company_a):
        data = printing.printable_invoice(invoice, show_customer_street=True)
    assert "Capital social: 10.000.000 FCFA" in " ".join(data.issuer_lines)
    assert data.currency == "EUR"


def test_numbers_are_never_split():
    """Cantidad, precio e importe al máximo de cifras: cada número en una sola línea."""
    big = printing.PrintLine(
        "Máximo",
        printing.number_text(D("99999999999999.9999"), "es"),
        printing.number_text(D("9999999999999999.9999"), "es"),
        printing.number_text(D("100"), "es"),
        printing.money_text(D("999999999999999999"), "XAF", "es"),
    )
    data = _printable(
        lines=(big,) * 3, total=printing.money_text(D("999999999999999999"), "XAF", "es")
    )
    text = _text(pdf_layout.render_invoice_pdf(data))
    for value in (big.quantity, big.unit_price, big.amount):
        assert value in text, value
    assert f"Total sin IVA (FCFA) {big.amount}" in re.sub(r"\s+", " ", text)
    widths, size = pdf_layout._column_widths(data.lines)
    assert size >= pdf_layout.MIN_NUMBER_SIZE
    assert abs(sum(widths.values()) - pdf_layout.CONTENT_WIDTH) < 0.01
    # En francés (espacio fino) tampoco.
    fr = printing.PrintLine(
        "x",
        *(
            printing.localize_number(v.replace(".", "").replace(",", "."), "fr")
            for v in (big.quantity, big.unit_price, big.discount, big.amount)
        ),
    )
    text = _text(
        pdf_layout.render_invoice_pdf(
            _printable(language="fr", texts=printing.LANGUAGES["fr"].texts, lines=(fr,))
        )
    )
    assert fr.unit_price in text


def test_numeric_cell_shrinks_instead_of_wrapping():
    layout = pdf_layout._Layout(
        _printable(), pdf_layout._NumberedCanvas(io.BytesIO(), page_label="p")
    )
    cell = layout.cell("quantity", "1.234.567.890,1234", 40)
    assert len(cell) == 1 and cell.size < pdf_layout.TABLE_SIZE
    assert pdf_layout._width(cell[0], pdf_layout.FONT, cell.size) <= 40 - 2 * pdf_layout.CELL_PAD
    assert len(layout.cell("description", "palabra " * 30, 100)) > 1


def test_huge_header_flows_to_next_page_without_loss():
    data = _printable(
        issuer_name="W" * 200,
        issuer_lines=tuple("W" * 255 for _ in range(4)),
        customer_lines=tuple("M" * 255 for _ in range(4)),
    )
    content = pdf_layout.render_invoice_pdf(data)
    compact = re.sub(r"\s+", "", _text(content))
    assert compact.count("W") >= 200 + 4 * 255 and compact.count("M") >= 4 * 255
    assert _pages(content) >= 2
    lowest = []

    class Spy(pdf_layout._Layout):
        def text_lines(self, *args, **kwargs):
            super().text_lines(*args, **kwargs)
            lowest.append(self.y - self.bottom)

    canvas = pdf_layout._NumberedCanvas(io.BytesIO(), page_label="p")
    Spy(data, canvas).render()
    assert min(lowest) >= 0


def test_disallowed_methods_return_405(api, issued, admin_a, viewer_a):
    for user in (admin_a, viewer_a):
        client = api(user)
        for method in ("post", "put", "patch", "delete"):
            response = getattr(client, method)(_pdf_url(issued), {}, format="json")
            assert response.status_code == 405, (method, response.status_code)
            assert response["Content-Type"].startswith("application/json")
    # El resto del ViewSet no cambia: PUT en el detalle sigue siendo 403.
    assert api(admin_a).put(f"{INVOICES}{issued.pk}/", {}, format="json").status_code == 403


def test_disallowed_method_without_session_is_401(issued, company_a):
    from rest_framework.test import APIClient

    response = APIClient().post(_pdf_url(issued), {}, HTTP_HOST=company_host(company_a))
    assert response.status_code == 401


@pytest.mark.slow
def test_max_lines_without_spaces_time(company_a, scene, admin_a):
    """Caso de mayor coste: 200 líneas de 255 caracteres sin espacios (cada una se parte
    por caracteres). Medido en local: ~0,5 s. Tope holgado (no exclusiva)."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln("W" * 255, quantity="12345.6789", price="9999999.9999", discount="12.5")
                for _ in range(MAX_INVOICE_LINES)
            ],
        )
        fresh = Invoice.objects.prefetch_related("lines").get(pk=invoice.pk)
        start = time.perf_counter()
        content = printing.invoice_pdf(fresh, user=admin_a).content
        elapsed = time.perf_counter() - start
    assert elapsed < 15, elapsed
    assert re.sub(r"\s+", "", _text(content)).count("W") >= 255 * MAX_INVOICE_LINES
