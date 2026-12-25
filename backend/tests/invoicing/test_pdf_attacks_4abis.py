"""Pruebas de ataque del PDF de la factura de venta (función 4a-bis, parte 1): el lector
no descubre datos que no puede ver (calle del cliente, D-079) ni por el PDF, ni por la
cabecera ``X-Customer-Data-Missing``, ni por los metadatos o el tamaño del documento; y
textos largos en las facturas bilingües (P33) sin recortes ni solapes con el pie."""

import io
import re

import pytest
from pypdf import PdfReader

from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import Invoice
from apps.parties import services as party_services

from .helpers import DAY, issue, ln

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
HEADER = "X-Customer-Data-Missing"
STREET = "Calle Secreta del Cliente 42"


def _text(content: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)


def _flat(content: bytes) -> str:
    return re.sub(r"[\s  ]+", " ", _text(content))


def _pages(content: bytes) -> list[str]:
    return [re.sub(r"[\s  ]+", " ", p.extract_text()) for p in PdfReader(io.BytesIO(content)).pages]


def _draft(scene, customer, language="es", lines=None):
    return services.create_draft(
        user=scene.admin,
        customer=customer,
        lines=lines or [ln("Consultoría", quantity="2", price="1500")],
        issue_date=DAY,
        language=language,
    )


def _customer(admin, name, **fields):
    return party_services.create_party(
        user=admin, name=name, kind="company", is_customer=True, **fields
    )


# ------------------------------------------------------------- el lector no descubre


@pytest.mark.parametrize("language", ["es", "fr", "en"])
@pytest.mark.parametrize("issued", [False, True])
def test_viewer_copy_is_identical_whether_or_not_the_customer_has_a_street(
    scene, company_a, admin_a, viewer_a, client_for, language, issued
):
    """Dos clientes iguales salvo la calle (y sin NIF): la copia del lector es el mismo
    texto, con la misma cabecera y el mismo número de páginas."""
    with company_context(company_a):
        with_street = _customer(admin_a, "Sociedad Gemela", address=STREET)
        without = _customer(admin_a, "Sociedad Gemela")
        invoices = [_draft(scene, c, language) for c in (with_street, without)]
        if issued:
            invoices = [issue(scene, i).invoice for i in invoices]
    viewer = client_for(viewer_a, company_a)
    responses = [viewer.get(f"{INVOICES}{i.pk}/pdf/") for i in invoices]
    assert [r.status_code for r in responses] == [200, 200]
    assert [r[HEADER] for r in responses] == ["tax_id", "tax_id"]
    texts = [_flat(r.content) for r in responses]
    if issued:  # solo cambia el número de factura
        texts = [t.replace(i.number, "<N>") for t, i in zip(texts, invoices, strict=True)]
    assert texts[0] == texts[1]
    assert "Secreta" not in texts[0]
    assert len(PdfReader(io.BytesIO(responses[0].content)).pages) == len(
        PdfReader(io.BytesIO(responses[1].content)).pages
    )
    # El administrador sí ve la diferencia (control positivo).
    admin = client_for(admin_a, company_a)
    full = [admin.get(f"{INVOICES}{i.pk}/pdf/") for i in invoices]
    assert [r[HEADER] for r in full] == ["tax_id", "tax_id,address"]
    assert STREET in _flat(full[0].content)


def test_viewer_head_request_and_metadata_do_not_reveal_the_street(
    scene, company_a, admin_a, viewer_a, client_for
):
    with company_context(company_a):
        customer = _customer(admin_a, "Sociedad Metadatos", address=STREET, tax_id="T-1")
        invoice = issue(scene, _draft(scene, customer, "fr")).invoice
    viewer = client_for(viewer_a, company_a)
    head = viewer.head(f"{INVOICES}{invoice.pk}/pdf/")
    assert head.status_code == 200 and HEADER not in head
    response = viewer.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert HEADER not in response
    meta = PdfReader(io.BytesIO(response.content)).metadata
    assert all("Secreta" not in str(v) for v in meta.values())
    assert "Secreta" not in _flat(response.content)
    assert b"Secreta" not in response.content
    # Ni en el nombre del archivo ni en otras cabeceras.
    assert all("Secreta" not in str(v) for _, v in response.items())


def test_viewer_json_detail_hides_the_street_too(scene, company_a, admin_a, viewer_a, client_for):
    with company_context(company_a):
        customer = _customer(admin_a, "Sociedad Json", address=STREET)
        invoice = issue(scene, _draft(scene, customer)).invoice
    body = client_for(viewer_a, company_a).get(f"{INVOICES}{invoice.pk}/").content.decode()
    assert "Secreta" not in body


def test_viewer_cannot_force_the_full_copy_with_parameters(
    scene, company_a, admin_a, viewer_a, client_for
):
    with company_context(company_a):
        customer = _customer(admin_a, "Sociedad Parametros", address=STREET)
        invoice = _draft(scene, customer)
    viewer = client_for(viewer_a, company_a)
    for query in ("?full=1", "?viewer_copy=false", "?show_customer_street=true", "?role=admin"):
        response = viewer.get(f"{INVOICES}{invoice.pk}/pdf/{query}")
        assert response.status_code in (200, 400), query
        if response.status_code == 200:
            assert "Secreta" not in _flat(response.content)
            assert response[HEADER] == "tax_id"


