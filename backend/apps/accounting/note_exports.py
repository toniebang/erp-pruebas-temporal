"""Notas anexas en el PDF y el Excel de los estados financieros (función 9.5).

Solo formato: las cifras y el estado de cada nota salen de ``apps.accounting.notes``. Se
imprimen la ficha R4 (qué notas se aplican), la nota 2 y las notas con contenido; las
demás no se adjuntan (SYSCOHADA, p. 999). Lo que el sistema no prepara se dice en la ficha.
Textos en francés e inglés: POR VERIFICAR.
"""

from __future__ import annotations

from decimal import Decimal

from apps.invoicing import pdf_layout as pdf
from apps.invoicing.printing import clean_text, localize_number

from . import note_layout, notes
from .statement_layout import GRAND_TOTAL, LINE

TEXTS = {
    "es": {
        "notes": "Notas a los estados financieros",
        "list": "Ficha R4: notas que se aplican",
        "list_sheet": "Ficha R4",
        "notes_sheet": "Notas",
        "note": "Nota",
        "title": "Título",
        "status": "Estado",
        "concept": "Concepto",
        "variation": "Variación",
        "variation_percent": "Variación en %",
        "comment": "Comentario",
        "declared": "La empresa declara que estos estados financieros cumplen el SYSCOHADA "
        "(declaración del {date}).",
        "not_declared": "Falta la declaración de conformidad con el SYSCOHADA.",
        "included": "Se aplica",
        "text_only": "Se aplica: solo texto, sin las tablas del modelo",
        "separate": "Se aplica: hay que prepararla aparte",
        "missing": "Obligatoria: falta la declaración",
        "empty": "Sin importes",
        "unknown": "Por decidir",
    },
    "fr": {
        "notes": "Notes annexes",
        "list": "Fiche R4 : notes applicables",
        "list_sheet": "Fiche R4",
        "notes_sheet": "Notes annexes",
        "note": "Note",
        "title": "Intitulé",
        "status": "État",
        "concept": "Libellé",
        "variation": "Variation",
        "variation_percent": "Variation en %",
        "comment": "Commentaire",
        "declared": "L'entité déclare que ces états financiers sont conformes au SYSCOHADA "
        "(déclaration du {date}).",
        "not_declared": "La déclaration de conformité au SYSCOHADA manque.",
        "included": "Applicable",
        "text_only": "Applicable : texte seul, sans les tableaux du modèle",
        "separate": "Applicable : à préparer à part",
        "missing": "Obligatoire : la déclaration manque",
        "empty": "Sans montant",
        "unknown": "À décider",
    },
    "en": {
        "notes": "Notes to the financial statements",
        "list": "Sheet R4: applicable notes",
        "list_sheet": "Sheet R4",
        "notes_sheet": "Notes",
        "note": "Note",
        "title": "Title",
        "status": "Status",
        "concept": "Item",
        "variation": "Change",
        "variation_percent": "Change in %",
        "comment": "Comment",
        "declared": "The company states that these financial statements comply with SYSCOHADA "
        "(statement of {date}).",
        "not_declared": "The statement of compliance with SYSCOHADA is missing.",
        "included": "Applicable",
        "text_only": "Applicable: text only, without the template tables",
        "separate": "Applicable: must be prepared separately",
        "missing": "Mandatory: the statement is missing",
        "empty": "No amounts",
        "unknown": "To be decided",
    },
}

SIZE, LEADING, PAD = 8.0, 10.0, 3.0
AMOUNT_WIDTH = 88.0
VARIATION_WIDTH = 72.0


def paragraphs(text: str) -> list[str]:
    """Un texto del contable en párrafos limpios, sin líneas vacías."""
    return [part for line in text.split("\n") if (part := clean_text(line))]


def printed(built: notes.Notes) -> list[notes.NoteReport]:
    """Notas que se adjuntan, además de la 2."""
    return [
        item
        for item in built.notes
        if item.status in (notes.INCLUDED, notes.TEXT_ONLY)
        and item.note is not note_layout.MANDATORY
    ]


