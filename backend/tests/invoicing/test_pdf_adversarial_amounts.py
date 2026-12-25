"""Pruebas adversariales del PDF de facturas de venta: importes, descuentos, extremos
numéricos, monedas y decimales. Cada importe del PDF se compara con el de la factura
guardada (servicio real) y con su asiento contable."""

import datetime
import io
import re
from decimal import Decimal

import pytest
from pypdf import PdfReader

from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import MAX_INVOICE_LINES, Invoice
from apps.invoicing.services import MAX_QUANTITY, MAX_UNIT_PRICE, InvoicingError

from .helpers import D, draft, issue, ln

pytestmark = pytest.mark.django_db

NNBSP = "\u202f"


def _text(content: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)


def _flat(content: bytes) -> str:
    return re.sub(r"[\s\u00a0\u202f]+", " ", _text(content))


def _pdf(invoice, user):
    fresh = Invoice.objects.prefetch_related("lines").get(pk=invoice.pk)
    return printing.invoice_pdf(fresh, user=user).content


def _row_tokens(flat: str, description: str) -> list[str]:
    """Tokens que siguen a ``description`` en el texto aplanado (la fila de la tabla)."""
    after = flat.split(description, 1)[1].strip()
    return after.split(" ")[:4]


# ------------------------------------------------- descuentos (comprobación prioritaria)


def test_discounted_line_amount_in_pdf_matches_invoice_and_entry(company_a, scene, admin_a):
    """Regla: el importe de cada línea del PDF es el de la factura (con el descuento
    aplicado) y el total del PDF es el total de la factura y el del asiento."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln("LineaA", quantity="2.5", price="180000", discount="10"),
                ln("LineaB", quantity="1", price="1000", discount="0"),
                ln("LineaC", quantity="3", price="333", discount="33.33"),
            ],
        )
        invoice = issue(scene, invoice).invoice
        invoice.refresh_from_db()
        lines = {line.description: line for line in invoice.lines.all()}
        assert lines["LineaA"].amount == D("405000")
        assert lines["LineaC"].amount == D("666")  # 999 × 0,6667 = 666,03 -> 666
        assert invoice.total == D("406666")
        entry = invoice.journal_entry
        debit = sum(line.debit for line in entry.lines.all())
        credit = sum(line.credit for line in entry.lines.all())
        assert debit == credit == invoice.total
        content = _pdf(invoice, admin_a)
    flat = _flat(content)
    assert _row_tokens(flat, "LineaA") == ["2,5", "180.000", "10", "405.000"]
    assert _row_tokens(flat, "LineaB")[:3] == ["1", "1.000", "1.000"]
    assert _row_tokens(flat, "LineaC") == ["3", "333", "33,33", "666"]
    assert "450.000" not in flat
    assert "Total sin IVA (FCFA) 406.666" in flat


def test_full_discount_line_prints_zero_amount(company_a, scene, admin_a):
    """Descuento del 100 %: la línea vale 0 y el total solo suma las demás."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln("Regalo", quantity="5", price="99999", discount="100"),
                ln("Cobrado", quantity="1", price="7000"),
            ],
        )
        invoice = issue(scene, invoice).invoice
        content = _pdf(invoice, admin_a)
        assert invoice.total == D("7000")
    flat = _flat(content)
    assert _row_tokens(flat, "Regalo") == ["5", "99.999", "100", "0"]
    assert "Total sin IVA (FCFA) 7.000" in flat


def test_draft_with_only_zero_amount_lines_prints_zero_total(company_a, scene, admin_a):
    """Importe cero: un borrador con precio 0 (no emitible) se imprime con total 0."""
    with company_context(company_a):
        invoice = draft(scene, [ln("Gratis", price="0")])
        flat = _flat(_pdf(invoice, admin_a))
    assert _row_tokens(flat, "Gratis")[:3] == ["1", "0", "0"]
    assert "Total sin IVA (FCFA) 0" in flat


def test_draft_without_lines_prints(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, [])
        flat = _flat(_pdf(invoice, admin_a))
    assert "Total sin IVA (FCFA) 0" in flat and "Página 1 de 1" in flat


