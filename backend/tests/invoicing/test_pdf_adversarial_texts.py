"""Pruebas adversariales del PDF de facturas de venta: textos del usuario maliciosos o
raros (control, bidi, RTL, emojis, combinantes, NUL, cadenas enormes sin espacios,
marcado tipo ReportLab/HTML/XML, metadatos) en la descripción, el cliente y el emisor,
y desbordamiento de la cabecera con todos los campos al máximo."""

import datetime
import io
import re
import unicodedata

import pytest
from django.db import DatabaseError, transaction
from pypdf import PdfReader

from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import Invoice
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services

from ..accounting.helpers import sql
from .helpers import draft, issue, ln

pytestmark = pytest.mark.django_db


def _text(content: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)


def _flat(content: bytes) -> str:
    return re.sub(r"[\s  ]+", " ", _text(content))


def _pdf(invoice, user):
    fresh = Invoice.objects.prefetch_related("lines").get(pk=invoice.pk)
    return printing.invoice_pdf(fresh, user=user).content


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


# ----------------------------------------------- marcado: ReportLab, HTML, XML, PDF


MARKUP = (
    '<para><font color="red" size="40">X</font></para> <b>&amp;</b> &lt;i&gt; '
    "<img src='/etc/passwd'/> <a href='javascript:alert(1)'>a</a> ]]> <!-- c --> &#x41;"
)


def test_markup_in_line_description_is_printed_literally(company_a, scene, admin_a):
    """ReportLab interpreta marcado en Paragraph; el PDF usa drawString: el texto debe
    salir tal cual, sin interpretar ni escapar dos veces."""
    with company_context(company_a):
        invoice = draft(scene, [ln(MARKUP[:255])])
        flat = _flat(_pdf(invoice, admin_a))
    assert MARKUP[:255] in flat


def test_markup_in_customer_and_issuer(company_a, scene, admin_a):
    with company_context(company_a):
        party_services.edit_party(
            scene.customer,
            user=admin_a,
            name="<para>Cliente</para> & <br/> Co",
            tax_id="A&B<1>",
            address="<font size=99>Calle</font> & 1",
        )
        services.update_fiscal_profile(
            user=admin_a,
            legal_name="Emisor <b>SA</b> & Cía",
            legal_form="<i>SA</i>",
            trade_register_place="Malabo & <u>Bata</u>",
        )
        invoice = issue(scene, draft(scene)).invoice
        content = _pdf(invoice, admin_a)
    flat = _flat(content)
    assert "<para>Cliente</para> & <br/> Co" in flat
    assert "<font size=99>Calle</font> & 1" in flat
    assert "Emisor <b>SA</b> & Cía" in flat
    assert "(inscrita en Malabo & <u>Bata</u>)" in flat
    assert "&amp;" not in flat
    meta = PdfReader(io.BytesIO(content)).metadata
    assert meta["/Author"] == "Emisor <b>SA</b> & Cía"


def test_pdf_string_delimiters_in_metadata_and_body(company_a, scene, admin_a):
    """Paréntesis sin cerrar y barras invertidas (delimitadores de cadena PDF) en el
    nombre del emisor (va a los metadatos y al cuerpo): ni rompen el PDF ni se
    pierden."""
    name = r"Emisor ((( \) \\ %PDF-1.4 endobj trailer /JS (x) SA"
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_name=name)
        invoice = issue(scene, draft(scene, [ln(r"Desc ) ( \ \\n")])).invoice
        content = _pdf(invoice, admin_a)
    reader = PdfReader(io.BytesIO(content))
    assert reader.metadata["/Author"] == name
    flat = _flat(content)
    assert name in flat
    assert r"Desc ) ( \ \\n" in flat
    assert "/JavaScript" not in content.decode("latin-1")


def test_format_placeholders_in_user_text_are_not_interpreted(company_a, scene, admin_a):
    """Los textos fijos se formatean con str.format: llaves en datos del usuario no
    deben provocar errores ni sustituciones."""
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_name="{n} {total} {0} %s %(x)s")
        party_services.edit_party(scene.customer, user=admin_a, name="{fields}{number}")
        invoice = issue(scene, draft(scene, [ln("{n} de {total}")])).invoice
        flat = _flat(_pdf(invoice, admin_a))
    assert "{n} {total} {0} %s %(x)s" in flat
    assert "{fields}{number}" in flat
    assert "{n} de {total}" in flat
    assert "Página 1 de 1" in flat


# ------------------------------------------------------- Unicode: RTL, emojis, etc.


