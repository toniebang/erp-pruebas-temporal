"""Dibujo del PDF de una factura de venta con ReportLab (Python puro, sin programas del
sistema). Recibe un ``PrintableInvoice`` (textos ya limpios y formateados) y devuelve
los bytes del PDF.

- Fuente DejaVu Sans (licencia libre, ``fonts/DejaVu-LICENSE.txt``) embebida como
  subconjunto: acentos, ñ, ç, «», guiones largos y el espacio fino del francés. Los
  caracteres que la fuente no tiene se sustituyen por "?" (nunca se dibuja una caja
  vacía que oculte el texto).
- Determinista (decisión del usuario): ``invariant`` de ReportLab (sin marcas de tiempo
  ni identificadores aleatorios; el ID del documento es un resumen del contenido) y
  fecha de creación y modificación = fecha de la factura.
- Textos largos partidos en varias líneas (también palabras sin espacios); muchas líneas
  -> varias páginas con la cabecera de la tabla repetida y "Página N de M".
- En cada página: marca sin IVA (mientras exista) y, en borradores, la marca de borrador
  (franja superior y texto grande en diagonal); pie con las menciones mercantiles.
- Los textos fijos llegan ya en uno o dos idiomas (``printing.document_texts``): el
  dibujo no sabe de idiomas; las etiquetas bilingües, más largas, se parten en líneas.
"""

from __future__ import annotations

import io
from pathlib import Path

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .printing import PrintableInvoice, currency_text, primary_language, total_label

FONTS_DIR = Path(__file__).resolve().parent / "fonts"
FONT = "InvoiceDejaVuSans"
FONT_BOLD = "InvoiceDejaVuSans-Bold"


def _register_fonts() -> frozenset[int]:
    """Registra las fuentes una vez por proceso y devuelve los puntos de código que
    tienen las dos (normal y negrita)."""
    registered = set(pdfmetrics.getRegisteredFontNames())
    if FONT not in registered:
        pdfmetrics.registerFont(TTFont(FONT, str(FONTS_DIR / "DejaVuSans.ttf")))
    if FONT_BOLD not in registered:
        pdfmetrics.registerFont(TTFont(FONT_BOLD, str(FONTS_DIR / "DejaVuSans-Bold.ttf")))
    regular = pdfmetrics.getFont(FONT).face.charToGlyph
    bold = pdfmetrics.getFont(FONT_BOLD).face.charToGlyph
    return frozenset(regular) & frozenset(bold)


SUPPORTED_CODEPOINTS = _register_fonts()
MISSING_GLYPH = "?"

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 15 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
TOP = PAGE_HEIGHT - MARGIN

TEXT_COLOR = HexColor("#1f2933")
MUTED_COLOR = HexColor("#52606d")
RULE_COLOR = HexColor("#9aa5b1")
HEADER_FILL = HexColor("#e4e7eb")
WARNING_COLOR = HexColor("#b42318")
WARNING_FILL = HexColor("#fef3f2")
WATERMARK_COLOR = Color(0.70, 0.14, 0.09, alpha=0.18)

BODY_SIZE, BODY_LEADING = 9, 11.5
SMALL_SIZE, SMALL_LEADING = 7, 9
TABLE_SIZE, TABLE_LEADING = 8.5, 10.5
CELL_PAD = 3