class _Common:
    """Textos de las notas, iguales en los dos formatos."""

    def __init__(self, document, built: notes.Notes):
        self.d, self.built = document, built
        self.t = TEXTS[document.language]
        self.has_previous = document.report.previous_year is not None

    def heading(self, item: notes.NoteReport) -> str:
        return f"{self.t['note']} {item.note.code}. {item.note.text.label(self.d.language)}"

    def headers(self, item: notes.NoteReport) -> list[str]:
        dates = self.d.headers("income")
        if not self.has_previous:
            return dates
        return [*dates, self.t["variation_percent" if item.note.percent else "variation"]]

    def variation(self, item: notes.NoteReport, row: notes.NoteRow) -> str:
        if row.variation is None:
            return "—"
        if item.note.percent:
            return localize_number(str(row.variation), self.d.language)
        return self.d.money(row.variation)

    def tables(self, item: notes.NoteReport) -> list[notes.NoteTable]:
        """Tablas con algún importe; todas si se piden las líneas a cero."""
        return [
            table
            for table in item.tables
            if self.d.include_zero or any(row.current or row.previous for row in table.rows)
        ]

    def name(self, table: notes.NoteTable) -> str:
        return table.title.label(self.d.language) if table.title else self.t["concept"]

    def rows(self, table: notes.NoteTable) -> list[notes.NoteRow]:
        return [
            row
            for row in table.rows
            if row.kind != LINE or self.d.include_zero or row.current or row.previous
        ]

    def mandatory(self) -> list[tuple[str, list[str]]]:
        """Apartados de la nota 2 con contenido; la declaración, siempre."""
        parts = []
        for section, text in note_layout.MANDATORY_PARTS.items():
            saved = self.built.parts.get(section)
            if section == note_layout.DECLARATION:
                saved = self.built.declaration
                if saved is not None:
                    date = self.d.date(self.d.local(saved.created_at).date())
                    body = [self.t["declared"].format(date=date)]
                else:
                    body = [self.t["not_declared"]]
            else:
                body = paragraphs(saved.text) if saved else []
            if body:
                parts.append((f"{section[1:]}. {text.label(self.d.language)}", body))
        return parts


