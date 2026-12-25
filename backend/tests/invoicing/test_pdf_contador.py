"""PDF de las facturas de venta según las respuestas del contador local (15-12-2026):
idioma español y bilingüe (P33), datos obligatorios (P20, P21, P23), cliente
particular sin NIF («Consumidor final»), datos ausentes que no rompen el PDF, huecos
preparados (fecha de entrega P30, conversión a FCFA P32, menciones legales P38) y
aislamiento entre empresas del endpoint en todos los idiomas."""

import datetime
import io
import re

import pytest
from pypdf import PdfReader

from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import Invoice, InvoiceLanguage
from apps.parties import services as party_services

from .helpers import DAY, issue, ln

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
NNBSP = " "


def _text(content: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)


def _flat(content: bytes) -> str:
    return re.sub(r"[\s  ]+", " ", _text(content))


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def draft(scene, lines=None, customer=None, **extra):
    return services.create_draft(
        user=scene.admin,
        customer=customer or scene.customer,
        lines=[ln()] if lines is None else lines,
        **{"issue_date": DAY, **extra},
    )


def _issued(scene, company, language="es", lines=None, customer=None):
    with company_context(company):
        invoice = draft(
            scene,
            lines or [ln("Consultoría", quantity="2", price="1500")],
            customer=customer,
            language=language,
        )
        return issue(scene, invoice).invoice


# ------------------------------------------------------------------- idioma (P33)

# Etiquetas que deben ir en los dos idiomas, español primero.
BILINGUAL_LABELS = {
    "fr": (
        "FACTURA / FACTURE",
        "Serie / Série",
        "Número / Numéro",
        "Fecha de expedición / Date d’émission",
        "Vencimiento / Échéance",
        "Moneda / Devise",
        "Cliente / Client",
        "Descripción / Désignation",
        "Precio unitario / Prix unitaire",
        "Importe / Montant",
        "Total sin IVA / Total HT (FCFA)",
        "Domicilio social / Siège social",
        "Página 1 de 1 / Page 1 sur 1",
    ),
    "en": (
        "FACTURA / INVOICE",
        "Serie / Series",
        "Número / Number",
        "Fecha de expedición / Issue date",
        "Vencimiento / Due date",
        "Moneda / Currency",
        "Cliente / Customer",
        "Descripción / Description",
        "Precio unitario / Unit price",
        "Importe / Amount",
        "Total sin IVA / Total excluding VAT (FCFA)",
        "Domicilio social / Registered office",
        "Página 1 de 1 / Page 1 of 1",
    ),
}


def test_spanish_invoice_is_only_in_spanish(api, scene, company_a):
    invoice = _issued(scene, company_a, "es")
    text = _flat(api.get(f"{INVOICES}{invoice.pk}/pdf/").content)
    assert "FACTURA" in text and "Fecha de expedición" in text
    for foreign in ("FACTURE", "INVOICE", "Échéance", "Due date", " / "):
        assert foreign not in text, foreign
    meta = PdfReader(io.BytesIO(api.get(f"{INVOICES}{invoice.pk}/pdf/").content)).metadata
    assert meta["/Title"] == f"Factura {invoice.number}"


@pytest.mark.parametrize("language", ["fr", "en"])
def test_bilingual_invoice_labels_spanish_first(api, scene, company_a, language):
    invoice = _issued(scene, company_a, language)
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    text = _flat(response.content)
    for label in BILINGUAL_LABELS[language]:
        assert label in text, label
    # Una etiqueta igual en los dos idiomas no se repite.
    assert "NIF / NIF" not in text and "RCCM / RCCM" not in text
    assert "Total / Total" not in text
    # Marca sin IVA en los dos idiomas, la española primero.
    es_notice = printing.VAT_NOT_INCLUDED_NOTICE[InvoiceLanguage.ES]
    other = printing.VAT_NOT_INCLUDED_NOTICE[language]
    assert es_notice in text and other in text
    assert text.index(es_notice) < text.index(other)
    # Formato numérico español (lengua fiscal), sin espacio fino francés.
    assert "3.000" in text and NNBSP not in _text(response.content)
    meta = PdfReader(io.BytesIO(response.content)).metadata
    word = {"fr": "Facture", "en": "Invoice"}[language]
    assert meta["/Title"] == f"Factura / {word} {invoice.number}"