def test_individual_without_id_is_final_consumer_for_viewer_without_header(
    scene, company_a, admin_a, viewer_a, client_for
):
    with company_context(company_a):
        person = party_services.create_party(
            user=admin_a, name="Juan Sin Dni", kind="individual", is_customer=True, address=STREET
        )
        invoice = issue(scene, _draft(scene, person, "en")).invoice
    response = client_for(viewer_a, company_a).get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200 and HEADER not in response
    text = _flat(response.content)
    assert "Consumidor final / Final consumer" in text and "Secreta" not in text


def test_other_company_viewer_gets_404_without_headers(
    scene, company_a, admin_a, admin_b, company_b, client_for
):
    with company_context(company_a):
        customer = _customer(admin_a, "Sociedad Sin Nif A")
        invoice = _draft(scene, customer)
    response = client_for(admin_b, company_b).get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 404
    assert HEADER not in response and "X-Issuer-Data-Missing" not in response


# ------------------------------------------------------------- textos largos bilingües


WORDS = "Mantenimiento preventivo y correctivo de equipos electrógenos industriales "


@pytest.mark.slow
@pytest.mark.parametrize("language", ["fr", "en"])
def test_bilingual_invoice_with_long_texts_keeps_every_word_and_page_label(
    scene, company_a, admin_a, language
):
    """Todos los textos al máximo en una factura bilingüe de muchas líneas: ningún
    recorte («…»), cada descripción completa, etiqueta bilingüe de página en cada una,
    cabecera de continuación y total en la última."""
    long = WORDS * 5
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name=long[:200].strip(),
            street_address=long[:255].strip(),
            city=long[:100].strip(),
            region=long[:100].strip(),
            legal_form=long[:100].strip(),
            trade_register_place=long[:100].strip(),
        )
        party_services.edit_party(
            scene.customer,
            user=admin_a,
            name=long[:200].strip(),
            address=long[:255].strip(),
            city=long[:100].strip(),
        )
        lines = [ln(f"L{n:02d} " + long[: 255 - 4].strip(), price=str(n)) for n in range(1, 41)]
        invoice = issue(scene, _draft(scene, scene.customer, language, lines)).invoice
        content = printing.invoice_pdf(
            Invoice.objects.prefetch_related("lines").get(pk=invoice.pk), user=admin_a
        ).content
    pages = _pages(content)
    assert len(pages) > 1
    page_word = {"fr": ("Page", "sur"), "en": ("Page", "of")}[language]
    for n, text in enumerate(pages, start=1):
        label = f"Página {n} de {len(pages)} / {page_word[0]} {n} {page_word[1]} {len(pages)}"
        assert label in text, (n, text[-200:])
    flat = " ".join(pages)
    # El pie se recorta con «…» a propósito (pdf_layout: como mucho unas líneas); las
    # menciones completas van en la cabecera de la primera página, que no se recorta.
    assert long[:255].strip() in pages[0]  # domicilio social completo (y calle del cliente)
    assert long[:200].strip() in pages[0]
    # Cada página identifica la factura: el número no puede perderse en el recorte de la
    # cabecera de continuación aunque la razón social sea larga.
    for n, text in enumerate(pages[1:], start=2):
        assert invoice.number in text, n
    # Cada descripción sale completa (partida en varias filas, sin perder palabras).
    for n in range(1, 41):
        assert f"L{n:02d} " + long[: 255 - 4].strip() in flat, n
    total = sum(range(1, 41))
    assert re.search(rf"\(FCFA\) {total}\b", pages[-1]) or f"{total}" in pages[-1]


@pytest.mark.parametrize("language", ["fr", "en"])
def test_bilingual_header_with_long_texts_stays_above_footer(scene, company_a, admin_a, language):
    long = WORDS * 5
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name=long[:200].strip(),
            street_address=long[:255].strip(),
            city=long[:100].strip(),
            region=long[:100].strip(),
            legal_form=long[:100].strip(),
            trade_register_number="GQ-MAL-2020-B-" + "9" * 36,
            trade_register_place=long[:100].strip(),
        )
        party_services.edit_party(
            scene.customer, user=admin_a, name=long[:200].strip(), address=long[:255].strip()
        )
        invoice = issue(scene, _draft(scene, scene.customer, language)).invoice
        data = printing.printable_invoice(
            Invoice.objects.prefetch_related("lines").get(pk=invoice.pk),
            show_customer_street=True,
        )
    canvas = pdf_layout._NumberedCanvas(io.BytesIO(), page_label=data.texts["page"])
    layout = pdf_layout._Layout(data, canvas)
    layout.start_page(first=True)
    assert layout.y >= layout.bottom, (layout.y, layout.bottom)