class PdfNotes(_Common):
    """Dibuja las notas con las primitivas de ``statement_exports._Pages``."""

    def __init__(self, pages, built: notes.Notes):
        super().__init__(pages.d, built)
        self.p = pages

    def draw(self) -> None:
        self.p.start(self.t["list"])
        self.list()
        self.p.c.showPage()
        self.p.start(self.t["notes"])
        mandatory = next(i for i in self.built.notes if i.note is note_layout.MANDATORY)
        self.title(self.heading(mandatory))
        for title, body in self.mandatory():
            self.lines([title], bold=True)
            self.lines(body)
            self.p.y -= 5
        for item in printed(self.built):
            self.note(item)
        self.p.c.showPage()

    def room(self, height: float, title: str = "") -> None:
        """Pasa de página si no cabe ``height``."""
        if self.p.y - height < self.p.bottom:
            self.p.c.showPage()
            self.p.start(title or self.t["notes"])

    def lines(self, texts: list[str], *, bold=False) -> None:
        font = pdf.FONT_BOLD if bold else pdf.FONT
        for text in texts:
            for part in pdf.wrap(text, font, 8.5, pdf.CONTENT_WIDTH):
                self.room(11)
                self.p.y -= 11
                self.p.text(pdf.MARGIN, self.p.y, part, size=8.5, bold=bold)
            self.p.y -= 3

    def title(self, text: str) -> None:
        from .statement_exports import GREEN

        # Con sitio para el encabezado y un par de filas: un título solo no se entiende.
        self.room(80)
        self.p.y -= 16
        for part in pdf.wrap(text, pdf.FONT_BOLD, 11, pdf.CONTENT_WIDTH):
            self.p.text(pdf.MARGIN, self.p.y, part, size=11, bold=True, color=GREEN)
            self.p.y -= 14
        self.p.y += 6

    def list(self) -> None:
        # Filas bajas y título ancho: la ficha entera cabe en una página.
        widths, pad = (34.0, 290.0), 1.5
        for item in self.built.notes:
            title = pdf.wrap(item.note.text.label(self.d.language), pdf.FONT, SIZE, widths[1] - PAD)
            left = pdf.CONTENT_WIDTH - sum(widths)
            status = pdf.wrap(self.t[item.status], pdf.FONT, SIZE, left)
            height = max(len(title), len(status)) * LEADING + 2 * pad
            self.room(height, self.t["list"])
            first = self.p.y - pad - SIZE + 1
            self.p.text(pdf.MARGIN + PAD, first, item.note.code, bold=True)
            for n, part in enumerate(title):
                self.p.text(pdf.MARGIN + widths[0], first - n * LEADING, part)
            muted = item.status in (notes.EMPTY, notes.UNKNOWN)
            for n, part in enumerate(status):
                self.p.text(
                    pdf.MARGIN + sum(widths),
                    first - n * LEADING,
                    part,
                    **({"color": pdf.MUTED_COLOR} if muted else {}),
                )
            self.p.y -= height
            self.p.rule(self.p.y)

    def note(self, item: notes.NoteReport) -> None:
        self.title(self.heading(item))
        for table in self.tables(item):
            self.table(item, table)
        if item.text is not None and item.text.text:
            self.lines([self.t["comment"]], bold=True)
            self.lines(paragraphs(item.text.text))
            self.p.y -= 8

    def table(self, item: notes.NoteReport, table: notes.NoteTable) -> None:
        from .statement_exports import GREEN, SUM_FILL
        from .statement_exports import white as WHITE

        rows, headers = self.rows(table), self.headers(item)
        cells = []
        for row in rows:
            texts = [self.d.money(row.current)]
            if self.has_previous:
                texts += [self.d.money(row.previous), self.variation(item, row)]
            cells.append(texts)
        # Un importe nunca se recorta: la columna se ensancha hasta que quepa.
        widths = [
            max(
                [AMOUNT_WIDTH if n < 2 else VARIATION_WIDTH]
                + [pdf._width(row[n], pdf.FONT_BOLD, SIZE) + 4 * PAD for row in cells]
            )
            for n in range(len(headers))
        ]
        label_width = pdf.CONTENT_WIDTH - sum(widths)
        edges = [pdf.MARGIN + label_width + sum(widths[: n + 1]) - PAD for n in range(len(widths))]
        first_header = self.name(table)

        def header() -> None:
            self.p.y -= 4
            self.p.c.setFillColor(GREEN)
            self.p.c.rect(pdf.MARGIN, self.p.y - 15, pdf.CONTENT_WIDTH, 15, fill=1, stroke=0)
            base = self.p.y - 10
            title = pdf.wrap_limited(first_header, pdf.FONT_BOLD, 7.5, label_width - PAD, 1)
            self.p.text(pdf.MARGIN + PAD, base, title[0], size=7.5, bold=True, color=WHITE)
            for text, edge in zip(headers, edges, strict=True):
                self.p.text(edge, base, text, size=7.5, bold=True, color=WHITE, right=True)
            self.p.y -= 15

        self.room(50)
        header()
        for row, texts in zip(rows, cells, strict=True):
            bold = row.kind != LINE
            font = pdf.FONT_BOLD if bold else pdf.FONT
            label = pdf.wrap(row.text.label(self.d.language), font, SIZE, label_width - 2 * PAD)
            height = len(label) * LEADING + 2 * PAD
            if self.p.y - height < self.p.bottom:
                self.room(height)
                header()
            top = self.p.y
            self.p.y -= height
            if bold:
                self.p.c.setFillColor(SUM_FILL)
                self.p.c.rect(pdf.MARGIN, self.p.y, pdf.CONTENT_WIDTH, height, fill=1, stroke=0)
            first = top - PAD - SIZE + 1
            for n, part in enumerate(label):
                self.p.text(pdf.MARGIN + PAD, first - n * LEADING, part, bold=bold)
            for edge, text in zip(edges, texts, strict=True):
                self.p.text(edge, first, text, bold=bold, right=True)
            self.p.rule(self.p.y)
        self.p.y -= 8


