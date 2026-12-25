"""Pruebas adversariales de la paginación del PDF de facturas de venta: cortes exactos
en el límite de la página, total solo en la última página, cabecera de la tabla y
marcas repetidas, «Página N de M» correcto en cada página, ningún texto por debajo del
pie, aviso de datos que faltan solo en la primera página."""

import datetime
import io
import re

import pytest
from pypdf import PdfReader

from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing
from apps.invoicing.models import Invoice

from .helpers import draft, issue, ln

pytestmark = pytest.mark.django_db(transaction=False)


def _pages(content: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(content))
    return [re.sub(r"[\s  ]+", " ", p.extract_text()) for p in reader.pages]


def _data(n_lines, *, language="es", is_draft=False, notices=(), description="Línea"):
    t = printing.LANGUAGES[language].texts
    return printing.PrintableInvoice(
        language=language,
        texts=t,
        is_draft=is_draft,
        number=t["draft_number"] if is_draft else "FV-2026-000009",
        issue_date="10/03/2026",
        due_date="",
        currency="XAF",
        issuer_name="Emisor SA",
        issuer_lines=("NIF: X",),
        customer_lines=("Cliente",),
        lines=tuple(
            printing.PrintLine(f"{description} {n:03d}", "1", "1", "", "1")
            for n in range(1, n_lines + 1)
        ),
        total="TOTALVALOR",
        notices=notices,
        footer="Emisor SA — SA",
        vat_notice=printing.vat_notice(language),
        document_title="t",
        metadata_date=datetime.date(2026, 3, 10),
        author="Emisor SA",
        missing_issuer_data=(),
    )


def _page_count(data) -> int:
    return len(PdfReader(io.BytesIO(pdf_layout.render_invoice_pdf(data))).pages)


def _rows_fitting_first_page() -> int:
    """Máximo de filas de una línea que caben en la primera página con el total."""
    n = 1
    while _page_count(_data(n + 1)) == 1:
        n += 1
    return n


@pytest.fixture(scope="module")
def first_page_rows():
    return _rows_fitting_first_page()


def test_page_boundary_exact(first_page_rows):
    """Con N filas todo cabe en una página; con N+1 hay dos y la fila N+1 y el total
    van a la segunda."""
    n = first_page_rows
    one = _pages(pdf_layout.render_invoice_pdf(_data(n)))
    assert len(one) == 1 and "Página 1 de 1" in one[0] and "TOTALVALOR" in one[0]
    two = _pages(pdf_layout.render_invoice_pdf(_data(n + 1)))
    assert len(two) == 2
    assert "TOTALVALOR" not in two[0] and "TOTALVALOR" in two[1]
    assert "Página 1 de 2" in two[0] and "Página 2 de 2" in two[1]


def test_total_alone_on_last_page_keeps_header_and_numbering(first_page_rows):
    """Si las filas llenan la página justo y el total no cabe, el total va solo a una
    página nueva con su cabecera de continuación y la de la tabla."""
    for extra in range(0, 4):
        content = pdf_layout.render_invoice_pdf(_data(first_page_rows + extra))
        pages = _pages(content)
        last = pages[-1]
        assert "TOTALVALOR" in last
        assert f"Página {len(pages)} de {len(pages)}" in last
        if len(pages) > 1:
            assert "(continuación)" in last and "FV-2026-000009" in last
            assert "Descripción" in last and "Importe" in last
        # Ninguna fila se pierde ni se repite.
        flat = " ".join(pages)
        for n in range(1, first_page_rows + extra + 1):
            assert flat.count(f"Línea {n:03d}") == 1, n


@pytest.mark.parametrize("n_lines", [0, 1, 60, 61, 199, 200, 400])
def test_page_n_of_m_is_correct_on_every_page(n_lines):
    pages = _pages(pdf_layout.render_invoice_pdf(_data(n_lines)))
    total = len(pages)
    for n, text in enumerate(pages, start=1):
        labels = re.findall(r"Página (\d+) de (\d+)", text)
        assert labels == [(str(n), str(total))], (n, labels)


def test_every_page_has_vat_notice_draft_mark_and_table_header():
    pages = _pages(pdf_layout.render_invoice_pdf(_data(150, is_draft=True)))
    assert len(pages) > 2
    for text in pages:
        assert "Documento sin validez fiscal" in text
        assert "BORRADOR — sin número, no válido" in text
        assert "Descripción Cantidad Precio unitario Dto. % Importe" in text
    for text in pages[1:]:
        assert "Sin número (borrador) (continuación)" in text


def test_missing_data_notice_only_on_first_page():
    notice = "Faltan datos del emisor: razón social."
    pages = _pages(pdf_layout.render_invoice_pdf(_data(150, notices=(notice,))))
    assert notice in pages[0]
    assert all(notice not in text for text in pages[1:])


def test_french_pagination():
    pages = _pages(pdf_layout.render_invoice_pdf(_data(150, language="fr")))
    assert len(pages) > 1
    assert f"Page 1 sur {len(pages)}" in pages[0]
    assert "(suite)" in pages[1] and "Désignation" in pages[1]


def test_no_row_is_drawn_below_the_footer_line(monkeypatch):
    """Instrumenta el dibujo de las celdas: tras cada fila, la posición sigue por encima
    del límite inferior (el pie)."""
    lowest = []
    original = pdf_layout._Layout.draw_cells

    def spy(self, cells, height, font):
        original(self, cells, height, font)
        lowest.append(self.y - self.bottom)

    monkeypatch.setattr(pdf_layout._Layout, "draw_cells", spy)
    for description in ("Línea", "Descripción muy larga " * 11):
        pdf_layout.render_invoice_pdf(_data(200, description=description[:240]))
    assert min(lowest) >= 0, min(lowest)


def test_rows_of_mixed_heights_do_not_overlap_footer(monkeypatch):
    lowest = []
    original = pdf_layout._Layout.draw_cells

    def spy(self, cells, height, font):
        original(self, cells, height, font)
        lowest.append(self.y - self.bottom)

    monkeypatch.setattr(pdf_layout._Layout, "draw_cells", spy)
    data = _data(0)
    lines = tuple(
        printing.PrintLine(("W" * (n % 9) * 30)[:255] or "x", "1", "1", "", "1") for n in range(200)
    )
    pdf_layout.render_invoice_pdf(printing.PrintableInvoice(**{**data.__dict__, "lines": lines}))
    assert min(lowest) >= 0


@pytest.mark.slow
def test_real_invoice_long_descriptions_page_numbers(company_a, scene, admin_a):
    """Factura real de 120 líneas de 255 caracteres: cada página dice su número y el
    total correcto; la cabecera de continuación lleva el número de la factura."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [ln(f"{n:03d} " + ("palabra " * 40)[:250], price=str(n)) for n in range(1, 121)],
        )
        invoice = issue(scene, invoice).invoice
        content = printing.invoice_pdf(
            Invoice.objects.prefetch_related("lines").get(pk=invoice.pk), user=admin_a
        ).content
    pages = _pages(content)
    assert len(pages) > 3
    for n, text in enumerate(pages, start=1):
        assert re.findall(r"Página (\d+) de (\d+)", text) == [(str(n), str(len(pages)))]
        if n > 1:
            assert f"FACTURA {invoice.number} (continuación)" in text
    assert "Total sin IVA (FCFA) 7.260" in pages[-1]