@pytest.mark.parametrize("language", ["fr", "en"])
def test_bilingual_draft_marks(api, scene, company_a, viewer_a, client_for, language):
    with company_context(company_a):
        invoice = draft(scene, language=language)
    text = _flat(api.get(f"{INVOICES}{invoice.pk}/pdf/").content)
    es = printing.LANGUAGES["es"].texts
    other = printing.LANGUAGES[language].texts
    assert f"{es['draft_mark']} / {other['draft_mark']}" in text
    assert f"{es['draft_number']} / {other['draft_number']}" in text
    viewer = _flat(client_for(viewer_a, company_a).get(f"{INVOICES}{invoice.pk}/pdf/").content)
    assert f"{es['viewer_copy']} / {other['viewer_copy']}" in viewer
    # Las etiquetas largas se parten, no se recortan.
    assert "…" not in text


def test_document_languages_catalog():
    """Todo idioma de factura se imprime en español primero; los catálogos tienen
    todas las claves; ``bilingual`` no repite textos iguales."""
    assert set(printing.DOCUMENT_LANGUAGES) == set(InvoiceLanguage.values)
    for language, langs in printing.DOCUMENT_LANGUAGES.items():
        assert langs[0] == InvoiceLanguage.ES, language
        assert printing.primary_language(language) == "es"
        assert all(lang in printing.LANGUAGES for lang in langs)
        texts = printing.document_texts(language)
        assert set(texts) == set(printing.TEXT_KEYS)
    assert printing.document_texts("es") == printing.LANGUAGES["es"].texts
    assert printing.bilingual(["NIF", "NIF"]) == "NIF"
    assert printing.bilingual(["Factura", "Facture"]) == "Factura / Facture"
    # Los huecos de formato se conservan en cada idioma.
    assert printing.document_texts("fr")["page"].format(n=2, total=3) == (
        "Página 2 de 3 / Page 2 sur 3"
    )


def test_api_language_contract_unchanged(api, scene):
    """El parámetro ``language`` de la API sigue admitiendo es, fr y en (compatible)."""
    for language in ("es", "fr", "en"):
        response = api.post(
            INVOICES,
            {"customer": scene.customer.pk, "lines": [], "language": language},
            format="json",
        )
        assert response.status_code == 201 and response.data["language"] == language
    for bad in ("es-fr", "es-en", "es/fr"):
        response = api.post(
            INVOICES, {"customer": scene.customer.pk, "lines": [], "language": bad}, format="json"
        )
        assert response.status_code == 400, bad


# ------------------------------------------------ datos obligatorios (P20, P21, P23)


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_mandatory_data_present(api, scene, company_a, language):
    invoice = _issued(
        scene,
        company_a,
        language,
        lines=[ln("Consultoría técnica", quantity="3", price="12500")],
    )
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    assert "X-Issuer-Data-Missing" not in response
    assert "X-Customer-Data-Missing" not in response
    text = _flat(response.content)
    # Título, serie y número, fecha de emisión.
    assert "FACTURA" in text
    assert invoice.number == "FV-2026-000001"
    assert "FV-2026 " in text and "FV-2026-000001" in text
    assert "10/03/2026" in text
    # Emisor: nombre, dirección, NIF, RCCM y capital social.
    assert "Empresa Emisora SA" in text
    assert "Calle Independencia 1, Malabo, Bioko Norte, Guinea Ecuatorial" in text
    assert re.search(r"NIF( / Tax ID \(NIF\))?: NIF123", text)
    assert "RCCM GQ-MAL-2020-B-1" in text
    assert "10.000.000 FCFA" in text
    # Comprador: nombre, dirección y NIF.
    assert "Cliente Uno SL" in text and "Avenida 3" in text
    assert re.search(r"NIF( / Tax ID \(NIF\))?: C-001", text)
    # Detalle, precio unitario y total en FCFA. El tipo y la cuota de IVA llegan con la
    # función 7 (hoy, marca «sin validez fiscal»).
    assert "Consultoría técnica" in text and "12.500" in text
    assert re.search(r"\(FCFA\) 37\.500", text)