def test_rtl_text_and_emojis_do_not_break_the_pdf(company_a, scene, admin_a):
    arabic = "شركة الاختبار"
    hebrew = "חברה בע״מ"
    emoji = "Café ☕ 👍🏽 🇬🇶 🦄"  # sin ZWJ (lo rechaza la entrada)
    with company_context(company_a):
        party_services.edit_party(scene.customer, user=admin_a, name=f"{arabic} {hebrew}")
        invoice = draft(scene, [ln(emoji)])
        flat = _flat(_pdf(invoice, admin_a))
    # DejaVu tiene árabe y hebreo; los emojis que no tiene salen como "?".
    assert "Café" in flat
    for ch in "☕👍🏽🇬🇶🦄":
        assert (ch in flat) == (ord(ch) in pdf_layout.SUPPORTED_CODEPOINTS), ch
    assert "?" in flat
    # Todas las letras RTL presentes (el orden visual no se comprueba).
    for ch in (arabic + hebrew).replace(" ", ""):
        if ord(ch) in pdf_layout.SUPPORTED_CODEPOINTS:
            assert ch in flat or unicodedata.normalize("NFKC", ch) in flat, ch


def test_supported_codepoints_are_rendered_and_others_replaced():
    """Cualquier carácter: o se dibuja o sale "?"; nunca falla ni queda una caja."""
    sample = "".join(chr(cp) for cp in (0x41, 0xF1, 0x20AC, 0x4E2D, 0x1F984, 0xE000, 0x378))
    drawn = pdf_layout.drawable(sample)
    assert drawn == "Añ€????"
    every = "".join(chr(cp) for cp in range(0x20, 0x3000, 7))
    for original, shown in zip(every, pdf_layout.drawable(every), strict=True):
        assert shown == original or shown == "?"


def test_combining_marks_are_normalized_and_kept(company_a, scene, admin_a):
    decomposed = "José Peña François ǟ"
    with company_context(company_a):
        party_services.edit_party(scene.customer, user=admin_a, name=decomposed)
        invoice = issue(scene, draft(scene)).invoice
        flat = _flat(_pdf(invoice, admin_a))
    assert "José Peña François" in flat


def test_many_combining_marks_on_one_letter(company_a, scene, admin_a):
    """'Zalgo': cientos de marcas combinantes sobre una letra (admitidas por la
    validación): el PDF se genera y la descripción no desaparece."""
    zalgo = "Z" + "̀́̂̃̄" * 50
    with company_context(company_a):
        invoice = draft(scene, [ln(zalgo[:255])])
        content = _pdf(invoice, admin_a)
    assert content.startswith(b"%PDF-")
    assert "Z" in _flat(content)


def test_control_chars_rejected_at_input(company_a, scene, admin_a):
    """Primera barrera: la descripción con controles, bidi, NUL o saltos no entra."""
    with company_context(company_a):
        for bad in ("a\x00b", "a‮b", "a\nb", "a b", "a​b", "ㅤ"):
            with pytest.raises(InvoicingError):
                draft(scene, [ln(bad)])
        for blank in ("   ", "\t", ""):
            with pytest.raises(InvoicingError):
                draft(scene, [ln(blank)])


@pytest.mark.parametrize(
    "dirty",
    ["Nombre‮evil", "Nombre​‍", "Nombre\x07\x1b", "Nombre⁦x⁩"],
)
def test_control_chars_in_party_by_sql_never_reach_the_pdf(company_a, scene, admin_a, dirty):
    """Segunda barrera: si un dato del cliente llegara con controles por SQL (datos
    antiguos), o la base lo rechaza o el PDF lo limpia."""
    with company_context(company_a):
        invoice = draft(scene)
        try:
            sql("SAVEPOINT p")
            sql("UPDATE parties_party SET name = %s WHERE id = %s", [dirty, scene.customer.pk])
            sql("RELEASE SAVEPOINT p")
        except DatabaseError:
            sql("ROLLBACK TO SAVEPOINT p")
            return  # la base lo rechaza: bien
        flat = _flat(_pdf(Invoice.objects.get(pk=invoice.pk), admin_a))
    assert "Nombre" in flat
    for ch in "‮​‍\x07\x1b⁦⁩":
        assert ch not in flat


def test_nul_cannot_be_stored_by_sql(company_a, scene):
    """NUL: Postgres no lo admite en text (psycopg lo rechaza antes de enviarlo)."""
    with company_context(company_a), pytest.raises(DatabaseError), transaction.atomic():
        sql("UPDATE parties_party SET name = %s WHERE id = %s", ["a\x00b", scene.customer.pk])