class ExcelNotes(_Common):
    """Dos hojas: la ficha R4 y todas las notas seguidas."""

    def __init__(self, workbook, built: notes.Notes):
        super().__init__(workbook.d, built)
        self.w = workbook

    def write(self) -> None:
        self.list()
        self.notes()

    def list(self) -> None:
        sheet = self.w.book.add_worksheet(self.t["list_sheet"])
        row = self.w.heading(sheet, self.t["list"])
        self.w.table_header(sheet, row, [self.t[k] for k in ("note", "title", "status")], 0)
        for column, width in enumerate((16, 62, 48)):
            sheet.set_column(column, column, width)
        for item in self.built.notes:
            row += 1
            values = (item.note.code, item.note.text.label(self.d.language), self.t[item.status])
            for column, text in enumerate(values):
                sheet.write_string(row, column, text, self.w.style())
        # Los números de nota son texto a propósito.
        sheet.ignore_errors({"number_stored_as_text": f"A1:A{row + 1}"})

    def notes(self) -> None:
        w, sheet = self.w, self.w.book.add_worksheet(self.t["notes_sheet"])
        row = w.heading(sheet, self.t["notes"])
        sheet.set_column(0, 0, 68)
        sheet.set_column(1, 3, 18)
        title = w.style(bold=True, font_size=12, font_color="#10604F")
        wrapped = w.style(text_wrap=True)
        mandatory = next(i for i in self.built.notes if i.note is note_layout.MANDATORY)
        sheet.write_string(row, 0, self.heading(mandatory), title)
        row += 1
        for name, body in self.mandatory():
            sheet.write_string(row, 0, name, w.style(bold=True))
            for part in body:
                row += 1
                sheet.write_string(row, 0, part, wrapped)
            row += 1
        for item in printed(self.built):
            row += 1
            sheet.write_string(row, 0, self.heading(item), title)
            row += 1
            for table in self.tables(item):
                row = self.table(sheet, row, item, table) + 1
            if item.text is not None and item.text.text:
                sheet.write_string(row, 0, self.t["comment"], w.style(bold=True))
                for part in paragraphs(item.text.text):
                    row += 1
                    sheet.write_string(row, 0, part, wrapped)
                row += 1

    def table(self, sheet, row: int, item: notes.NoteReport, table: notes.NoteTable) -> int:
        """Escribe una tabla y devuelve la primera fila libre."""
        w = self.w
        head = {"bold": True, "bg_color": "#10604F", "font_color": "#FFFFFF"}
        sheet.write_string(row, 0, self.name(table), w.style(**head))
        for column, text in enumerate(self.headers(item), start=1):
            sheet.write_string(row, column, text, w.style(align="right", **head))
        for line in self.rows(table):
            row += 1
            style = {}
            if line.kind != LINE:
                style = {"bold": True, "bg_color": "#E7F2EE", "top": 1}
            if line.kind == GRAND_TOTAL:
                style |= {"bottom": 6}
            label = line.text.label(self.d.language)
            sheet.write_string(row, 0, label, w.style(text_wrap=True, **style))
            w.amount(sheet, row, 1, line.current, **style)
            if not self.has_previous:
                continue
            w.amount(sheet, row, 2, line.previous, **style)
            if line.variation is None:
                sheet.write_string(row, 3, "—", w.style(align="right", **style))
            elif item.note.percent:
                value = Decimal(line.variation)
                sheet.write_number(row, 3, value, w.style(num_format="#,##0.0", **style))
            else:
                w.amount(sheet, row, 3, line.variation, **style)
        return row + 1