# Columnas de la tabla: (clave del texto de cabecera, fracción del ancho, alineación).
# Son anchos MÍNIMOS de las columnas numéricas: si un número no cabe, la columna se
# ensancha (ver ``_column_widths``).
COLUMNS = (
    ("description", 0.44, "left"),
    ("quantity", 0.12, "right"),
    ("unit_price", 0.16, "right"),
    ("discount", 0.10, "right"),
    ("amount", 0.18, "right"),
)
NUMERIC_KEYS = ("quantity", "unit_price", "discount", "amount")
# Un número NUNCA se parte (se leería como otro número): primero se reduce la letra de
# la celda (hasta MIN_NUMBER_SIZE) y, si no basta, se ensanchan las columnas numéricas
# a costa de la descripción, que conserva al menos (1 - MAX_NUMERIC_FRACTION) del ancho.
# Con los máximos que admite la base (cantidad 14+4 cifras, precio 16+4, importe 18+2)
# todo cabe con letra de 6 pt; NUMBER_FLOOR_SIZE es solo una red de seguridad.
MIN_NUMBER_SIZE = 6.0
NUMBER_FLOOR_SIZE = 3.0
MAX_NUMERIC_FRACTION = 0.70
TOTAL_SIZE = 11.0
TOTAL_VALUE_FRACTION = 0.55
ELLIPSIS = "\u2026"
# Pie: como mucho estas líneas (lo recortado termina en "…"); las menciones completas
# están en la cabecera de la primera página, que nunca se recorta.
FOOTER_MAX_LINES = 6
# Espacio que la cabecera de la primera página deja como mínimo para la tabla.
MIN_SPACE_FOR_ROWS = 4 * TABLE_LEADING + 2 * CELL_PAD


def drawable(text: str) -> str:
    """Sustituye los caracteres que la fuente no tiene."""
    return "".join(ch if ord(ch) in SUPPORTED_CODEPOINTS else MISSING_GLYPH for ch in text)


def _width(text: str, font: str, size: float) -> float:
    return pdfmetrics.stringWidth(text, font, size)