def test_individual_customer_without_id_is_final_consumer(api, scene, company_a, admin_a):
    with company_context(company_a):
        person = party_services.create_party(
            user=admin_a, name="Juan Particular", kind="individual", is_customer=True
        )
    for language, mention in (
        ("es", "Consumidor final"),
        ("fr", "Consumidor final / Consommateur final"),
        ("en", "Consumidor final / Final consumer"),
    ):
        with company_context(company_a):
            invoice = draft(scene, customer=person, language=language)
        response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
        assert response.status_code == 200
        assert "X-Customer-Data-Missing" not in response
        text = _flat(response.content)
        assert "Juan Particular" in text and mention in text
        assert "Faltan datos del cliente" not in text


def test_individual_customer_with_identity_document(api, scene, company_a, admin_a):
    with company_context(company_a):
        person = party_services.create_party(
            user=admin_a,
            name="Ana Pasaporte",
            kind="individual",
            is_customer=True,
            tax_id="P1234567",
        )
        invoice = issue(scene, draft(scene, customer=person)).invoice
    text = _flat(api.get(f"{INVOICES}{invoice.pk}/pdf/").content)
    assert "NIF o documento de identidad: P1234567" in text
    assert "Consumidor final" not in text


# ----------------------------------------------- datos ausentes: el PDF sale igual


@pytest.fixture
def bare_company_customer(company_a, admin_a):
    with company_context(company_a):
        return party_services.create_party(
            user=admin_a, name="Sociedad Sin Datos", kind="company", is_customer=True
        )


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_missing_customer_data_draft(api, scene, company_a, bare_company_customer, language):
    with company_context(company_a):
        invoice = draft(scene, customer=bare_company_customer, language=language)
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    assert response["X-Customer-Data-Missing"] == "tax_id,address"
    text = _flat(response.content)
    assert "Sociedad Sin Datos" in text
    assert "Faltan datos del cliente: NIF, dirección." in text
    if language == "fr":
        assert "Données du client manquantes : NIF, adresse." in text


def test_viewer_copy_does_not_reveal_whether_customer_has_address(
    scene, company_a, bare_company_customer, viewer_a, client_for
):
    """La copia del lector no lleva la calle del cliente (D-079): ni la cabecera ni el
    aviso dicen si existe."""
    with company_context(company_a):
        invoice = draft(scene, customer=bare_company_customer)
    response = client_for(viewer_a, company_a).get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    assert response["X-Customer-Data-Missing"] == "tax_id"
    assert "dirección" not in _flat(response.content).split("Faltan datos del cliente")[-1][:40]


def test_missing_customer_data_issued_header_only(api, scene, company_a, bare_company_customer):
    """Como con el emisor: en la emitida solo la cabecera, sin instrucciones internas."""
    invoice = _issued(scene, company_a, customer=bare_company_customer)
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    assert response["X-Customer-Data-Missing"] == "tax_id,address"
    text = _flat(response.content)
    assert "Faltan datos" not in text and "Sociedad Sin Datos" in text


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_everything_missing_still_renders(
    api, scene, company_a, admin_a, bare_company_customer, language
):
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name="",
            street_address="",
            city="",
            legal_form="",
            share_capital=None,
            trade_register_number="",
            trade_register_place="",
        )
        invoice = draft(scene, customer=bare_company_customer, language=language, issue_date=None)
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200 and response.content.startswith(b"%PDF-")
    assert response["X-Issuer-Data-Missing"].startswith("legal_name,")
    assert response["X-Customer-Data-Missing"] == "tax_id,address"
    text = _flat(response.content)
    assert "Faltan datos del emisor" in text and "Faltan datos del cliente" in text