def test_clean_text_edge_cases():
    assert printing.clean_text("   ") == ""
    assert printing.clean_text("  x　") == "x"
    assert printing.clean_text("a b c") == "a b c"
    assert printing.clean_text("a\x1cb\x1fc") == "a b c"
    assert printing.clean_text("﻿x") == "x"
    assert printing.clean_text(12) == "12"
    assert printing.clean_text("a" + " " * 1000 + "b") == "a b"
    assert printing.clean_text("\ud800x") == "x"  # sustituto suelto (Cs)


# --------------------------------------------------- cadenas enormes sin espacios


def test_huge_words_everywhere_wrap_within_page(company_a, scene, admin_a):
    """Todos los campos al máximo de longitud con una sola 'palabra' de la letra más
    ancha: ningún texto sale de la página (todo el texto extraído) y no hay pérdida."""
    w = "W"
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name=w * 200,
            street_address=w * 255,
            city=w * 100,
            region=w * 100,
            legal_form=w * 100,
            trade_register_number=w * 50,
            trade_register_place=w * 100,
        )
        party_services.edit_party(
            scene.customer, user=admin_a, name="M" * 200, address="M" * 255, city="M" * 100
        )
        invoice = issue(scene, draft(scene, [ln("Ж" * 255)])).invoice
        content = _pdf(invoice, admin_a)
    compact = re.sub(r"\s+", "", _text(content))
    assert compact.count("Ж") >= 255
    assert "M" * 200 in compact
    assert w * 200 in compact


def _first_page_bottom(invoice):
    """(y tras dibujar la cabecera de la primera página, límite inferior del pie)."""
    data = printing.printable_invoice(
        Invoice.objects.prefetch_related("lines").get(pk=invoice.pk), show_customer_street=True
    )
    canvas = pdf_layout._NumberedCanvas(io.BytesIO(), page_label=data.texts["page"])
    layout = pdf_layout._Layout(data, canvas)
    layout.start_page(first=True)
    return layout.y, layout.bottom


def test_realistic_long_header_stays_above_footer(company_a, scene, admin_a):
    """Control: todos los campos al máximo con texto normal (mayúsculas y espacios)
    caben en la primera página por encima del pie."""
    words = "AVENIDA DE LA INDEPENDENCIA ESQUINA CON CALLE DEL PRESIDENTE NÚMERO 87 " * 5

    def f(n):
        return words[:n].strip()

    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name=f(200),
            street_address=f(255),
            city=f(100),
            region=f(100),
            legal_form=f(100),
            trade_register_number=f(50),
            trade_register_place=f(100),
        )
        party_services.edit_party(
            scene.customer, user=admin_a, name=f(200), address=f(255), city=f(100)
        )
        invoice = issue(scene, draft(scene)).invoice
        y, bottom = _first_page_bottom(invoice)
    assert y >= bottom, (y, bottom)


def test_header_with_all_fields_at_max_stays_above_footer(company_a, scene, admin_a):
    w = "W"
    with company_context(company_a):
        services.update_fiscal_profile(
            user=admin_a,
            legal_name=w * 200,
            street_address=w * 255,
            city=w * 100,
            region=w * 100,
            legal_form=w * 100,
            trade_register_number=w * 50,
            trade_register_place=w * 100,
        )
        party_services.edit_party(
            scene.customer, user=admin_a, name="M" * 200, address="M" * 255, city="M" * 100
        )
        invoice = issue(scene, draft(scene)).invoice
        y, bottom = _first_page_bottom(invoice)
    assert y >= bottom, (y, bottom)


def test_whitespace_only_optional_fields_are_treated_as_missing(company_a, scene, admin_a):
    with company_context(company_a):
        services.update_fiscal_profile(user=admin_a, legal_form="   ", trade_register_place=" ")
        invoice = draft(scene)
        data = printing.printable_invoice(
            Invoice.objects.get(pk=invoice.pk), show_customer_street=True
        )
    assert "legal_form" in data.missing_issuer_data
    assert "trade_register_place" in data.missing_issuer_data


def test_metadata_title_with_issuer_control_chars_by_sql(company_a, scene, admin_a):
    """Los metadatos (autor) también pasan por clean_text/drawable."""
    data = _printable(author=printing.clean_text("Emisor‮\x07 SA"))
    reader = PdfReader(io.BytesIO(pdf_layout.render_invoice_pdf(data)))
    assert reader.metadata["/Author"] == "Emisor SA"