def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Parte ``text`` en líneas que caben en ``width``: por palabras y, si una palabra no
    cabe sola, por caracteres. Siempre al menos una línea."""
    text = drawable(text)
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}" if current else word
        if _width(candidate, font, size) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        if _width(word, font, size) > width:
            # Palabra más ancha que la columna: se corta por caracteres (en una pasada).
            chunk, chunk_width = "", 0.0
            for ch in word:
                ch_width = _width(ch, font, size)
                if chunk and chunk_width + ch_width > width:
                    lines.append(chunk)
                    chunk, chunk_width = "", 0.0
                chunk += ch
                chunk_width += ch_width
            word = chunk
        current = word
    lines.append(current)
    return lines


def wrap_limited(
    text: str, font: str, size: float, width: float, max_lines: int | None
) -> list[str]:
    """``wrap`` con como mucho ``max_lines`` líneas; si sobra texto, la última termina en
    "…" (recorte controlado y visible)."""
    lines = wrap(text, font, size, width)
    if max_lines is None or len(lines) <= max_lines:
        return lines
    lines = lines[:max_lines]
    last = lines[-1]
    while last and _width(last + ELLIPSIS, font, size) > width:
        last = last[:-1]
    lines[-1] = last.rstrip() + ELLIPSIS
    return lines


def fit_size(text: str, font: str, width: float, start: float, floor: float) -> float:
    """Mayor tamaño de letra (de ``start`` a ``floor``, de 0,25 en 0,25) con el que
    ``text`` cabe en una línea de ``width``; ``floor`` si no cabe con ninguno."""
    size = start
    while size > floor and _width(text, font, size) > width:
        size -= 0.25
    return max(size, floor)


class CellLines(list):
    """Líneas de una celda con su tamaño de letra (las numéricas pueden ir más pequeñas)."""

    def __init__(self, lines, size: float = TABLE_SIZE):
        super().__init__(lines)
        self.size = size


def _column_widths(lines) -> tuple[dict[str, float], float]:
    """Anchos de las columnas para estas líneas y tamaño mínimo de los números."""
    defaults = {key: CONTENT_WIDTH * fraction for key, fraction, _a in COLUMNS}
    limit = CONTENT_WIDTH * MAX_NUMERIC_FRACTION
    size = MIN_NUMBER_SIZE

    def needed(at):
        return {
            key: max(
                (_width(drawable(getattr(line, key)), FONT, at) for line in lines), default=0.0
            )
            + 2 * CELL_PAD
            for key in NUMERIC_KEYS
        }

    need = needed(size)
    while sum(need.values()) > limit and size > NUMBER_FLOOR_SIZE:
        size -= 0.5
        need = needed(size)
    widths = {key: max(defaults[key], need[key]) for key in NUMERIC_KEYS}
    if sum(widths.values()) > limit:
        # Sin los mínimos por defecto: cada columna numérica, lo que necesita.
        widths = {key: max(need[key], CONTENT_WIDTH * 0.05) for key in NUMERIC_KEYS}
    widths["description"] = CONTENT_WIDTH - sum(widths[key] for key in NUMERIC_KEYS)
    return widths, size


class _NumberedCanvas(Canvas):
    """Canvas que guarda cada página y, al final, escribe "Página N de M" en todas
    (receta habitual de ReportLab: el total solo se conoce al terminar)."""

    def __init__(self, *args, page_label: str, **kwargs):
        super().__init__(*args, **kwargs)
        self._page_label = page_label
        self._pages: list[dict] = []

    def showPage(self):  # noqa: N802  (API de ReportLab)
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for n, state in enumerate(self._pages, start=1):
            self.__dict__.update(state)
            self.setFont(FONT, SMALL_SIZE)
            self.setFillColor(MUTED_COLOR)
            self.drawRightString(
                PAGE_WIDTH - MARGIN, MARGIN, self._page_label.format(n=n, total=total)
            )
            super().showPage()
        super().save()


class _Layout:
    def __init__(self, data: PrintableInvoice, canvas: _NumberedCanvas):
        self.data = data
        self.t = data.texts
        self.c = canvas
        self.footer_lines = wrap_limited(
            data.footer, FONT, SMALL_SIZE, CONTENT_WIDTH, FOOTER_MAX_LINES
        )
        # Pie: menciones + línea del número de página.
        self.bottom = MARGIN + SMALL_LEADING * (len(self.footer_lines) + 1) + 8
        widths, self.number_floor = _column_widths(data.lines)
        self.columns = []
        x = MARGIN
        for key, _fraction, align in COLUMNS:
            self.columns.append((key, x, widths[key], align))
            x += widths[key]
        self.y = TOP

    # ----------------------------------------------------------- piezas comunes

    def text_lines(self, lines, x, font, size, leading, color=TEXT_COLOR, align="left", w=0):
        self.c.setFont(font, size)
        self.c.setFillColor(color)
        for line in lines:
            self.y -= leading
            if align == "right":
                self.c.drawRightString(x + w, self.y + 2, line)
            else:
                self.c.drawString(x, self.y + 2, line)

    def boxed_notice(self, text: str, *, size: float = 10) -> None:
        """Aviso en rojo y negrita dentro de un recuadro, a todo el ancho."""
        lines = wrap(text, FONT_BOLD, size, CONTENT_WIDTH - 12)
        leading = size + 3
        height = leading * len(lines) + 8
        self.c.setFillColor(WARNING_FILL)
        self.c.setStrokeColor(WARNING_COLOR)
        self.c.setLineWidth(1.2)
        self.c.rect(MARGIN, self.y - height, CONTENT_WIDTH, height, stroke=1, fill=1)
        self.y -= 4
        self.text_lines(lines, MARGIN + 6, FONT_BOLD, size, leading, WARNING_COLOR)
        self.y -= 4 + 6

    def start_page(self, first: bool) -> None:
        self.page_marks(first)
        if first:
            self.first_page_header()
        else:
            self.continuation_header()
        self.table_header()

    def page_marks(self, first: bool) -> None:
        """Marcas de la página (borrador, sin IVA, copia del lector, avisos de la
        primera página) y pie con las menciones mercantiles."""
        self.y = TOP
        c = self.c
        if self.data.is_draft:
            # Marca grande en diagonal (detrás del contenido) y franja superior.
            c.saveState()
            c.setFillColor(WATERMARK_COLOR)
            c.translate(PAGE_WIDTH / 2, PAGE_HEIGHT / 2)
            c.rotate(35)
            size = 40
            mark = drawable(self.t["draft_mark"])
            while size > 12 and _width(mark, FONT_BOLD, size) > PAGE_HEIGHT * 0.85:
                size -= 2
            c.setFont(FONT_BOLD, size)
            c.drawCentredString(0, 0, mark)
            c.restoreState()
            self.boxed_notice(self.t["draft_mark"], size=14)
        if self.data.vat_notice:
            self.boxed_notice(self.data.vat_notice)
        if self.data.viewer_copy:
            # Copia del lector, sin la calle del cliente (decisión del usuario).
            self.boxed_notice(self.t["viewer_copy"], size=11)
        if first:
            for notice in self.data.notices:
                self.boxed_notice(notice, size=9)
        # Pie con las menciones mercantiles.
        c.setStrokeColor(RULE_COLOR)
        c.setLineWidth(0.5)
        top_of_footer = MARGIN + SMALL_LEADING * (len(self.footer_lines) + 1) + 4
        c.line(MARGIN, top_of_footer, PAGE_WIDTH - MARGIN, top_of_footer)
        c.setFont(FONT, SMALL_SIZE)
        c.setFillColor(MUTED_COLOR)
        y = top_of_footer - SMALL_LEADING
        for line in self.footer_lines:
            c.drawString(MARGIN, y + 2, line)
            y -= SMALL_LEADING

    def _first_page_blocks(self):
        """Bloques de la cabecera de la primera página como listas de
        (x, líneas, fuente, tamaño, interlineado, color), en tres columnas: emisor,
        datos de la factura y cliente."""
        d, t = self.data, self.t
        left_w = CONTENT_WIDTH * 0.56
        right_x = MARGIN + CONTENT_WIDTH * 0.60
        right_w = CONTENT_WIDTH * 0.40
        issuer = [
            (
                MARGIN,
                wrap_limited(d.issuer_name, FONT_BOLD, 12, left_w, None),
                FONT_BOLD,
                12,
                14,
                TEXT_COLOR,
            )
        ]
        for line in d.issuer_lines:
            issuer.append(
                (
                    MARGIN,
                    wrap_limited(line, FONT, BODY_SIZE, left_w, None),
                    FONT,
                    BODY_SIZE,
                    11.5,
                    TEXT_COLOR,
                )
            )
        details = [(right_x, [drawable(t["title"])], FONT_BOLD, 16, 19, TEXT_COLOR)]
        # Serie y número, fechas (expedición, entrega cuando exista, vencimiento) y moneda
        # (P20, P30). Un valor vacío no se dibuja.
        for label, value in (
            (t["series"], d.series),
            (t["number"], d.number),
            (t["issue_date"], d.issue_date),
            (t["delivery_date"], d.delivery_date),
            (t["due_date"], d.due_date),
            (t["currency"], currency_text(d.currency)),
        ):
            if not value:
                continue
            details.append(
                (
                    right_x,
                    wrap_limited(label, FONT, SMALL_SIZE + 0.5, right_w, 2),
                    FONT,
                    SMALL_SIZE + 0.5,
                    9.5,
                    MUTED_COLOR,
                )
            )
            details.append(
                (
                    right_x,
                    wrap_limited(value, FONT_BOLD, 10, right_w, 2),
                    FONT_BOLD,
                    10,
                    12.5,
                    TEXT_COLOR,
                )
            )
        customer = [(MARGIN, [drawable(t["customer"])], FONT, SMALL_SIZE + 0.5, 9.5, MUTED_COLOR)]
        for n, line in enumerate(d.customer_lines):
            font = FONT_BOLD if n == 0 else FONT
            customer.append(
                (
                    MARGIN,
                    wrap_limited(line, font, BODY_SIZE + 0.5, left_w, None),
                    font,
                    9.5,
                    12,
                    TEXT_COLOR,
                )
            )
        return issuer, details, customer

    @staticmethod
    def _height(block) -> float:
        return sum(len(lines) * leading for _x, lines, _f, _s, leading, _c in block)

    def _draw_block(self, block) -> None:
        for x, lines, font, size, leading, color in block:
            self.text_lines(lines, x, font, size, leading, color)

    def first_page_header(self) -> None:
        """Cabecera de la primera página. Si cabe (con la cabecera de la tabla y unas
        filas) por encima del pie, en dos columnas. Si no (datos enormes), se dibuja en
        una sola columna y continúa en la página siguiente: nunca se sale de la hoja,
        nunca pisa el pie y no se pierde ningún dato."""
        issuer, details, customer = self._first_page_blocks()
        reserve = 2 * TABLE_LEADING + 2 * CELL_PAD + MIN_SPACE_FOR_ROWS
        two_columns = max(self._height(issuer), self._height(details)) + 12
        two_columns += self._height(customer) + 12
        if self.y - two_columns - reserve >= self.bottom:
            start = self.y
            self._draw_block(issuer)
            left_end = self.y
            self.y = start
            self._draw_block(details)
            self.y = min(left_end, self.y) - 12
            self._draw_block(customer)
            self.y -= 12
            return
        for block in (issuer, details, customer):
            for _x, lines, font, size, leading, color in block:
                for line in lines:
                    if self.y - leading < self.bottom:
                        self.header_page_break()
                    self.text_lines([line], MARGIN, font, size, leading, color)
            self.y -= 8
        if self.y - reserve < self.bottom:
            self.header_page_break()

    def header_page_break(self) -> None:
        """Salto de página dentro de la cabecera (la tabla empieza después)."""
        self.c.showPage()
        self.page_marks(first=False)
        self.continuation_header()

    def continuation_header(self) -> None:
        d, t = self.data, self.t
        # El número primero: si la razón social es larga, el recorte a 2 líneas se lleva
        # el nombre (completo en la primera página), nunca el número de la factura.
        text = f"{t['title']} {d.number} {t['continued']} · {d.issuer_name}"
        self.text_lines(
            wrap_limited(text, FONT_BOLD, 10, CONTENT_WIDTH, 2), MARGIN, FONT_BOLD, 10, 13
        )
        self.y -= 6

    def table_header(self) -> None:
        cells = [
            wrap(self.t[key], FONT_BOLD, TABLE_SIZE, w - 2 * CELL_PAD)
            for key, _x, w, _a in self.columns
        ]
        height = max(len(c) for c in cells) * TABLE_LEADING + 2 * CELL_PAD
        self.c.setFillColor(HEADER_FILL)
        self.c.rect(MARGIN, self.y - height, CONTENT_WIDTH, height, stroke=0, fill=1)
        self.draw_cells(cells, height, FONT_BOLD)

    def draw_cells(self, cells, height, font) -> None:
        self.c.setFillColor(TEXT_COLOR)
        for (_key, x, w, align), lines in zip(self.columns, cells, strict=True):
            self.c.setFont(font, getattr(lines, "size", TABLE_SIZE))
            y = self.y - CELL_PAD
            for line in lines:
                y -= TABLE_LEADING
                if align == "right":
                    self.c.drawRightString(x + w - CELL_PAD, y + 2.5, line)
                else:
                    self.c.drawString(x + CELL_PAD, y + 2.5, line)
        self.y -= height
        self.c.setStrokeColor(RULE_COLOR)
        self.c.setLineWidth(0.4)
        self.c.line(MARGIN, self.y, PAGE_WIDTH - MARGIN, self.y)

    # ------------------------------------------------------------------ todo

    def render(self) -> None:
        self.start_page(first=True)
        for line in self.data.lines:
            values = {
                "description": line.description,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "discount": line.discount,
                "amount": line.amount,
            }
            cells = [self.cell(key, values[key], w) for key, _x, w, _a in self.columns]
            height = max(len(c) for c in cells) * TABLE_LEADING + 2 * CELL_PAD
            if self.y - height < self.bottom:
                self.c.showPage()
                self.start_page(first=False)
            self.draw_cells(cells, height, FONT)
        # Total ("Total sin IVA" hasta la función 7: ``printing.total_label``). El importe
        # va en una sola línea, nunca partido: si no cabe, letra más pequeña.
        label = drawable(total_label(self.data.language, self.data.currency))
        value = drawable(self.data.total)
        value_size = fit_size(
            value, FONT_BOLD, CONTENT_WIDTH * TOTAL_VALUE_FRACTION, TOTAL_SIZE, NUMBER_FLOOR_SIZE
        )
        value_w = _width(value, FONT_BOLD, value_size)
        height = 14 + 10
        if self.y - height < self.bottom:
            self.c.showPage()
            self.start_page(first=False)
        self.y -= 6 + 14
        right = PAGE_WIDTH - MARGIN
        self.c.setFillColor(TEXT_COLOR)
        self.c.setFont(FONT_BOLD, TOTAL_SIZE)
        self.c.drawRightString(right - value_w - 10, self.y + 2, label)
        self.c.setFont(FONT_BOLD, value_size)
        self.c.drawRightString(right, self.y + 2, value)
        self.after_total()
        self.c.showPage()

    def after_total(self) -> None:
        """Bajo el total: equivalente en FCFA y tipo de cambio (P32) y menciones legales
        (exenciones, P38). Hoy vienen vacíos (``printing.conversion_lines`` y
        ``printing.legal_mentions``); si hay, saltan de página como cualquier fila."""
        blocks = [
            (FONT_BOLD, BODY_SIZE, BODY_LEADING, TEXT_COLOR, self.data.conversion_lines),
            (FONT, SMALL_SIZE + 0.5, SMALL_LEADING + 0.5, TEXT_COLOR, self.data.legal_mentions),
        ]
        if any(texts for *_rest, texts in blocks):
            self.y -= 6
        for font, size, leading, color, texts in blocks:
            for text in texts:
                for line in wrap(text, font, size, CONTENT_WIDTH):
                    if self.y - leading < self.bottom:
                        self.c.showPage()
                        self.page_marks(first=False)
                        self.continuation_header()
                    self.text_lines([line], MARGIN, font, size, leading, color)

    def cell(self, key: str, text: str, width: float) -> CellLines:
        """Celda de la tabla: la descripción se parte en líneas; un número va siempre en
        una línea, con la letra que haga falta para que quepa (nunca se parte)."""
        inner = width - 2 * CELL_PAD
        if key not in NUMERIC_KEYS:
            return CellLines(wrap(text, FONT, TABLE_SIZE, inner))
        text = drawable(text)
        return CellLines([text], fit_size(text, FONT, inner, TABLE_SIZE, NUMBER_FLOOR_SIZE))


def render_invoice_pdf(data: PrintableInvoice) -> bytes:
    """Bytes del PDF (deterministas para los mismos datos)."""
    buffer = io.BytesIO()
    canvas = _NumberedCanvas(
        buffer,
        pagesize=A4,
        invariant=1,
        pageCompression=1,
        lang=primary_language(data.language),
        page_label=drawable(data.texts["page"]),
    )
    date = data.metadata_date
    # Fecha de creación y de modificación del PDF = fecha de la factura (determinista).
    canvas.setDateFormatter(lambda *_: f"D:{date:%Y%m%d}000000")
    canvas.setTitle(drawable(data.document_title))
    canvas.setAuthor(drawable(data.author))
    canvas.setCreator("OhadaERP")
    canvas.setSubject(drawable(data.document_title))
    _Layout(data, canvas).render()
    canvas.save()
    return buffer.getvalue()