def test_missing_customer_data_rules():
    full = {"kind": "company", "tax_id": "X", "address": "Calle"}
    assert printing.missing_customer_data(full) == ()
    assert printing.missing_customer_data({**full, "tax_id": " "}) == ("tax_id",)
    assert printing.missing_customer_data({**full, "address": ""}) == ("address",)
    # Tipo vacío (datos antiguos): como persona jurídica.
    assert printing.missing_customer_data({**full, "kind": "", "tax_id": ""}) == ("tax_id",)
    # Particular: se admite «Consumidor final» (P23).
    assert printing.missing_customer_data({"kind": "individual", "tax_id": "", "address": ""}) == ()


# ------------------------------------------------------------ huecos preparados


def test_delivery_date_is_printed_when_the_model_has_it(scene, company_a, admin_a):
    """P30: si la factura tiene fecha de entrega, sale (ver también test_delivery_date)."""
    with company_context(company_a):
        invoice = Invoice.objects.prefetch_related("lines").get(pk=draft(scene, language="fr").pk)
        assert printing.printable_invoice(invoice, show_customer_street=True).delivery_date == ""
        invoice.delivery_date = datetime.date(2026, 3, 5)  # solo en memoria
        data = printing.printable_invoice(invoice, show_customer_street=True)
    assert data.delivery_date == "05/03/2026"
    text = _flat(pdf_layout.render_invoice_pdf(data))
    assert "Fecha de entrega / Date de livraison 05/03/2026" in text


def test_conversion_and_legal_mention_slots(scene, company_a):
    """P32 y P38: hoy vacíos (solo XAF; artículo de exención POR VERIFICAR); el dibujo
    los imprime bajo el total cuando existan."""
    with company_context(company_a):
        invoice = Invoice.objects.prefetch_related("lines").get(pk=draft(scene).pk)
        data = printing.printable_invoice(invoice, show_customer_street=True)
    assert data.conversion_lines == () and data.legal_mentions == ()
    filled = printing.PrintableInvoice(
        **{
            **data.__dict__,
            "conversion_lines": (
                "Equivalente en FCFA: 655.957 · Tipo de cambio aplicado: 655,957",
            ),
            "legal_mentions": ("Mención legal de prueba",),
        }
    )
    text = _flat(pdf_layout.render_invoice_pdf(filled))
    total_at = text.index("Total sin IVA (FCFA)")
    assert text.index("Equivalente en FCFA: 655.957") > total_at
    assert text.index("Mención legal de prueba") > total_at


def test_series_from_number():
    assert printing.invoice_series("FV-2026-000001") == "FV-2026"
    assert printing.invoice_series("FV-2026-1000000") == "FV-2026"
    assert printing.invoice_series(None) == ""
    assert printing.invoice_series("") == ""


def test_currency_print_name():
    assert printing.currency_text("XAF") == "FCFA"
    assert printing.currency_text("EUR") == "EUR"


# ------------------------------------------------------------ aislamiento


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_other_company_invoice_not_reachable(
    api, client_for, scene, scene_b, company_a, company_b, admin_a, admin_b, language
):
    with company_context(company_b):
        party_services.edit_party(scene_b.customer, user=admin_b, name="Cliente Secreto B")
        services.update_fiscal_profile(user=admin_b, legal_name="Emisora Secreta B")
        foreign = issue(scene_b, draft(scene_b, language=language)).invoice
    own = _issued(scene, company_a, language)
    response = api.get(f"{INVOICES}{foreign.pk}/pdf/")
    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")
    assert "X-Issuer-Data-Missing" not in response and "X-Customer-Data-Missing" not in response
    assert b"Secreto" not in response.content and b"Secreta" not in response.content
    # Su propia factura, sí; sin datos de B.
    text = _flat(api.get(f"{INVOICES}{own.pk}/pdf/").content)
    assert "Secret" not in text
    # B ve la suya.
    other = client_for(admin_b, company_b).get(f"{INVOICES}{foreign.pk}/pdf/")
    assert other.status_code == 200 and "Cliente Secreto B" in _flat(other.content)