def test_rounding_half_up_shown_as_stored(company_a, scene, admin_a):
    """Redondeo por línea a francos (mitad hacia arriba): el PDF muestra el importe
    guardado, no un recálculo."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln("Mitad", quantity="0.5", price="1", discount="0"),  # 0,5 -> 1
                ln("Bajo", quantity="1", price="2.4999"),  # 2,4999 -> 2
            ],
        )
        invoice = issue(scene, invoice).invoice
        flat = _flat(_pdf(invoice, admin_a))
    assert _row_tokens(flat, "Mitad") == ["0,5", "1", "1"] + _row_tokens(flat, "Mitad")[3:]
    assert _row_tokens(flat, "Bajo")[:3] == ["1", "2,4999", "2"]
    assert "Total sin IVA (FCFA) 3" in flat


def test_extreme_quantity_and_price_digits(company_a, scene, admin_a):
    """Máximo de dígitos en cantidad y precio (borrador: el importe no debe desbordar)."""
    with company_context(company_a):
        invoice = draft(scene, [ln("Q", quantity=str(MAX_QUANTITY), price="0.0001")])
        compact = _flat(_pdf(invoice, admin_a)).replace(" ", "")
    # Todos los dígitos presentes (y sin partir: ver la prueba siguiente).
    assert "99.999.999.999.999,9999" in compact
    with company_context(company_a):
        invoice = draft(scene, [ln("P", quantity="0.0001", price=str(MAX_UNIT_PRICE))])
        compact = _flat(_pdf(invoice, admin_a)).replace(" ", "")
    assert "9.999.999.999.999.999,9999" in compact


def test_realistic_quantity_is_not_split_mid_number(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, [ln("Kg", quantity="1234567.6789", price="1")])
        text = _text(_pdf(invoice, admin_a))
    assert "1.234.567,6789" in text


def test_maximum_total_prints_all_digits(company_a, scene, admin_a):
    """Total cercano al máximo NUMERIC(20,2) en XAF: todos los dígitos, sin notación
    científica y sin cortar."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [ln("Grande", quantity="99999999", price="9999999999.9999")],
        )
        total = invoice.total
        content = _pdf(invoice, admin_a)
    expected = printing.money_text(total, "XAF", "es")
    flat = _flat(content)
    assert "E+" not in flat and "e+" not in flat
    assert len(total.to_integral_value().to_eng_string()) >= 17
    # Todos los dígitos presentes (y sin partir: ver test_maximum_total_is_not_split).
    assert expected in flat.replace(" ", "")


def test_maximum_total_is_not_split(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, [ln("Grande", quantity="99999999", price="9999999999.9999")])
        expected = printing.money_text(invoice.total, "XAF", "es")
        text = _text(_pdf(invoice, admin_a))
    assert f"Total sin IVA (FCFA) {expected}" in re.sub(r"\s+", " ", text)


def test_line_over_max_amount_is_rejected_before_printing(company_a, scene):
    with company_context(company_a), pytest.raises(InvoicingError):
        draft(scene, [ln("X", quantity=str(MAX_QUANTITY), price=str(MAX_UNIT_PRICE))])


def test_negative_amounts_rejected(company_a, scene):
    with company_context(company_a):
        for kwargs in ({"quantity": "-1"}, {"price": "-1"}, {"discount": "-1"}):
            with pytest.raises(InvoicingError):
                draft(scene, [ln("N", **kwargs)])
        with pytest.raises(InvoicingError):
            draft(scene, [ln("N", discount="100.01")])


