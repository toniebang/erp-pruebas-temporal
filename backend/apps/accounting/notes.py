"""Notas anexas de un ejercicio (función 9.5): cálculo y textos.

- Las cifras salen de los estados ya calculados (``statements.financial_statements``), no
  de otra consulta: el total de cada tabla ES el de sus líneas del balance o de los
  resultados (probado).
- Los textos (comentarios y nota 2) son del contable: una fila por cambio, la última vale.
- La declaración de conformidad la hace un administrador; el sistema nunca la da por hecha.
  Vale para las cifras y los textos que vio: si algo cambia, caduca (D-286; la regla se
  consulta con un contador durante el piloto, POR VERIFICAR).
- Qué notas se aplican (ficha R4, p. 1000): las calculadas o redactadas se incluyen. De
  las demás solo se dice si hay importes que las piden (``SEPARATE``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction

from apps.core import audit
from apps.core.exceptions import ConflictError
from apps.core.models import AuditAction, User
from apps.core.permissions import require_company_role
from apps.core.text import has_control_chars, has_surrogates

from . import note_layout as layout
from . import permissions, services, statements
from .models import ZERO, FiscalYear, StatementNote
from .statement_layout import GRAND_TOTAL, LINE, TOTAL

MAX_TEXT = 5000
# Cada salto de línea ocupa sitio en el PDF: sin tope, un texto corto daría decenas de páginas.
MAX_LINES = 100
# Variación que se señala para comentarla. El libro pide comentar las «significativas» sin
# decir cuánto: es un umbral nuestro, orientativo (POR VERIFICAR).
NOTABLE_PERCENT = Decimal(20)
TENTH = Decimal("0.1")

# Estado de una nota en la ficha R4.
INCLUDED = "included"
TEXT_ONLY = "text_only"  # redactada, sin las tablas del modelo
SEPARATE = "separate"  # hay importes que la piden y el sistema no la prepara
MISSING = "missing"  # la nota 2, sin la declaración
EMPTY = "empty"  # sin importes
UNKNOWN = "unknown"  # el sistema no puede saber si se aplica


@dataclass(frozen=True)
class NoteRow:
    kind: str
    text: layout.Text
    current: Decimal
    previous: Decimal
    accounts: list[statements.AccountDetail]
    sign: int = 1
    variation: Decimal | None = None  # % o importe, según la nota
    notable: bool = False


@dataclass(frozen=True)
class NoteTable:
    title: layout.Text | None
    rows: list[NoteRow]


@dataclass(frozen=True)
class NoteReport:
    note: layout.Note
    status: str
    tables: list[NoteTable]
    text: StatementNote | None


@dataclass(frozen=True)
class Notes:
    notes: list[NoteReport]  # todas, en el orden del modelo
    parts: dict[str, StatementNote]  # apartados guardados de la nota 2
    basis: str  # huella de lo que se declararía ahora

    @property
    def declaration(self) -> StatementNote | None:
        """La declaración, solo si sigue valiendo."""
        saved = self.parts.get(layout.DECLARATION)
        return saved if saved and saved.declared and saved.basis == self.basis else None

    @property
    def expired(self) -> bool:
        saved = self.parts.get(layout.DECLARATION)
        return bool(saved and saved.declared) and self.declaration is None


def _match(items, code: str) -> int | None:
    best, size = None, 0
    for index, item in enumerate(items):
        for prefix in item.accounts.split():
            if len(prefix) > size and code.startswith(prefix):
                best, size = index, len(prefix)
    return best


def _variation(current: Decimal, previous: Decimal, *, percent: bool, less: bool) -> tuple:
    """(variación, si se señala). Sin importe anterior no hay porcentaje. ``less``: fila que
    resta (deterioros): de −40 a −60 el deterioro crece un 50 %, no baja."""
    change = current - previous
    if not change:
        return ZERO, False
    if not previous:
        return None if percent else change, True
    ratio = change / (previous if less else abs(previous)) * 100
    shown = ratio.quantize(TENTH, rounding=ROUND_HALF_UP) if percent else change
    return shown, abs(ratio) >= NOTABLE_PERCENT


def _tables(note: layout.Note, lines: dict, *, has_previous: bool) -> list[NoteTable]:
    def row(kind, text, current, previous, accounts=(), sign=1) -> NoteRow:
        variation, notable = (None, False)
        if has_previous:
            less = text is layout.DEPRECIATION
            variation, notable = _variation(current, previous, percent=note.percent, less=less)
        return NoteRow(kind, text, current, previous, list(accounts), sign, variation, notable)

    tables, sums = [], []
    for block in note.blocks:
        sign = block.sign
        buckets: list[list[statements.AccountDetail]] = [[] for _ in block.items]
        others, contra = [], []
        for ref in block.lines:
            for account in lines[ref].accounts:
                index = _match(block.items, account.code)
                if account.current.contra or account.previous.contra:
                    contra.append(account)
                elif index is None:
                    others.append(account)
                else:
                    buckets[index].append(account)
        rows = []
        for item, accounts in zip(block.items, buckets, strict=True):
            if item.whole:
                line = lines[item.accounts]
                current, previous = line.current.value * sign, line.previous.value * sign
                accounts = line.accounts
            else:
                current, previous = _sum(accounts, sign)
            rows.append(row(LINE, item.text, current, previous, accounts, sign))
        if others and not any(item.whole for item in block.items):
            rows.append(row(LINE, layout.OTHER, *_sum(others, sign), others, sign))
        current = sum((item.current for item in rows), ZERO)
        previous = sum((item.previous for item in rows), ZERO)
        if block.total is not None:
            # Sin deterioros, el bruto y el neto serían la misma línea dos veces.
            total = block.total if contra or block.net is None else layout.TOTAL
            rows.append(row(TOTAL, total, current, previous))
        if contra:
            less, less_before = _sum(contra, sign)
            rows.append(row(LINE, layout.DEPRECIATION, less, less_before, contra, sign))
            current, previous = current + less, previous + less_before
            rows.append(row(TOTAL, block.net, current, previous))
        tables.append(NoteTable(block.title, rows))
        sums.append((current * sign, previous * sign))
    if note.grand_total is not None:
        # Con gastos e ingresos (29 y 30), los gastos restan.
        current = sum((now for now, _ in sums), ZERO)
        previous = sum((then for _, then in sums), ZERO)
        tables[-1].rows.append(row(GRAND_TOTAL, note.grand_total, current, previous))
    return tables


def _sum(accounts, sign: int) -> tuple[Decimal, Decimal]:
    return (
        sum((account.current.value for account in accounts), ZERO) * sign,
        sum((account.previous.value for account in accounts), ZERO) * sign,
    )


def _asked(note: layout.Note, lines: dict, report: statements.FinancialStatements) -> bool:
    """Algo de lo que pide la nota tiene importe (``layout.Note.clues``)."""
    for clue in note.clues:
        if clue.startswith("!"):
            checks = (report.checks, report.previous_checks)
            if any(getattr(item, clue[1:]) for item in checks if item):
                return True
            continue
        if clue[0].isdigit():
            if any(
                account.current.value or account.previous.value
                for line in lines.values()
                for account in line.accounts
                if account.code.startswith(clue)
            ):
                return True
            continue
        ref, _, column = clue.partition(".")
        line = lines[ref]
        if any(getattr(item, column or "value") for item in (line.current, line.previous)):
            return True
    return False


def current_texts(fiscal_year_id: int) -> dict[str, StatementNote]:
    """El último texto de cada apartado, en la empresa activa."""
    rows = StatementNote.objects.filter(fiscal_year_id=fiscal_year_id)
    latest = rows.order_by("section", "-version").distinct("section")
    return {row.section: row for row in latest}


def build(report: statements.FinancialStatements) -> Notes:
    texts = current_texts(report.fiscal_year.pk)
    lines = {item.row.ref: item for item in (*report.assets, *report.liabilities, *report.income)}
    result = []
    for note in layout.ALL:
        text = texts.get(note.code)
        tables = _tables(note, lines, has_previous=report.previous_year is not None)
        amounts = any(row.current or row.previous for table in tables for row in table.rows)
        # Una fila sin saldo puede esconder cuentas que se compensan: también cuenta.
        amounts = amounts or any(row.accounts for table in tables for row in table.rows)
        written = text is not None and bool(text.text)
        if note is layout.MANDATORY:
            status = MISSING  # se decide abajo: depende de todo lo demás
        elif note.blocks:
            status = INCLUDED if amounts or written else EMPTY
        elif written:
            status = TEXT_ONLY
        elif note.clues:
            status = SEPARATE if _asked(note, lines, report) else EMPTY
        else:
            status = UNKNOWN
        result.append(NoteReport(note, status, tables if amounts else [], text))
    parts = {key: texts[key] for key in layout.MANDATORY_PARTS if key in texts}
    built = Notes(result, parts, _basis(report, texts))
    if built.declaration:
        index = next(i for i, item in enumerate(result) if item.note is layout.MANDATORY)
        result[index] = replace(result[index], status=INCLUDED)
    return built


def _basis(report: statements.FinancialStatements, texts: dict[str, StatementNote]) -> str:
    """Huella de las cifras de los estados, por cuenta, y de los textos de las notas. No
    entran los nombres: traducir o renombrar una cuenta no cambia lo declarado."""

    def parts() -> Iterator[str]:
        for table in ("assets", "liabilities", "income", "cash_flows"):
            for line in getattr(report, table):
                yield from (table, line.row.ref, *_figures(line))
                for account in line.accounts:
                    yield from (account.code, *_figures(account))
        for item in report.unassigned:
            yield from ("unassigned", item.code, _plain(item.current), _plain(item.previous))
        for section in sorted(texts):
            if section != layout.DECLARATION and texts[section].text:
                yield from ("text", section, texts[section].text)

    digest = hashlib.sha256()
    for part in parts():
        # Con la longitud delante, dos listas distintas no pueden dar la misma cadena.
        data = part.encode()
        digest.update(f"{len(data)}:".encode() + data)
    return digest.hexdigest()


def _figures(item) -> tuple[str, ...]:
    return tuple(
        _plain(value)
        for amounts in (item.current, item.previous)
        for value in (amounts.value, amounts.gross, amounts.contra)
    )


def _plain(value: Decimal) -> str:
    """El mismo importe siempre se escribe igual (5, 5.00 y -0 → «5», «5» y «0»)."""
    return f"{value.normalize():f}" if value else "0"


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if has_control_chars(text.replace("\n", "")) or has_surrogates(text):
        raise services.AccountingError(
            "El texto contiene caracteres no admitidos.", code="invalid_text", field="text"
        )
    if len(text) > MAX_TEXT:
        raise services.AccountingError(
            f"El texto admite {MAX_TEXT} caracteres como máximo.", code="too_long", field="text"
        )
    if text.count("\n") >= MAX_LINES:
        raise services.AccountingError(
            f"El texto admite {MAX_LINES} líneas como máximo.", code="too_many_lines", field="text"
        )
    return text


@transaction.atomic
def save(
    *,
    user: User,
    fiscal_year: int,
    section: str,
    version: int,
    text: str = "",
    declared=False,
    basis: str = "",
) -> StatementNote:
    """Guarda un apartado. ``version``: la que leyó quien escribe (0 si no había). Un
    texto vacío lo borra de las notas, pero lo anterior sigue guardado. ``basis``: la huella
    de lo que vio quien declara; si ya no coincide, no se declara."""
    declaration = section == layout.DECLARATION
    require_company_role(
        user, permissions.DECLARE_NOTES_ROLES if declaration else permissions.WRITE_NOTES_ROLES
    )
    if section not in layout.SECTIONS:
        raise services.AccountingError(
            "Ese apartado no existe.", code="unknown_section", field="section"
        )
    year = FiscalYear.objects.filter(pk=fiscal_year).first()
    if year is None:
        raise statements.FiscalYearNotFoundError("El ejercicio no existe.")
    fields = {"text": "", "declared": declared} if declaration else {"text": _clean(text)}
    rows = StatementNote.objects.filter(fiscal_year=year, section=section)
    previous = rows.order_by("-version").first()
    found = previous.version if previous else 0
    if found != version:
        raise _conflict(found)
    before = {key: getattr(previous, key) if previous else type(fields[key])() for key in fields}
    extra = {}
    if declaration and declared:
        report = statements.financial_statements(user=user, fiscal_year=year.pk)
        current = _basis(report, current_texts(year.pk))
        if basis != current:
            raise ConflictError(
                "Las cifras o los textos han cambiado. Revísalos antes de declarar.",
                code="figures_changed",
                field="basis",
            )
        extra = {"basis": current}
        # Declarar de nuevo tras caducar es una declaración nueva.
        before["declared"] = before["declared"] and previous.basis == current
    changes = audit.diff(before, fields, text=("text",))
    if not changes:
        return previous or StatementNote(fiscal_year=year, section=section, version=0)
    try:
        with transaction.atomic():
            row = StatementNote.objects.create(
                fiscal_year=year,
                section=section,
                version=version + 1,
                created_by=user,
                author=user.email,
                **fields,
                **extra,
            )
    except IntegrityError as exc:
        # Otra persona ha guardado a la vez: la versión es única por apartado.
        if "statement_note_version" not in str(exc):
            raise
        raise _conflict(version + 1) from exc
    audit.record(
        user=user,
        obj=row,
        action=AuditAction.UPDATE if previous else AuditAction.CREATE,
        changes={**changes, "section": section, "end_date": year.end_date.isoformat()},
    )
    return row


def _conflict(version: int) -> ConflictError:
    return ConflictError(
        "Otra persona ha cambiado este texto. Vuelve a abrirlo antes de guardar.",
        code="version_conflict",
        field="version",
        extra={"current_version": version},
    )
