"""Balance, cuenta de resultados, flujos y notas en PDF y Excel (9.3 a 9.5).

Solo formato: las cifras salen de ``statements.financial_statements``, las mismas que ve
la pantalla. Permisos, límite de frecuencia y auditoría, como las exportaciones CSV
(``apps.accounting.exports``).

- Cada página del PDF y cada hoja con un estado llevan lo que pide el SYSCOHADA (p. 965):
  empresa, NIF, fecha de cierre, duración en meses y moneda. Siempre con el ejercicio
  anterior al lado, si existe.
- Las líneas sin importe se suprimen (p. 967) salvo que se pidan (``include_zero``); los
  totales salen siempre.
- Si el ejercicio tiene periodos abiertos, el balance no cuadra o hay algo que revisar, lo
  dice una franja en cada página; el detalle va aparte (última página u hoja «Avisos»).
- Excel: importes como números, sin fórmulas. Todo texto se escribe con ``write_string``,
  que nunca lo interpreta como fórmula ni enlace. Excel guarda 15 cifras significativas:
  un importe con más se escribe como texto, nunca redondeado.
- Textos en francés e inglés: POR VERIFICAR.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from zoneinfo import ZoneInfo

import xlsxwriter
from django.conf import settings
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4

from apps.core.models import User
from apps.invoicing import pdf_layout as pdf
from apps.invoicing.printing import clean_text, date_text, money_text

from . import exports, note_exports, notes, reports, services, statements
from . import statement_layout as layout

PDF = "pdf"
XLSX = "xlsx"
CONTENT_TYPES = {
    PDF: "application/pdf",
    XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

TEXTS: dict[str, dict[str, str]] = {
    "es": {
        "report": "Estados financieros",
        "assets": "Balance: activo",
        "liabilities": "Balance: pasivo",
        "income": "Cuenta de resultados",
        "cash_flows": "Flujos de tesorería",
        "cash_flows_sheet": "Flujos",
        "cash_flows_note": "Los cobros van en positivo y los pagos en negativo.",
        "cash_difference": (
            "La tesorería al cierre del {date} no coincide con la del balance. Diferencia: "
            "{amount}. Suele venir de cuentas sin línea."
        ),
        "cash_entries": (
            "No se sabe qué parte de estos asientos se pagó o se cobró, y sus importes cuentan "
            "enteros en los flujos. Si es el de apertura, sus saldos salen como movimientos del"
            " año: {entries}."
        ),
        "assets_sheet": "Activo",
        "liabilities_sheet": "Pasivo",
        "income_sheet": "Resultados",
        "accounts_sheet": "Detalle por cuenta",
        "notices": "Avisos",
        "tax_id": "NIF",
        "closing": "Ejercicio cerrado el",
        "closing_open": "Ejercicio que termina el",
        "months": "Duración en meses",
        "currency": "Importes en",
        "ref": "Ref.",
        "line": "Línea",
        "gross": "Bruto",
        "depreciation": "Amort. y deterioro",
        "statement": "Estado",
        "account": "Cuenta",
        "account_name": "Nombre de la cuenta",
        "income_note": "Los ingresos van en positivo y los gastos en negativo.",
        "footer": "Documento de trabajo: revísalo con tu contador antes de presentarlo.",
        "generated": "Generado el {at}. Incluye hasta el nº {n} de la numeración general.",
        "page": "Página {n} de {total}",
        "provisional": "PROVISIONAL: el ejercicio tiene periodos sin cerrar.",
        "review": "Hay puntos por revisar: consulta «Avisos» al final.",
        "difference": "El balance del {date} no cuadra. Activo menos pasivo: {amount}.",
        "unassigned": (
            "Cuentas con saldo que el SYSCOHADA no coloca en ninguna línea (saldo "
            "deudor en positivo, acreedor en negativo):"
        ),
        "no_line": "sin línea en los estados financieros",
        "wrong_side": "saldo contrario al que admite su línea",
        "previous_only": "solo en el ejercicio anterior",
        "mixed": (
            "Asientos que mezclan gastos o ingresos con las cuentas 11, 12 o 13 y pueden "
            "falsear el resultado: {entries}."
        ),
        "limited": "La lista se limita a los {n} primeros asientos.",
        "accounts_note": (
            "El resultado del ejercicio y los anteriores sin repartir no son saldos de una "
            "cuenta: están en el pasivo, pero no en este detalle."
        ),
        "pending": (
            "«{line}» incluye {amount} de la cuenta 13 o de las clases 6 a 8 que no es el "
            "resultado de este ejercicio."
        ),
        "customers": (
            "Clientes con saldo a su favor por {amount}, restados de «{line}». Para "
            "mostrarlos aparte, pásalos a la cuenta 419."
        ),
        "suppliers": (
            "Proveedores con saldo deudor por {amount}, restados de «{line}». Para "
            "mostrarlos aparte, pásalos a la cuenta 409."
        ),
        "shared": (
            "El deterioro de estas cuentas puede corresponder a varias líneas y se ha "
            "puesto en la de mayor importe: {codes}."
        ),
    },
    "fr": {
        "report": "États financiers",
        "assets": "Bilan : actif",
        "liabilities": "Bilan : passif",
        "income": "Compte de résultat",
        "cash_flows": "Flux de trésorerie",
        "cash_flows_sheet": "Flux",
        "cash_flows_note": "Les encaissements sont en positif et les décaissements en négatif.",
        "cash_difference": (
            "La trésorerie à la clôture du {date} ne correspond pas à celle du bilan. Écart : "
            "{amount}. Il vient en général de comptes sans ligne."
        ),
        "cash_entries": (
            "On ne sait pas quelle part de ces écritures a été payée ou encaissée, et leurs "
            "montants comptent en entier dans les flux. Pour l’écriture d’ouverture, ses soldes"
            " apparaissent comme des mouvements de l’année : {entries}."
        ),
        "assets_sheet": "Actif",
        "liabilities_sheet": "Passif",
        "income_sheet": "Résultat",
        "accounts_sheet": "Détail par compte",
        "notices": "Avertissements",
        "tax_id": "NIF",
        "closing": "Exercice clos le",
        "closing_open": "Exercice se terminant le",
        "months": "Durée en mois",
        "currency": "Montants en",
        "ref": "Réf.",
        "line": "Ligne",
        "gross": "Brut",
        "depreciation": "Amort. et dépréc.",
        "statement": "État",
        "account": "Compte",
        "account_name": "Intitulé du compte",
        "income_note": "Les produits sont en positif et les charges en négatif.",
        "footer": (
            "Document de travail : à vérifier avec votre comptable avant toute présentation."
        ),
        "generated": "Généré le {at}. Inclut jusqu’au n° {n} de la numérotation générale.",
        "page": "Page {n} sur {total}",
        "provisional": "PROVISOIRE : l’exercice a des périodes non clôturées.",
        "review": "Des points sont à vérifier : voir « Avertissements » à la fin.",
        "difference": "Le bilan au {date} n’est pas équilibré. Actif moins passif : {amount}.",
        "unassigned": (
            "Comptes non soldés qui ne figurent dans aucune ligne du SYSCOHADA (solde "
            "débiteur en positif, créditeur en négatif) :"
        ),
        "no_line": "sans ligne dans les états financiers",
        "wrong_side": "solde contraire à celui de sa ligne",
        "previous_only": "exercice précédent uniquement",
        "mixed": (
            "Écritures qui mêlent des charges ou des produits aux comptes 11, 12 ou 13 et "
            "peuvent fausser le résultat : {entries}."
        ),
        "limited": "La liste se limite aux {n} premières écritures.",
        "accounts_note": (
            "Le résultat de l’exercice et les résultats antérieurs non affectés ne sont pas "
            "des soldes de compte : ils figurent au passif, mais pas dans ce détail."
        ),
        "pending": (
            "« {line} » comprend {amount} du compte 13 ou des classes 6 à 8 qui ne sont "
            "pas le résultat de cet exercice."
        ),
        "customers": (
            "Clients avec un solde créditeur de {amount}, déduit de « {line} ». Pour le "
            "présenter à part, virez-le au compte 419."
        ),
        "suppliers": (
            "Fournisseurs avec un solde débiteur de {amount}, déduit de « {line} ». Pour "
            "le présenter à part, virez-le au compte 409."
        ),
        "shared": (
            "La dépréciation de ces comptes peut concerner plusieurs lignes et figure "
            "dans celle au montant le plus élevé : {codes}."
        ),
    },
    "en": {
        "report": "Financial statements",
        "assets": "Balance sheet: assets",
        "liabilities": "Balance sheet: equity and liabilities",
        "income": "Income statement",
        "cash_flows": "Cash flow statement",
        "cash_flows_sheet": "Cash flows",
        "cash_flows_note": "Receipts are shown as positive and payments as negative.",
        "cash_difference": (
            "Cash at the close of {date} does not match the balance sheet. Difference: "
            "{amount}. It usually comes from accounts with no line."
        ),
        "cash_entries": (
            "It is not known what part of these entries was paid or received, and their full "
            "amounts count in the cash flows. For the opening entry, its balances appear as "
            "movements of the year: {entries}."
        ),
        "assets_sheet": "Assets",
        "liabilities_sheet": "Equity and liabilities",
        "income_sheet": "Income statement",
        "accounts_sheet": "Accounts",
        "notices": "Notices",
        "tax_id": "Tax ID (NIF)",
        "closing": "Fiscal year closed on",
        "closing_open": "Fiscal year ending on",
        "months": "Length in months",
        "currency": "Amounts in",
        "ref": "Ref.",
        "line": "Line",
        "gross": "Gross",
        "depreciation": "Deprec. and impairment",
        "statement": "Statement",
        "account": "Account",
        "account_name": "Account name",
        "income_note": "Income is shown as positive and expenses as negative.",
        "footer": "Working document: review it with your accountant before submitting it.",
        "generated": "Generated on {at}. Includes up to no. {n} of the general posting sequence.",
        "page": "Page {n} of {total}",
        "provisional": "PROVISIONAL: some periods of this fiscal year are not closed.",
        "review": "Some points need review: see “Notices” at the end.",
        "difference": (
            "The balance sheet at {date} does not balance. Assets less equity and "
            "liabilities: {amount}."
        ),
        "unassigned": (
            "Accounts with a balance that have no line under SYSCOHADA (debit balances "
            "positive, credit balances negative):"
        ),
        "no_line": "no line in the financial statements",
        "wrong_side": "balance on the opposite side to its line",
        "previous_only": "previous year only",
        "mixed": (
            "Entries that mix income or expenses with accounts 11, 12 or 13 and may "
            "distort the result: {entries}."
        ),
        "limited": "The list is limited to the first {n} entries.",
        "accounts_note": (
            "The result for the year and undistributed prior results are not account "
            "balances: they are in equity and liabilities, but not in this detail."
        ),
        "pending": (
            "“{line}” includes {amount} from account 13 or classes 6 to 8 that is not this "
            "year’s result."
        ),
        "customers": (
            "Customers with credit balances of {amount}, deducted from “{line}”. To show "
            "them separately, move them to account 419."
        ),
        "suppliers": (
            "Suppliers with debit balances of {amount}, deducted from “{line}”. To show "
            "them separately, move them to account 409."
        ),
        "shared": (
            "The impairment in these accounts may belong to several lines and is shown in "
            "the largest one: {codes}."
        ),
    },
}

STATEMENTS = ("assets", "liabilities", "income", "cash_flows")
NOTES = {"income": "income_note", "cash_flows": "cash_flows_note"}  # al pie del estado
SUMS = (layout.TOTAL, layout.GRAND_TOTAL)


@dataclass(frozen=True)
class _Document:
    """Lo común a los dos formatos: textos e importes ya elegidos, sin dibujar."""

    report: statements.FinancialStatements
    language: str
    include_zero: bool

    @property
    def t(self) -> dict[str, str]:
        return TEXTS[self.language]

    @property
    def company(self) -> str:
        return clean_text(self.report.company_name)

    def date(self, value) -> str:
        return date_text(value, self.language)

    def money(self, value: Decimal) -> str:
        return money_text(value, self.report.currency, self.language)

    def closing(self) -> tuple[str, str]:
        """«Cerrado el» solo si lo está: en un ejercicio abierto sería falso."""
        key = "closing_open" if self.report.provisional else "closing"
        return self.t[key], self.date(self.report.fiscal_year.end_date)

    def local(self, value):
        return value.astimezone(ZoneInfo(settings.TIME_ZONE))

    @cached_property
    def built_notes(self) -> notes.Notes:
        return notes.build(self.report)

    def generated(self) -> str:
        snapshot = self.report.snapshot
        at = self.local(snapshot.generated_at)
        return self.t["generated"].format(
            at=f"{self.date(at.date())} {at:%H:%M}", n=snapshot.last_posting_number
        )

    def headers(self, statement: str) -> list[str]:
        """Encabezados de las columnas de importe."""
        years = [self.report.fiscal_year]
        if self.report.previous_year is not None:
            years.append(self.report.previous_year)
        dates = [self.date(year.end_date) for year in years]
        return [self.t["gross"], self.t["depreciation"], *dates] if statement == "assets" else dates

    def values(self, statement: str, item) -> list[Decimal]:
        """Importes de una línea o de una cuenta, en el orden de ``headers``."""
        current = item.current
        values = [current.gross, current.contra] if statement == "assets" else []
        values.append(current.value)
        if self.report.previous_year is not None:
            values.append(item.previous.value)
        return values

    def rows(self, statement: str) -> Iterator[tuple[statements.StatementRow, list]]:
        """Líneas que se imprimen; ``None`` es una celda vacía.

        Una línea que cita un aviso sale aunque esté a cero (clientes que se compensan)."""
        cited = {ref for _key, ref, value in self.cited_lines() if value}
        for item in getattr(self.report, statement):
            values = self.values(statement, item)
            if item.row.kind in SUMS:
                yield item, values
            elif self.include_zero or any(values) or item.row.ref in cited:
                yield item, [value or None for value in values]

    def cited_lines(self) -> tuple[tuple[str, str, Decimal], ...]:
        """Avisos sobre una línea del balance: texto, referencia e importe."""
        checks = self.report.checks
        return (
            ("pending", "CH", checks.pending_result),
            ("customers", "BI", checks.customers_in_credit),
            ("suppliers", "DJ", checks.suppliers_in_debit),
        )

    @cached_property
    def flags(self) -> list[str]:
        """Franja de cada página: por qué no es un documento definitivo."""
        flags = [self.t["provisional"]] if self.report.provisional else []
        return [*flags, self.t["review"]] if self.notices else flags

    @cached_property
    def notices(self) -> list[str]:
        """Una sola vez por archivo: cada página los consulta y pueden ser miles."""
        report, t = self.report, self.t
        label = {
            item.row.ref: item.row.label(self.language)
            for item in (*report.assets, *report.liabilities)
        }

        def money(value):
            return f"{self.money(value)} {report.currency}"

        found = []
        for year, checks in (
            (report.fiscal_year, report.checks),
            (report.previous_year, report.previous_checks),
        ):
            for key in ("difference", "cash_difference"):
                if checks is not None and (value := getattr(checks, key)):
                    found.append(t[key].format(date=self.date(year.end_date), amount=money(value)))
        if report.unassigned:
            found.append(t["unassigned"])
            for account in report.unassigned:
                reason = t[account.reason]
                if not account.current:
                    reason = f"{t['previous_only']}; {reason}"
                amount = money(account.current or account.previous)
                found.append(f"   {account.code} {clean_text(account.name)}: {amount} ({reason})")
        for key, entries in (
            ("mixed", report.mixed_entries),
            ("cash_entries", report.cash_entries),
        ):
            if entries:
                numbers = ", ".join(clean_text(entry.number) for entry in entries)
                found.append(t[key].format(entries=numbers))
                if len(entries) >= statements.MAX_LISTED_ENTRIES:
                    found[-1] += " " + t["limited"].format(n=statements.MAX_LISTED_ENTRIES)
        for key, ref, value in self.cited_lines():
            if value:
                found.append(t[key].format(line=label[ref], amount=money(value)))
        if report.shared_accounts:
            limit = statements.MAX_LISTED_ENTRIES
            codes = ", ".join(report.shared_accounts[:limit])
            if rest := len(report.shared_accounts[limit:]):
                codes += f"… (+{rest})"
            found.append(t["shared"].format(codes=codes))
        return found


# ---------------------------------------------------------------------------- PDF

INK = HexColor("#17202B")
GREEN = HexColor("#10604F")
SUM_FILL = HexColor("#E7F2EE")
ROW_RULE = HexColor("#DFE3E8")
SIZE, LEADING, PAD = 8.0, 10.0, 3.0
REF_WIDTH = 26.0
MIN_AMOUNT_WIDTH = 62.0
MIN_LABEL_WIDTH = 120.0


class _Pages:
    """Dibujo de los estados, uno por página, con cabecera y pie en todas."""

    def __init__(self, document: _Document, canvas: pdf._NumberedCanvas):
        self.d, self.c = document, canvas
        self.bottom = pdf.MARGIN + 2 * pdf.SMALL_LEADING + 8
        self.y = pdf.TOP

    def text(self, x, y, text, *, size=SIZE, bold=False, color=INK, right=False):
        self.c.setFont(pdf.FONT_BOLD if bold else pdf.FONT, size)
        self.c.setFillColor(color)
        (self.c.drawRightString if right else self.c.drawString)(x, y, pdf.drawable(text))

    def rule(self, y, color=ROW_RULE, width=0.5):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.line(pdf.MARGIN, y, pdf.MARGIN + pdf.CONTENT_WIDTH, y)

    def start(self, title: str) -> None:
        d, t, width = self.d, self.d.t, pdf.CONTENT_WIDTH
        y = pdf.TOP - 14
        self.text(pdf.MARGIN, y, title, size=15, bold=True, color=GREEN)
        y -= 18
        for part in pdf.wrap_limited(d.company, pdf.FONT_BOLD, 10, width, 2):
            self.text(pdf.MARGIN, y, part, size=10, bold=True)
            y -= 13
        closing, date = d.closing()
        months = statements.months(d.report.fiscal_year)
        facts = [f"{closing} {date}", f"{t['months']}: {months}"]
        facts.append(f"{t['currency']} {d.report.currency}")
        if tax_id := clean_text(d.report.tax_id):
            facts.insert(0, f"{t['tax_id']} {tax_id}")
        for part in pdf.wrap("  ·  ".join(facts), pdf.FONT, 8.5, width):
            self.text(pdf.MARGIN, y, part, size=8.5, color=pdf.MUTED_COLOR)
            y -= 11
        if flags := d.flags:
            lines = [
                part for flag in flags for part in pdf.wrap(flag, pdf.FONT_BOLD, 8, width - 16)
            ]
            height = len(lines) * 11 + 8
            y -= height - 6
            self.c.setFillColor(pdf.WARNING_FILL)
            self.c.rect(pdf.MARGIN, y, width, height, fill=1, stroke=0)
            for n, part in enumerate(lines, start=1):
                self.text(
                    pdf.MARGIN + 8,
                    y + height - 11 * n - 1,
                    part,
                    bold=True,
                    color=pdf.WARNING_COLOR,
                )
        self.y = y - 10
        # Pie: el número de página lo pone el lienzo en la última línea.
        base = pdf.MARGIN
        for n, part in enumerate((d.generated(), t["footer"])):
            self.text(
                pdf.MARGIN,
                base + n * pdf.SMALL_LEADING,
                part,
                size=pdf.SMALL_SIZE,
                color=pdf.MUTED_COLOR,
            )

    def statement(self, statement: str) -> None:
        d = self.d
        title, headers, rows = d.t[statement], d.headers(statement), list(d.rows(statement))
        texts = [
            ["" if value is None else d.money(value) for value in values] for _item, values in rows
        ]
        # Un importe nunca se parte ni se recorta: si no cabe, baja la letra de toda la tabla.
        size = SIZE
        while True:
            columns = [
                max(
                    [MIN_AMOUNT_WIDTH]
                    + [pdf._width(row[n], pdf.FONT_BOLD, size) + 5 * PAD for row in texts]
                )
                for n in range(len(headers))
            ]
            label_width = pdf.CONTENT_WIDTH - REF_WIDTH - sum(columns)
            if label_width >= MIN_LABEL_WIDTH or size <= pdf.NUMBER_FLOOR_SIZE:
                break
            size -= 0.25
        edges = []
        x = pdf.MARGIN + REF_WIDTH + label_width
        for column in columns:
            x += column
            edges.append(x - PAD)
        label_x = pdf.MARGIN + REF_WIDTH

        def header():
            self.start(title)
            wrapped = [
                pdf.wrap(text, pdf.FONT_BOLD, 7.5, column - 2 * PAD)
                for text, column in zip(headers, columns, strict=True)
            ]
            height = max(len(lines) for lines in wrapped) * 9 + 2 * PAD
            self.c.setFillColor(GREEN)
            self.c.rect(pdf.MARGIN, self.y - height, pdf.CONTENT_WIDTH, height, fill=1, stroke=0)
            first = self.y - PAD - 7
            self.text(pdf.MARGIN + PAD, first, d.t["ref"], size=7.5, bold=True, color=white)
            for lines, edge in zip(wrapped, edges, strict=True):
                for n, part in enumerate(lines):
                    self.text(
                        edge, first - 9 * n, part, size=7.5, bold=True, color=white, right=True
                    )
            self.y -= height

        header()
        for (item, _values), amounts in zip(rows, texts, strict=True):
            kind = item.row.kind
            bold = kind != layout.LINE
            font = pdf.FONT_BOLD if bold else pdf.FONT
            label = pdf.wrap(item.row.label(d.language), font, SIZE, label_width - PAD)
            height = len(label) * LEADING + 2 * PAD
            if self.y - height < self.bottom:
                self.c.showPage()
                header()
            top = self.y
            self.y -= height
            if kind in SUMS:
                self.c.setFillColor(SUM_FILL)
                self.c.rect(pdf.MARGIN, self.y, pdf.CONTENT_WIDTH, height, fill=1, stroke=0)
            first = top - PAD - SIZE + 1
            self.text(pdf.MARGIN + PAD, first, item.row.ref, size=7, color=pdf.MUTED_COLOR)
            for n, part in enumerate(label):
                self.text(label_x, first - n * LEADING, part, bold=bold)
            for edge, amount in zip(edges, amounts, strict=True):
                self.text(edge, first, amount, size=size, bold=bold, right=True)
            self.rule(self.y)
            if kind == layout.GRAND_TOTAL:
                self.rule(top, INK, 0.8)
                self.rule(self.y, INK, 0.8)
                self.rule(self.y - 2, INK, 0.8)
        if statement in NOTES:
            self.y -= 14
            if self.y < self.bottom:
                self.c.showPage()
                header()
                self.y -= 14
            self.text(pdf.MARGIN, self.y, d.t[NOTES[statement]], size=7.5, color=pdf.MUTED_COLOR)
        self.c.showPage()

    def notices(self, notices: list[str]) -> None:
        self.start(self.d.t["notices"])
        for notice in notices:
            indent = 14 if notice.startswith(" ") else 0
            for part in pdf.wrap(notice.strip(), pdf.FONT, 9, pdf.CONTENT_WIDTH - indent):
                if self.y - 12 < self.bottom:
                    self.c.showPage()
                    self.start(self.d.t["notices"])
                self.y -= 12
                self.text(pdf.MARGIN + indent, self.y, part, size=9)
            self.y -= 5
        self.c.showPage()


def render_pdf(document: _Document) -> bytes:
    buffer = io.BytesIO()
    canvas = pdf._NumberedCanvas(
        buffer,
        pagesize=A4,
        invariant=1,
        pageCompression=1,
        lang=document.language,
        page_label=document.t["page"],
    )
    generated = document.report.snapshot.generated_at.astimezone(ZoneInfo(settings.TIME_ZONE))
    canvas.setDateFormatter(lambda *_: f"D:{generated:%Y%m%d%H%M%S}")
    canvas.setTitle(pdf.drawable(f"{document.t['report']} - {document.company}"))
    canvas.setAuthor(pdf.drawable(document.company))
    canvas.setCreator("OhadaERP")
    pages = _Pages(document, canvas)
    for statement in STATEMENTS:
        pages.statement(statement)
    note_exports.PdfNotes(pages, document.built_notes).draw()
    if notices := document.notices:
        pages.notices(notices)
    canvas.save()
    return buffer.getvalue()


# -------------------------------------------------------------------------- Excel

MAX_EXCEL_DIGITS = 15


class _Workbook:
    def __init__(self, document: _Document, book: xlsxwriter.Workbook):
        self.d, self.book = document, book
        places = services.CURRENCY_DECIMALS[document.report.currency]
        self.number = "#,##0" + ("." + "0" * places if places else "")
        self.formats: dict[tuple, object] = {}

    def style(self, **properties):
        key = tuple(sorted(properties.items()))
        if key not in self.formats:
            self.formats[key] = self.book.add_format(
                {"font_name": "Arial", "font_size": 10, "valign": "top", **properties}
            )
        return self.formats[key]

    def amount(self, sheet, row: int, column: int, value: Decimal | None, **style) -> None:
        if value is None:
            sheet.write_blank(row, column, None, self.style(**style))
            return
        value = Decimal(reports.format_amount(value, self.d.report.currency))
        if len(value.normalize().as_tuple().digits) > MAX_EXCEL_DIGITS:
            sheet.write_string(row, column, self.d.money(value), self.style(align="right", **style))
        else:
            sheet.write_number(row, column, value, self.style(num_format=self.number, **style))

    def heading(self, sheet, title: str) -> int:
        """Cabecera de la hoja; devuelve la primera fila libre."""
        d, t = self.d, self.d.t
        sheet.write_string(0, 0, title, self.style(bold=True, font_size=14, font_color="#10604F"))
        sheet.write_string(1, 0, d.company, self.style(bold=True))
        closing, date = d.closing()
        tax_id = clean_text(d.report.tax_id)
        facts = [
            *([f"{t['tax_id']} {tax_id}"] if tax_id else []),
            f"{closing} {date}",
            f"{t['months']}: {statements.months(d.report.fiscal_year)}",
            f"{t['currency']} {d.report.currency}",
        ]
        row = 2
        for text in facts:
            sheet.write_string(row, 0, text, self.style())
            row += 1
        for flag in d.flags:
            sheet.write_string(row, 0, flag, self.style(bold=True, font_color="#B42318"))
            row += 1
        sheet.write_string(row, 0, d.generated(), self.style(font_color="#52606D"))
        row += 1
        sheet.set_paper(9)  # A4
        sheet.fit_to_pages(1, 0)
        sheet.set_footer("&L&8" + t["footer"] + "&R&8&P / &N")
        return row + 1

    def table_header(self, sheet, row: int, texts: list[str], amounts: int) -> None:
        for column, text in enumerate(texts):
            numeric = column >= len(texts) - amounts
            sheet.write_string(
                row,
                column,
                text,
                self.style(
                    bold=True,
                    bg_color="#10604F",
                    font_color="#FFFFFF",
                    text_wrap=True,
                    align="right" if numeric else "left",
                ),
            )
        sheet.repeat_rows(row)
        sheet.freeze_panes(row + 1, 0)

    def statement(self, statement: str) -> None:
        d = self.d
        sheet = self.book.add_worksheet(d.t[f"{statement}_sheet"])
        row = self.heading(sheet, d.t[statement])
        headers = d.headers(statement)
        self.table_header(sheet, row, [d.t["ref"], d.t["line"], *headers], len(headers))
        sheet.set_column(0, 0, 7)
        sheet.set_column(1, 1, 58)
        sheet.set_column(2, 1 + len(headers), 18)
        for item, values in d.rows(statement):
            row += 1
            style = {} if item.row.kind == layout.LINE else {"bold": True}
            if item.row.kind in SUMS:
                style |= {"bg_color": "#E7F2EE", "top": 1}
            if item.row.kind == layout.GRAND_TOTAL:
                style |= {"bottom": 6}
            sheet.write_string(row, 0, item.row.ref, self.style(**style))
            sheet.write_string(
                row, 1, item.row.label(d.language), self.style(text_wrap=True, **style)
            )
            for column, value in enumerate(values, start=2):
                self.amount(sheet, row, column, value, **style)
        if statement in NOTES:
            sheet.write_string(row + 2, 0, d.t[NOTES[statement]], self.style(italic=True))

    def accounts(self) -> None:
        """Una fila por cuenta, para filtrar: de dónde sale cada línea."""
        d, t = self.d, self.d.t
        sheet = self.book.add_worksheet(t["accounts_sheet"])
        first = self.heading(sheet, t["accounts_sheet"])
        sheet.write_string(first - 1, 0, t["accounts_note"], self.style(italic=True))
        first += 1
        amounts = d.headers("assets")
        texts = [t["statement"], t["ref"], t["line"], t["account"], t["account_name"], *amounts]
        self.table_header(sheet, first, texts, len(amounts))
        row = first
        for statement in STATEMENTS:
            for item in getattr(d.report, statement):
                for account in item.accounts:
                    values = d.values(statement, account)
                    if not any(values):
                        continue
                    if statement != "assets":
                        values = [None, None, *values]
                    row += 1
                    for column, text in enumerate(
                        (
                            t[f"{statement}_sheet"],
                            item.row.ref,
                            item.row.label(d.language),
                            account.code,
                            clean_text(account.name),
                        )
                    ):
                        sheet.write_string(row, column, text, self.style())
                    for column, value in enumerate(values, start=5):
                        self.amount(sheet, row, column, value)
        for column, width in enumerate((14, 7, 44, 12, 44)):
            sheet.set_column(column, column, width)
        sheet.set_column(5, 4 + len(amounts), 18)
        sheet.set_landscape()
        if row > first:
            sheet.autofilter(first, 0, row, len(texts) - 1)
            # Los códigos de cuenta son texto a propósito: sin el triángulo verde de Excel.
            sheet.ignore_errors({"number_stored_as_text": f"D{first + 2}:D{row + 1}"})

    def notices(self, notices: list[str]) -> None:
        d = self.d
        sheet = self.book.add_worksheet(d.t["notices"])
        row = self.heading(sheet, d.t["notices"])
        sheet.set_column(0, 0, 110)
        for notice in notices:
            style = self.style(text_wrap=True, indent=2 if notice.startswith(" ") else 0)
            sheet.write_string(row, 0, notice.strip(), style)
            row += 1


def render_xlsx(document: _Document) -> bytes:
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(
        buffer, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    )
    generated = document.report.snapshot.generated_at.astimezone(ZoneInfo(settings.TIME_ZONE))
    book.set_properties(
        {
            "title": document.t["report"],
            "author": document.company,
            "comments": document.generated(),
            "created": generated.replace(tzinfo=None),
        }
    )
    workbook = _Workbook(document, book)
    for statement in STATEMENTS:
        workbook.statement(statement)
    note_exports.ExcelNotes(workbook, document.built_notes).write()
    workbook.accounts()
    if notices := document.notices:
        workbook.notices(notices)
    book.close()
    return buffer.getvalue()


# ------------------------------------------------------------------------ entrada


def export(
    *,
    user: User,
    fiscal_year: int,
    file_type: str,
    language: str = exports.DEFAULT_LANGUAGE,
    include_zero: bool = False,
) -> exports.ExportFile:
    """Los estados de un ejercicio en un archivo (y su auditoría)."""
    report = statements.financial_statements(user=user, fiscal_year=fiscal_year)
    document = _Document(report=report, language=language, include_zero=include_zero)
    content = {PDF: render_pdf, XLSX: render_xlsx}[file_type](document)
    rows = sum(1 for statement in STATEMENTS for _row in document.rows(statement))
    exports.record_export(
        user=user,
        report_key=exports.REPORT_STATEMENTS,
        report=report,
        filters={"fiscal_year": report.fiscal_year.pk, "include_zero": include_zero},
        language=language,
        rows=rows,
        file_format=file_type,
    )
    return exports.ExportFile(
        filename=exports.filename(
            exports.current_company().subdomain,
            exports.REPORT_STATEMENTS,
            language,
            report.period,
            extension=file_type,
        ),
        content=content,
        rows=rows,
        content_type=CONTENT_TYPES[file_type],
    )