@pytest.mark.slow
def test_max_lines_total_matches_sum_and_entry(company_a, scene, admin_a):
    """Máxima cantidad de líneas con descuentos variados: cada importe y el total del
    PDF coinciden con los guardados y con el asiento."""
    with company_context(company_a):
        invoice = draft(
            scene,
            [
                ln(f"L{n:03d}x", quantity="1.5", price=str(1000 + n), discount=str(n % 101))
                for n in range(1, MAX_INVOICE_LINES + 1)
            ],
        )
        invoice = issue(scene, invoice).invoice
        invoice.refresh_from_db()
        stored = {line.description: line.amount for line in invoice.lines.all()}
        entry_credit = sum(line.credit for line in invoice.journal_entry.lines.all())
        content = _pdf(invoice, admin_a)
    assert entry_credit == invoice.total == sum(stored.values())
    flat = _flat(content)
    for description, amount in stored.items():
        row = re.search(rf"{description} (.*?) (?:L\d{{3}}x|Total|Página)", flat).group(1)
        assert row.split(" ")[-1] == printing.money_text(amount, "XAF", "es"), (
            description,
            row,
        )
    assert f"Total sin IVA (FCFA) {printing.money_text(invoice.total, 'XAF', 'es')}" in flat


# ------------------------------------------------------------- formato y monedas


@pytest.mark.parametrize(
    ("value", "currency", "language", "expected"),
    [
        ("0", "XAF", "es", "0"),
        ("0", "EUR", "es", "0,00"),
        ("0.5", "EUR", "fr", "0,50"),
        ("999", "XAF", "es", "999"),
        ("1000", "XAF", "es", "1.000"),
        ("1000", "XAF", "fr", f"1{NNBSP}000"),
        ("-1000.5", "USD", "es", "-1.000,50"),
        ("999999999999999999.99", "EUR", "es", "999.999.999.999.999.999,99"),
        ("1E+3", "XAF", "es", "1.000"),
    ],
)
def test_money_text_formats(value, currency, language, expected):
    assert printing.money_text(Decimal(value), currency, language) == expected


def test_money_text_never_raises_on_extra_decimals():
    """Un importe XAF con decimales (datos anómalos) se imprime exacto, sin fallar."""
    assert printing.money_text(D("10.5"), "XAF", "es") == "10,5"
    assert printing.money_text(D("1.005"), "EUR", "es") in ("1,005", "1,01")


def test_number_text_trailing_zeros_and_negative_zero():
    assert printing.number_text(D("10.0000"), "es") == "10"
    assert printing.number_text(D("100.00"), "es") == "100"
    assert printing.number_text(D("-0"), "es") == "0"
    assert printing.number_text(D("0.0001"), "fr") == "0,0001"


def test_invoice_currency_is_xaf_only(company_a, scene, admin_a):
    """Solo XAF en la 6a: el PDF imprime la moneda de la factura en la cabecera y el
    total."""
    with company_context(company_a):
        invoice = issue(scene, draft(scene)).invoice
        flat = _flat(_pdf(invoice, admin_a))
    assert invoice.currency == "XAF"
    assert "Moneda FCFA" in flat and "Total sin IVA (FCFA)" in flat


def test_long_amount_column_wraps_without_losing_digits():
    """Importes de 20+ caracteres en columnas estrechas: se parten, nunca se recortan."""
    big = printing.money_text(D("999999999999999999.99"), "EUR", "es")
    data = printing.PrintableInvoice(
        language="es",
        texts=printing.LANGUAGES["es"].texts,
        is_draft=False,
        number="FV-2026-000001",
        issue_date="10/03/2026",
        due_date="",
        currency="EUR",
        issuer_name="E",
        issuer_lines=(),
        customer_lines=("C",),
        lines=(printing.PrintLine("D", big, big, "100", big),),
        total=big,
        notices=(),
        footer="",
        vat_notice=None,
        document_title="t",
        metadata_date=datetime.date(2026, 3, 10),
        author="",
        missing_issuer_data=(),
    )
    text = re.sub(r"\s+", "", _text(pdf_layout.render_invoice_pdf(data)))
    # Cantidad, precio, importe y total: cuatro veces, con todos sus dígitos.
    assert text.count("999.999.999.999.999.999,99") == 4


def test_edit_draft_updates_pdf_amounts(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, [ln("Antes", price="1000")])
        services.edit_draft(
            invoice, user=admin_a, lines=[ln("Despues", quantity="2", price="500", discount="50")]
        )
        flat = _flat(_pdf(invoice, admin_a))
    assert "Antes" not in flat
    assert _row_tokens(flat, "Despues") == ["2", "500", "50", "500"]
