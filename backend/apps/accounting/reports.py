"""Informes contables de solo lectura (función 3): libro diario general, centralización
mensual por diario, libro mayor y balance de comprobación. Función 5: mayor y balance
auxiliares por tercero (``party_ledger``, ``party_balance``).

Reglas comunes:
- Solo lectura: no escriben nada ni dejan auditoría (leer no es un cambio).
- Exigen empresa activa y que ``user`` tenga en ella un rol de ``REPORT_ROLES`` (todos
  los roles, decisión del usuario), como los servicios que escriben.
- Todas las consultas filtran por la empresa activa de forma explícita
  (``company_id=...``, también en las tablas unidas), además del ``TenantManager`` y de
  la RLS de Postgres.
- Importes en la moneda base de la empresa, siempre ``Decimal`` (nunca ``float``). Las
  sumas que se hacen en Python usan un contexto decimal que falla en vez de redondear
  (``_exact``). Los servicios los devuelven con 2 decimales (``NUMERIC(20, 2)``); la API
  los escribe con los decimales de la moneda base (``format_amount``: XAF 0, EUR/USD 2).
- Las reversiones son asientos normales y se incluyen; también los asientos de diarios
  y cuentas desactivados. Desde la migración 0021 la reversión es un storno (mismas
  columnas, importes en negativo): las sumas de cada columna lo restan, así que los
  movimientos del periodo son netos de correcciones y los saldos son los mismos que con
  la inversión de columnas anterior. Una cuenta con movimientos que se anulan sigue
  contando como "con movimientos" (se cuentan las líneas, no solo las sumas).
- Periodo: ``date_to`` por defecto es hoy en Africa/Malabo (``services.today()``) y
  ``date_from`` el 1 de enero del año de ``date_to``. Ambos incluidos. Aún no hay
  ejercicios (función 4): el saldo inicial es todo lo anterior a ``date_from``.
- Jerarquía de cuentas por PREFIJO de código (la misma regla con la que se asigna el
  padre: el prefijo existente más largo). El subárbol de una cuenta son las cuentas
  cuyo código empieza por el suyo. No se usa ``parent_id``, que por SQL directo podría
  quedar a NULL (riesgo documentado en ARCHITECTURE.md).
- Foto fija (``Snapshot``): al empezar, cada informe lee el último número de
  CONTABILIZACIÓN de la empresa (``posting_number``, serie única sin reinicio; migración
  0021) y TODAS sus consultas se limitan a los asientos con número <= ese valor. Así
  recuento, totales y página son coherentes aunque se contabilice mientras tanto (READ
  COMMITTED: cada sentencia ve lo confirmado hasta ese momento), y el informe es
  reproducible: con el mismo periodo y el mismo ``last_posting_number`` da lo mismo. El
  número de registro ya no sirve para esto: vuelve a 1 en cada ejercicio. La API lo
  devuelve también como ``last_registration_number`` (alias por compatibilidad: en los
  asientos anteriores a la 0021 ambos números coinciden). ``generated_at`` es ``now()``
  de Postgres (inicio de la transacción).
- Resultados de ejercicios anteriores (hasta la función 4): sin cierres, el saldo
  inicial de las cuentas de resultados (clases 6, 7 y 8, POR VERIFICAR) arrastra los
  años anteriores. El balance y el mayor devuelven ese importe
  (``prior_year_result_balance``) y un aviso si no es 0; los importes no cambian.
"""

from __future__ import annotations

import calendar
import datetime
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, Inexact, Rounded, localcontext

from django.conf import settings
from django.db import connection
from django.db.models import CharField, Count, Exists, F, OuterRef, Prefetch, Q, Sum, Value, Window
from django.db.models.expressions import RawSQL, RowRange
from django.db.models.functions import Cast, Concat, Greatest, Length, LPad, TruncMonth

from apps.core.exceptions import DomainError
from apps.core.models import User
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id
from apps.parties.models import Party

from . import permissions, services
from .models import ZERO, Account, JournalEntry, JournalEntryLine, format_entry_number

CENT = Decimal("0.01")

# Libro diario general: se pagina por asientos (cada uno con hasta 500 líneas).
GENERAL_JOURNAL_PAGE_SIZE = 50
GENERAL_JOURNAL_MAX_PAGE_SIZE = 100
# Libro mayor: se pagina por líneas.
LEDGER_PAGE_SIZE = 100
LEDGER_MAX_PAGE_SIZE = 500
# Longitud máxima del código de cuenta (``Account.code``): tope de ``max_level``.
MAX_ACCOUNT_LEVEL = Account._meta.get_field("code").max_length

# Clases de resultados (gastos 6, ingresos 7, HAO 8): POR VERIFICAR con el plan
# SYSCOHADA revisado (ver docs/normativa/plan-cuentas-syscohada.md).
RESULT_CLASS_PREFIXES = ("6", "7", "8")
PRIOR_YEAR_RESULT_WARNING = (
    "Incluye resultados de ejercicios anteriores sin cerrar (función 4 pendiente); los "
    "saldos de las clases 6 a 8 no son el resultado del ejercicio."
)

# Orden del libro diario general. Nunca por diario (ARCHITECTURE.md, función 3).
ORDER_DATE = "date"  # fecha y, dentro de la fecha, número de registro
ORDER_REGISTRATION = "registration"  # ejercicio y número de registro (orden de registro)
# El número de registro vuelve a 1 en cada ejercicio (0021): el orden de registro es
# (ejercicio, número). Dentro de una fecha todos los asientos son del mismo ejercicio.
REGISTRATION_ORDER = ("fiscal_year__start_date", "registration_number")
GENERAL_JOURNAL_ORDERS = {
    ORDER_DATE: ("date", "registration_number"),
    ORDER_REGISTRATION: REGISTRATION_ORDER,
}


class ReportError(DomainError):
    """Parámetros de un informe no válidos. El mensaje está pensado para el usuario."""


class PageNotFoundError(ReportError):
    """La página pedida no existe (la API responde 404, como la paginación de DRF)."""


class ReportTooLargeError(ReportError):
    """El informe pedido sin paginar (exportación) supera el tope de líneas."""


def _check_export_size(count: int, max_lines: int) -> None:
    """Exportación (``max_lines``): falla ANTES de leer las filas si hay demasiadas."""
    if count > max_lines:
        raise ReportTooLargeError(
            f"El informe tiene {count} líneas y el máximo para exportar es {max_lines}. "
            "Reduce el periodo o exporta por partes.",
            code="export_too_large",
        )


def _whole_page(count: int) -> PageInfo:
    """Página única con todo el informe (exportación)."""
    return PageInfo(page=1, page_size=max(count, 1), count=count, num_pages=1)


# Exportación: las filas se leen por bloques (cursor de servidor) en vez de todas a la vez.
EXPORT_CHUNK_SIZE = 2000


# --------------------------------------------------------------------------- comunes


@dataclass(frozen=True)
class Period:
    date_from: datetime.date
    date_to: datetime.date


@dataclass(frozen=True)
class PageInfo:
    page: int
    page_size: int
    count: int
    num_pages: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


@dataclass(frozen=True)
class DebitCredit:
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class Snapshot:
    """Foto fija del informe: asientos hasta el número de contabilización
    ``last_posting_number`` (0 si la empresa no tiene ninguno), leídos en
    ``generated_at``."""

    last_posting_number: int
    generated_at: datetime.datetime


@dataclass(frozen=True)
class _Context:
    company_id: int
    currency: str
    today: datetime.date
    snapshot: Snapshot


@contextmanager
def _exact() -> Iterator[None]:
    """Aritmética decimal sin redondeo silencioso: si una suma necesitara redondear,
    falla (``Inexact``/``Rounded``) en vez de dar un importe falso. 60 dígitos sobran:
    cada importe cabe en NUMERIC(20, 2)."""
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.traps[Inexact] = True
        ctx.traps[Rounded] = True
        yield


def _amount(value: Decimal | None) -> Decimal:
    """Importe con 2 decimales (la escala de NUMERIC(20, 2)); None (SUM vacío) es 0."""
    with _exact():
        return (ZERO if value is None else value).quantize(CENT)


def format_amount(value: Decimal, currency: str) -> str:
    """Texto del importe con los decimales ISO 4217 de la moneda (XAF 0; EUR y USD 2),
    sin exponente ni "-0". Los importes en moneda base ya tienen como mucho esos
    decimales (lo exigen servicio y BD): si hubiera que redondear, falla (``Inexact``)."""
    places = services.CURRENCY_DECIMALS[currency]
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.traps[Inexact] = True
        value = value.quantize(Decimal(1).scaleb(-places))
        if value == ZERO:
            value = abs(value)
    return f"{value:f}"


def resolve_period(
    date_from: datetime.date | None,
    date_to: datetime.date | None,
    today: datetime.date | None = None,
) -> Period:
    """Aplica los valores por defecto y valida el periodo (ambos extremos incluidos)."""
    if date_to is None:
        date_to = today if today is not None else services.today()
    if date_from is None:
        date_from = date_to.replace(month=1, day=1)
    if date_from > date_to:
        raise ReportError(
            "La fecha inicial (date_from) no puede ser posterior a la final (date_to).",
            code="invalid_range",
            field="date_to",
        )
    return Period(date_from=date_from, date_to=date_to)


def _paginate(count: int, page: int, page_size: int, max_page_size: int) -> PageInfo:
    if not 1 <= page_size <= max_page_size:
        raise ReportError(f"El tamaño de página debe estar entre 1 y {max_page_size}.")
    if page < 1:
        raise ReportError("El número de página empieza en 1.")
    num_pages = max(1, math.ceil(count / page_size))
    if page > num_pages:
        raise PageNotFoundError(f"La página {page} no existe: hay {num_pages}.")
    return PageInfo(page=page, page_size=page_size, count=count, num_pages=num_pages)


def _start(user: User, roles=None) -> _Context:
    """Comprueba el rol en la empresa activa y toma, en UNA consulta, su moneda base, el
    último número de contabilización (foto fija), ``now()`` y hoy en Africa/Malabo.

    ``roles``: tabla de roles del informe; por defecto, la de los informes contables
    (otros módulos, como la facturación, pasan la suya)."""
    company_id = require_current_company_id()
    require_company_role(user, permissions.REPORT_ROLES if roles is None else roles)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.base_currency, "
            "  COALESCE((SELECT max(e.posting_number) FROM accounting_journalentry e "
            "            WHERE e.company_id = %s), 0), "
            "  now(), (now() AT TIME ZONE %s)::date "
            "FROM core_company c WHERE c.id = %s",
            [company_id, settings.TIME_ZONE, company_id],
        )
        row = cursor.fetchone()
    if row is None:  # la empresa activa siempre es visible; por si acaso, fallar cerrado
        raise ReportError("La empresa no existe.")
    currency, last_posting, generated_at, today = row
    return _Context(
        company_id=company_id,
        currency=currency,
        today=today,
        snapshot=Snapshot(last_posting_number=last_posting, generated_at=generated_at),
    )


def _entries(ctx: _Context):
    """Asientos de la empresa dentro de la foto fija."""
    return JournalEntry.objects.filter(
        company_id=ctx.company_id,
        posting_number__lte=ctx.snapshot.last_posting_number,
    )


def _lines(ctx: _Context):
    """Líneas de la empresa dentro de la foto fija, con el filtro de empresa explícito
    también en el asiento."""
    return JournalEntryLine.objects.filter(
        company_id=ctx.company_id,
        entry__company_id=ctx.company_id,
        entry__posting_number__lte=ctx.snapshot.last_posting_number,
    )


def _subtree_ids(ctx: _Context, code: str) -> RawSQL:
    """Ids de la cuenta ``code`` y de su subárbol (códigos que empiezan por ``code``).

    Con RLS, Postgres no convierte ``code LIKE '60%'`` en un rango del índice (LIKE no es
    "leakproof" y no se evalúa antes de la política), así que se añade el rango explícito
    con los operadores de ``varchar_pattern_ops`` (índice ``account_code_prefix``,
    migración 0016): ``'60' <= code < '60:'`` en orden de bytes (':' va después de '9' y
    los códigos solo tienen dígitos). El LIKE se mantiene como condición exacta."""
    return RawSQL(
        "SELECT a.id FROM accounting_account a WHERE a.company_id = %s "
        "AND a.code ~>=~ %s AND a.code ~<~ %s AND a.code LIKE %s",
        [ctx.company_id, code, code + ":", code + "%"],
    )


def _report_description(entry: JournalEntry) -> str:
    if entry.operation_date:
        return f"{entry.description} · [{entry.operation_date.isoformat()}]"
    return entry.description


def _is_result_account(code: str) -> bool:
    return code.startswith(RESULT_CLASS_PREFIXES)


def _prior_year_warning(balance: Decimal | None) -> str | None:
    return PRIOR_YEAR_RESULT_WARNING if balance else None


def _split(net: Decimal) -> DebitCredit:
    """Saldo neto (Debe − Haber) en columna: deudor si es positivo, acreedor si negativo."""
    return DebitCredit(debit=max(net, ZERO), credit=max(-net, ZERO))


# --------------------------------------------------------------------------- libro diario


@dataclass(frozen=True)
class GeneralJournalLine:
    line_no: int
    account_id: int
    account_code: str
    account_name: str
    debit: Decimal
    credit: Decimal
    description: str
    # Tercero de la línea (cuentas colectivas), si lo lleva. La API JSON no lo devuelve
    # (aún); lo usa la exportación CSV.
    party_id: int | None = None
    party_code: str = ""
    party_name: str = ""


@dataclass(frozen=True)
class GeneralJournalEntry:
    id: int
    registration_number: int
    fiscal_year_id: int  # el número de registro es por ejercicio (0021)
    number: str
    journal_id: int
    journal_code: str
    date: datetime.date
    description: str
    document_reference: str
    document_date: datetime.date | None
    reversal_of_id: int | None
    reversal_of_number: str | None
    lines: list[GeneralJournalLine]


@dataclass(frozen=True)
class GeneralJournalReport:
    period: Period
    currency: str
    snapshot: Snapshot
    order: str
    page: PageInfo
    totals: DebitCredit  # de todo el periodo, no solo de la página
    entries: list[GeneralJournalEntry]


def search_entries(entries, term: str):
    """Asientos cuyo número, concepto o referencia contienen el texto."""
    # Mismo formato que format_entry_number, sin truncar series de más de 6 cifras.
    sequence = Cast("sequence_number", CharField())
    return entries.alias(
        display_number=Concat(
            "journal__code",
            Value("-"),
            Cast("year", CharField()),
            Value("-"),
            LPad(sequence, Greatest(Length(sequence), Value(6)), Value("0")),
            output_field=CharField(),
        )
    ).filter(
        Q(display_number__icontains=term)
        | Q(description__icontains=term)
        | Q(document_reference__icontains=term)
    )


def general_journal(
    *,
    user: User,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    order: str = ORDER_DATE,
    page: int = 1,
    page_size: int = GENERAL_JOURNAL_PAGE_SIZE,
    max_lines: int | None = None,
    search: str | None = None,
) -> GeneralJournalReport:
    """Libro diario general: todos los asientos del periodo, de todos los diarios
    (también desactivados) y con sus líneas, paginado por asientos.

    Orden: por fecha y número de registro (``order="date"``) o por ejercicio y número de
    registro (``order="registration"``); nunca agrupado por diario. Los totales son los
    de todo el periodo. Número de consultas constante (sin N+1).

    ``search`` solo elige qué asientos se enseñan: los totales no cambian y la exportación
    no lo admite.

    ``max_lines`` (exportación): sin paginar (se ignoran ``page`` y ``page_size``), todo
    el periodo en una sola página; si el periodo tiene más líneas, ``ReportTooLargeError``
    antes de leerlas."""
    ctx = _start(user)
    period = resolve_period(date_from, date_to, ctx.today)
    if order not in GENERAL_JOURNAL_ORDERS:
        raise ReportError("Orden no válido: usa date o registration.")
    in_period = Q(date__gte=period.date_from, date__lte=period.date_to)
    entries = _entries(ctx).filter(in_period)
    if search:
        entries = search_entries(entries, search)
    export = max_lines is not None
    line_count = {"lines": Count("pk")} if export else {}
    totals = (
        _lines(ctx)
        .filter(entry__date__gte=period.date_from, entry__date__lte=period.date_to)
        .aggregate(
            debit=Sum("debit", default=ZERO), credit=Sum("credit", default=ZERO), **line_count
        )
    )
    if export:
        _check_export_size(totals["lines"], max_lines)
        info = _whole_page(entries.count())
    else:
        info = _paginate(entries.count(), page, page_size, GENERAL_JOURNAL_MAX_PAGE_SIZE)
    rows = (
        entries.select_related("journal", "reversal_of__journal")
        .prefetch_related(
            Prefetch(
                "lines",
                queryset=JournalEntryLine.objects.filter(company_id=ctx.company_id)
                .select_related("account", "party")
                .order_by("line_no"),
            )
        )
        .order_by(*GENERAL_JOURNAL_ORDERS[order])
    )
    if export:
        rows = rows.iterator(chunk_size=EXPORT_CHUNK_SIZE)
    else:
        rows = rows[info.offset : info.offset + info.page_size]
    return GeneralJournalReport(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        order=order,
        page=info,
        totals=DebitCredit(debit=_amount(totals["debit"]), credit=_amount(totals["credit"])),
        entries=[_journal_entry(entry) for entry in rows],
    )


def _journal_entry(entry: JournalEntry) -> GeneralJournalEntry:
    return GeneralJournalEntry(
        id=entry.pk,
        registration_number=entry.registration_number,
        fiscal_year_id=entry.fiscal_year_id,
        number=entry.number,
        journal_id=entry.journal_id,
        journal_code=entry.journal.code,
        date=entry.date,
        description=_report_description(entry),
        document_reference=entry.document_reference,
        document_date=entry.document_date,
        reversal_of_id=entry.reversal_of_id,
        reversal_of_number=entry.reversal_of.number if entry.reversal_of_id else None,
        lines=[
            GeneralJournalLine(
                line_no=line.line_no,
                account_id=line.account_id,
                account_code=line.account.code,
                account_name=line.account.name,
                debit=_amount(line.debit),
                credit=_amount(line.credit),
                description=line.description,
                **_line_party(line),
            )
            for line in entry.lines.all()
        ],
    )


def _line_party(line: JournalEntryLine) -> dict:
    """Tercero de una línea (cargado con ``select_related("party")``)."""
    if line.party_id is None:
        return {}
    return {"party_id": line.party_id, "party_code": line.party.code, "party_name": line.party.name}


# --------------------------------------------------------------- centralización mensual


@dataclass(frozen=True)
class CentralizationJournalRow:
    journal_id: int
    journal_code: str
    journal_name: str
    journal_is_active: bool
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class CentralizationMonth:
    year: int
    month: int
    # El periodo no cubre el mes entero (solo puede pasar en el primero y el último).
    partial: bool
    journals: list[CentralizationJournalRow]
    totals: DebitCredit


@dataclass(frozen=True)
class CentralizationReport:
    period: Period
    currency: str
    snapshot: Snapshot
    months: list[CentralizationMonth]
    journals: list[CentralizationJournalRow]  # total de cada diario en el periodo
    totals: DebitCredit


def monthly_centralization(
    *,
    user: User,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> CentralizationReport:
    """Centralización mensual: total Debe y Haber por diario y mes, calculado desde las
    líneas (no desde contadores guardados). Solo aparecen los diarios con movimientos
    en el mes, desactivados incluidos. Una sola consulta agregada."""
    ctx = _start(user)
    period = resolve_period(date_from, date_to, ctx.today)
    rows = (
        _lines(ctx)
        .filter(
            entry__date__gte=period.date_from,
            entry__date__lte=period.date_to,
            entry__journal__company_id=ctx.company_id,
        )
        .annotate(month=TruncMonth("entry__date"))
        .values(
            "month",
            "entry__journal_id",
            "entry__journal__code",
            "entry__journal__name",
            "entry__journal__is_active",
        )
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("month", "entry__journal__code")
    )
    months: dict[datetime.date, list[CentralizationJournalRow]] = {}
    by_journal: dict[int, list] = {}
    with _exact():
        for row in rows:
            item = CentralizationJournalRow(
                journal_id=row["entry__journal_id"],
                journal_code=row["entry__journal__code"],
                journal_name=row["entry__journal__name"],
                journal_is_active=row["entry__journal__is_active"],
                debit=_amount(row["debit"]),
                credit=_amount(row["credit"]),
            )
            months.setdefault(row["month"], []).append(item)
            total = by_journal.setdefault(item.journal_id, [item, ZERO, ZERO])
            total[1] += item.debit
            total[2] += item.credit
        month_list = [
            CentralizationMonth(
                year=month.year,
                month=month.month,
                partial=_is_partial_month(month, period),
                journals=items,
                totals=DebitCredit(
                    debit=_amount(sum((i.debit for i in items), ZERO)),
                    credit=_amount(sum((i.credit for i in items), ZERO)),
                ),
            )
            for month, items in months.items()
        ]
        journal_list = sorted(
            (
                CentralizationJournalRow(
                    journal_id=item.journal_id,
                    journal_code=item.journal_code,
                    journal_name=item.journal_name,
                    journal_is_active=item.journal_is_active,
                    debit=_amount(debit),
                    credit=_amount(credit),
                )
                for item, debit, credit in by_journal.values()
            ),
            key=lambda j: j.journal_code,
        )
        totals = DebitCredit(
            debit=_amount(sum((j.debit for j in journal_list), ZERO)),
            credit=_amount(sum((j.credit for j in journal_list), ZERO)),
        )
    return CentralizationReport(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        months=month_list,
        journals=journal_list,
        totals=totals,
    )


def _is_partial_month(month_start: datetime.date, period: Period) -> bool:
    days = calendar.monthrange(month_start.year, month_start.month)[1]
    month_end = month_start.replace(day=days)
    return month_start < period.date_from or month_end > period.date_to


# --------------------------------------------------------------------------- libro mayor


@dataclass(frozen=True)
class LedgerAccount:
    id: int
    code: str
    name: str
    is_active: bool
    is_leaf: bool  # sin subcuentas: si no, el mayor incluye las de todo el subárbol


@dataclass(frozen=True)
class LedgerLine:
    entry_id: int
    entry_number: str
    registration_number: int
    fiscal_year_id: int  # el número de registro es por ejercicio (0021)
    journal_code: str
    date: datetime.date
    document_reference: str
    entry_description: str
    reversal_of_number: str | None  # número del asiento que revierte, si es una reversión
    line_no: int
    account_id: int
    account_code: str
    account_name: str
    description: str
    debit: Decimal
    credit: Decimal
    balance: Decimal  # saldo acumulado (Debe − Haber) tras esta línea, desde el inicial
    # Tercero de la línea, si lo lleva (solo lo usa la exportación CSV).
    party_id: int | None = None
    party_code: str = ""
    party_name: str = ""


@dataclass(frozen=True)
class LedgerReport:
    period: Period
    currency: str
    snapshot: Snapshot
    account: LedgerAccount
    opening_balance: Decimal  # Debe − Haber de todo lo anterior a date_from
    # Solo cuentas de las clases 6-8: Debe − Haber de su subárbol antes del 1 de enero del
    # año de date_from (parte del saldo inicial que viene de años anteriores); None si no.
    prior_year_result_balance: Decimal | None
    warning: str | None
    totals: DebitCredit  # del periodo
    closing_balance: Decimal
    page: PageInfo
    lines: list[LedgerLine]


LEDGER_ORDER = ("entry__date", "entry__registration_number", "line_no")


def general_ledger(
    *,
    user: User,
    account_id: int | None = None,
    account_code: str | None = None,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    page: int = 1,
    page_size: int = LEDGER_PAGE_SIZE,
    max_lines: int | None = None,
) -> LedgerReport:
    """Libro mayor de una cuenta (por id o por código, uno de los dos).

    Si la cuenta es de agrupación incluye las líneas de todo su subárbol (cuentas cuyo
    código empieza por el suyo) y cada línea indica su cuenta. Orden: fecha, número de
    registro y número de línea (único en la empresa).

    Saldos con signo: positivo = deudor, negativo = acreedor. El saldo acumulado de cada
    línea es el inicial más una función de ventana (``SUM(debe − haber) OVER (...)``)
    sobre TODAS las líneas del periodo, calculada por Postgres antes de LIMIT/OFFSET:
    es correcto en cualquier página sin arrastrar nada entre peticiones.

    Una cuenta de otra empresa o inexistente da ``Account.DoesNotExist`` (404 en la API,
    el mismo error en los dos casos).

    ``max_lines`` (exportación): sin paginar, como en ``general_journal``."""
    ctx = _start(user)
    if (account_id is None) == (account_code is None):
        raise ReportError(
            "Indica la cuenta por id (account) o por código (account_code), no ambos."
        )
    period = resolve_period(date_from, date_to, ctx.today)
    accounts = Account.objects.filter(company_id=ctx.company_id)
    lookup = {"pk": account_id} if account_id is not None else {"code": account_code}
    descendants = accounts.filter(code__startswith=OuterRef("code")).exclude(pk=OuterRef("pk"))
    account = accounts.annotate(has_descendants=Exists(descendants)).get(**lookup)
    lines = _lines(ctx).filter(
        account__in=_subtree_ids(ctx, account.code), entry__date__lte=period.date_to
    )
    in_period = Q(entry__date__gte=period.date_from)
    is_result = _is_result_account(account.code)
    prior_year = Q(entry__date__lt=period.date_from.replace(month=1, day=1))
    agg = lines.aggregate(
        opening=Sum(F("debit") - F("credit"), filter=~in_period, default=ZERO),
        # Antes que debit/credit: F() se resolvería con esos agregados.
        prior=Sum(F("debit") - F("credit"), filter=prior_year, default=ZERO),
        debit=Sum("debit", filter=in_period, default=ZERO),
        credit=Sum("credit", filter=in_period, default=ZERO),
        count=Count("pk", filter=in_period),
    )
    if max_lines is not None:
        _check_export_size(agg["count"], max_lines)
        info = _whole_page(agg["count"])
    else:
        info = _paginate(agg["count"], page, page_size, LEDGER_MAX_PAGE_SIZE)
    rows = _ledger_page(ctx, lines.filter(in_period), info, whole=max_lines is not None)
    with _exact():
        opening = _amount(agg["opening"])
        debit, credit = _amount(agg["debit"]), _amount(agg["credit"])
        ledger_lines = [_ledger_line(line, opening) for line in rows]
        closing = _amount(opening + debit - credit)
        prior = _amount(agg["prior"]) if is_result else None
    return LedgerReport(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        prior_year_result_balance=prior,
        warning=_prior_year_warning(prior),
        account=LedgerAccount(
            id=account.pk,
            code=account.code,
            name=account.name,
            is_active=account.is_active,
            is_leaf=not account.has_descendants,
        ),
        opening_balance=opening,
        totals=DebitCredit(debit=debit, credit=credit),
        closing_balance=closing,
        page=info,
        lines=ledger_lines,
    )


def _ledger_page(ctx: _Context, lines, info: PageInfo, *, whole: bool = False):
    """Página de líneas de un mayor (de cuenta o de tercero), en ``LEDGER_ORDER``, con el
    saldo acumulado del periodo (``running``) calculado por una función de ventana sobre
    TODAS las líneas de ``lines`` antes de LIMIT/OFFSET: correcto en cualquier página.
    ``whole`` (exportación): todas las líneas, leídas por bloques."""
    order = [F(field).asc() for field in LEDGER_ORDER]
    rows = (
        lines.filter(entry__journal__company_id=ctx.company_id)
        .select_related("entry__journal", "entry__reversal_of__journal", "account", "party")
        .annotate(
            running=Window(
                Sum(F("debit") - F("credit")),
                order_by=order,
                frame=RowRange(start=None, end=0),
            )
        )
        .order_by(*LEDGER_ORDER)
    )
    if whole:
        return rows.iterator(chunk_size=EXPORT_CHUNK_SIZE)
    return rows[info.offset : info.offset + info.page_size]


def _ledger_line(line: JournalEntryLine, opening: Decimal) -> LedgerLine:
    """Línea de un mayor con su saldo acumulado (inicial + ``running``). Llamar dentro de
    ``_exact()``."""
    entry = line.entry
    return LedgerLine(
        entry_id=line.entry_id,
        entry_number=format_entry_number(entry.journal.code, entry.year, entry.sequence_number),
        registration_number=entry.registration_number,
        fiscal_year_id=entry.fiscal_year_id,
        journal_code=entry.journal.code,
        date=entry.date,
        document_reference=entry.document_reference,
        entry_description=_report_description(entry),
        reversal_of_number=entry.reversal_of.number if entry.reversal_of_id else None,
        line_no=line.line_no,
        account_id=line.account_id,
        account_code=line.account.code,
        account_name=line.account.name,
        description=line.description,
        debit=_amount(line.debit),
        credit=_amount(line.credit),
        balance=_amount(opening + line.running),
        **_line_party(line),
    )


# ------------------------------------------------------------- balance de comprobación


@dataclass(frozen=True)
class TrialBalanceAmounts:
    """Las 6 columnas del balance de comprobación."""

    opening_debit: Decimal
    opening_credit: Decimal
    period_debit: Decimal
    period_credit: Decimal
    closing_debit: Decimal
    closing_credit: Decimal

    def __add__(self, other: TrialBalanceAmounts) -> TrialBalanceAmounts:
        return TrialBalanceAmounts(
            *(a + b for a, b in zip(self._values(), other._values(), strict=True))
        )

    def _values(self) -> tuple[Decimal, ...]:
        return (
            self.opening_debit,
            self.opening_credit,
            self.period_debit,
            self.period_credit,
            self.closing_debit,
            self.closing_credit,
        )

    def is_zero(self) -> bool:
        return not any(self._values())

    def rounded(self) -> TrialBalanceAmounts:
        return TrialBalanceAmounts(*(_amount(v) for v in self._values()))


ZERO_AMOUNTS = TrialBalanceAmounts(ZERO, ZERO, ZERO, ZERO, ZERO, ZERO)


@dataclass(frozen=True)
class TrialBalanceRow:
    account_id: int
    code: str
    name: str
    level: int  # número de dígitos del código (lo que limita ``max_level``)
    depth: int  # profundidad en el árbol por prefijo (1 = sin cuenta padre)
    is_leaf: bool  # sin subcuentas
    is_active: bool
    allows_posting: bool
    amounts: TrialBalanceAmounts


@dataclass(frozen=True)
class TrialBalanceReport:
    period: Period
    currency: str
    snapshot: Snapshot
    # Debe − Haber de las clases 6-8 antes del 1 de enero del año de date_from.
    prior_year_result_balance: Decimal
    warning: str | None
    include_zero: bool
    max_level: int | None
    rows: list[TrialBalanceRow]
    totals: TrialBalanceAmounts
    # Cuentas contabilizadas con saldo inicial o líneas en el periodo; no depende de
    # ``max_level`` ni de ``include_zero`` (KPI de la pantalla).
    accounts_with_movement: int


def trial_balance(
    *,
    user: User,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    include_zero: bool = False,
    max_level: int | None = None,
    max_lines: int | None = None,
) -> TrialBalanceReport:
    """Balance de comprobación de 6 columnas (decisiones del usuario):

    - Saldo inicial (todo lo anterior a ``date_from``; aún no hay ejercicios) y saldo
      final, NETOS: Debe − Haber en la columna deudora si es positivo y en la acreedora
      si es negativo.
    - Movimientos del periodo: suma del Debe y suma del Haber, netos de stornos (un
      storno resta en su propia columna, migración 0021; puede dar una columna negativa
      en un periodo con solo correcciones. POR VERIFICAR, segunda consulta 1.4 y 1.8).
    - Por defecto solo las cuentas con saldo inicial ≠ 0 o con movimientos en el
      periodo (una de agrupación, si alguna de su subárbol lo cumple);
      ``include_zero=True`` muestra todo el plan.
    - Todos los niveles, ordenados por código. ``max_level`` = número máximo de DÍGITOS
      del código (``max_level=2`` muestra las clases y las cuentas de 2 dígitos).

    SUBTOTALES DE LAS CUENTAS DE AGRUPACIÓN (POR VERIFICAR, a revisar por
    ``contador-revisor``): cada columna de una cuenta de agrupación es la SUMA DE ESA
    COLUMNA en las cuentas con movimientos de su subárbol, NO el neto del grupo. Por
    ejemplo, el saldo deudor final de la clase 6 es la suma de los saldos deudores de sus
    cuentas, y su saldo acreedor la suma de los acreedores; si una subcuenta es deudora
    y otra acreedora, la clase muestra importes en las dos columnas. Así los subtotales
    cuadran con las filas de detalle y con los totales. Si la norma o la práctica local
    pidiera el saldo neto por grupo, solo cambia este cálculo.

    Sin doble cómputo: los importes salen de las líneas, agregados por la cuenta en que
    se contabilizaron, y cada cuenta se suma una vez en sí misma y una vez en cada
    cuenta de su cadena de prefijos. Los TOTALES salen solo de esas cuentas con
    movimientos (hojas), nunca sumando filas de niveles; no dependen de ``max_level``.

    Invariantes (probados): total Debe del periodo = SUM(debit) de las líneas del
    periodo = total Haber del periodo; total inicial deudor = acreedor; total final
    deudor = acreedor.

    ``max_lines`` (exportación): si salen más filas, ``ReportTooLargeError``. El balance
    no se pagina: las filas están acotadas por el plan de cuentas de la empresa."""
    ctx = _start(user)
    period = resolve_period(date_from, date_to, ctx.today)
    if not isinstance(include_zero, bool):
        raise ReportError("include_zero debe ser verdadero o falso.")
    if max_level is not None and not (
        isinstance(max_level, int)
        and not isinstance(max_level, bool)
        and 1 <= max_level <= MAX_ACCOUNT_LEVEL
    ):
        raise ReportError(f"max_level debe ser un número entre 1 y {MAX_ACCOUNT_LEVEL}.")

    in_period = Q(entry__date__gte=period.date_from)
    prior_year = Q(entry__date__lt=period.date_from.replace(month=1, day=1))
    sums = (
        _lines(ctx)
        .filter(entry__date__lte=period.date_to)
        .values("account_id")
        .annotate(
            opening=Sum(F("debit") - F("credit"), filter=~in_period, default=ZERO),
            # Antes que debit/credit: F() se resolvería con esos agregados.
            prior=Sum(F("debit") - F("credit"), filter=prior_year, default=ZERO),
            debit=Sum("debit", filter=in_period, default=ZERO),
            credit=Sum("credit", filter=in_period, default=ZERO),
            # Líneas del periodo: con storno, una cuenta cuyos movimientos se anulan
            # suma 0 en las dos columnas y sigue teniendo movimientos.
            moves=Count("id", filter=in_period),
        )
        .order_by()
    )
    accounts = list(
        Account.objects.filter(company_id=ctx.company_id)
        .order_by("code")
        .values("id", "code", "name", "is_active", "allows_posting")
    )
    by_code = {a["code"]: a for a in accounts}
    code_by_id = {a["id"]: a["code"] for a in accounts}

    def ancestors(code: str) -> list[str]:
        """Prefijos propios del código que son cuentas existentes."""
        return [code[:i] for i in range(1, len(code)) if code[:i] in by_code]

    subtotals: dict[str, TrialBalanceAmounts] = {}
    active: set[str] = set()  # cuentas con saldo inicial o movimientos en su subárbol
    totals = ZERO_AMOUNTS
    prior_year_result = ZERO
    accounts_with_movement = 0
    with _exact():
        for row in sums:
            opening = row["opening"]
            closing = opening + row["debit"] - row["credit"]
            start, end = _split(opening), _split(closing)
            amounts = TrialBalanceAmounts(
                opening_debit=start.debit,
                opening_credit=start.credit,
                period_debit=row["debit"],
                period_credit=row["credit"],
                closing_debit=end.debit,
                closing_credit=end.credit,
            )
            totals += amounts
            code = code_by_id[row["account_id"]]
            if _is_result_account(code):
                prior_year_result += row["prior"]
            moved = opening != ZERO or row["moves"] > 0
            if moved:
                accounts_with_movement += 1
            for target in [*ancestors(code), code]:
                subtotals[target] = subtotals.get(target, ZERO_AMOUNTS) + amounts
                if moved:
                    active.add(target)

        has_children = {prefix for code in by_code for prefix in ancestors(code)}
        rows = [
            TrialBalanceRow(
                account_id=a["id"],
                code=a["code"],
                name=a["name"],
                level=len(a["code"]),
                depth=len(ancestors(a["code"])) + 1,
                is_leaf=a["code"] not in has_children,
                is_active=a["is_active"],
                allows_posting=a["allows_posting"],
                amounts=subtotals.get(a["code"], ZERO_AMOUNTS).rounded(),
            )
            for a in accounts
            if (include_zero or a["code"] in active)
            and (max_level is None or len(a["code"]) <= max_level)
        ]
        totals = totals.rounded()
        prior_year_result = _amount(prior_year_result)
    if max_lines is not None:
        _check_export_size(len(rows), max_lines)
    return TrialBalanceReport(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        prior_year_result_balance=prior_year_result,
        warning=_prior_year_warning(prior_year_result),
        include_zero=include_zero,
        max_level=max_level,
        rows=rows,
        totals=totals,
        accounts_with_movement=accounts_with_movement,
    )


# ------------------------------------------------------------- informes por tercero

# Mayor auxiliar: se pagina por líneas, como el mayor. Balance auxiliar: por terceros.
PARTY_LEDGER_PAGE_SIZE = LEDGER_PAGE_SIZE
PARTY_LEDGER_MAX_PAGE_SIZE = LEDGER_MAX_PAGE_SIZE
PARTY_BALANCE_PAGE_SIZE = 100
PARTY_BALANCE_MAX_PAGE_SIZE = 500


@dataclass(frozen=True)
class ReportParty:
    id: int
    code: str
    name: str
    tax_id: str
    is_customer: bool
    is_supplier: bool
    is_active: bool


_PARTY_FIELDS = ("id", "code", "name", "tax_id", "is_customer", "is_supplier", "is_active")


def _report_party(values: dict) -> ReportParty:
    return ReportParty(**{field: values[field] for field in _PARTY_FIELDS})


@dataclass(frozen=True)
class PartyLedgerReport:
    period: Period
    currency: str
    snapshot: Snapshot
    party: ReportParty
    account: LedgerAccount | None  # filtro de cuenta (con su subárbol), si se indicó
    opening_balance: Decimal  # Debe − Haber del tercero antes de date_from
    totals: DebitCredit  # del periodo
    closing_balance: Decimal
    page: PageInfo
    lines: list[LedgerLine]


def party_ledger(
    *,
    user: User,
    party_id: int,
    account_id: int | None = None,
    account_code: str | None = None,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    page: int = 1,
    page_size: int = PARTY_LEDGER_PAGE_SIZE,
) -> PartyLedgerReport:
    """Mayor auxiliar de un tercero (función 5): sus líneas en todas las cuentas o, si se
    indica una cuenta (por id o por código, no ambos), en esa cuenta y su subárbol.

    Mismas reglas que el mayor (``general_ledger``): foto fija, saldo inicial = todo lo
    anterior a ``date_from``, saldo acumulado con función de ventana (correcto en
    cualquier página), saldos con signo (positivo = deudor), orden por fecha, número de
    registro y línea. Incluye reversiones y cuentas o terceros desactivados.

    Un tercero o una cuenta (por id) de otra empresa o inexistentes dan ``DoesNotExist``
    (404 en la API, el mismo error en los dos casos). Un ``account_code`` que no existe
    en la empresa activa da ``ReportError`` (400)."""
    ctx = _start(user)
    if account_id is not None and account_code is not None:
        raise ReportError(
            "Indica la cuenta por id (account) o por código (account_code), no ambos."
        )
    period = resolve_period(date_from, date_to, ctx.today)
    party = Party.objects.filter(company_id=ctx.company_id).values(*_PARTY_FIELDS).get(pk=party_id)
    lines = _lines(ctx).filter(
        party_id=party["id"],
        party__company_id=ctx.company_id,
        entry__date__lte=period.date_to,
    )
    account = None
    if account_id is not None or account_code is not None:
        accounts = Account.objects.filter(company_id=ctx.company_id)
        lookup = {"pk": account_id} if account_id is not None else {"code": account_code}
        descendants = accounts.filter(code__startswith=OuterRef("code")).exclude(pk=OuterRef("pk"))
        found = accounts.annotate(has_descendants=Exists(descendants)).filter(**lookup).first()
        if found is None:
            if account_id is not None:
                raise Account.DoesNotExist  # 404, como un tercero inexistente
            # Por código: el código lo escribe el usuario; un error claro (400), no 404.
            raise ReportError(f"No existe ninguna cuenta con el código {account_code}.")
        account = LedgerAccount(
            id=found.pk,
            code=found.code,
            name=found.name,
            is_active=found.is_active,
            is_leaf=not found.has_descendants,
        )
        lines = lines.filter(account__in=_subtree_ids(ctx, found.code))
    in_period = Q(entry__date__gte=period.date_from)
    agg = lines.aggregate(
        opening=Sum(F("debit") - F("credit"), filter=~in_period, default=ZERO),
        debit=Sum("debit", filter=in_period, default=ZERO),
        credit=Sum("credit", filter=in_period, default=ZERO),
        count=Count("pk", filter=in_period),
    )
    info = _paginate(agg["count"], page, page_size, PARTY_LEDGER_MAX_PAGE_SIZE)
    rows = _ledger_page(ctx, lines.filter(in_period), info)
    with _exact():
        opening = _amount(agg["opening"])
        debit, credit = _amount(agg["debit"]), _amount(agg["credit"])
        ledger_lines = [_ledger_line(line, opening) for line in rows]
        closing = _amount(opening + debit - credit)
    return PartyLedgerReport(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        party=_report_party(party),
        account=account,
        opening_balance=opening,
        totals=DebitCredit(debit=debit, credit=credit),
        closing_balance=closing,
        page=info,
        lines=ledger_lines,
    )


@dataclass(frozen=True)
class PartyBalanceAccountRow:
    account_id: int
    code: str
    name: str
    amounts: TrialBalanceAmounts


@dataclass(frozen=True)
class PartyBalanceRow:
    party: ReportParty
    accounts: list[PartyBalanceAccountRow]  # por código de cuenta
    totals: TrialBalanceAmounts  # suma de cada columna de sus cuentas (sin compensar)


@dataclass(frozen=True)
class PartyBalanceReport:
    period: Period
    currency: str
    snapshot: Snapshot
    account_code: str | None
    party_id: int | None
    is_customer: bool | None
    is_supplier: bool | None
    include_zero: bool
    page: PageInfo
    rows: list[PartyBalanceRow]  # solo la página
    totals: TrialBalanceAmounts  # de todos los terceros del informe, no solo de la página
    # Solo con ``account_code``: líneas SIN tercero de esas cuentas (cuentas que no exigen
    # tercero dentro del prefijo). Totales del balance auxiliar + esto = balance de
    # comprobación de esas cuentas (en movimientos y en saldo neto).
    without_party: TrialBalanceAmounts | None


def _amounts(opening: Decimal, debit: Decimal, credit: Decimal) -> TrialBalanceAmounts:
    """Las 6 columnas de un saldo: inicial y final NETOS (en la columna deudora o en la
    acreedora), movimientos del periodo netos de stornos. Llamar dentro de ``_exact()``."""
    start, end = _split(opening), _split(opening + debit - credit)
    return TrialBalanceAmounts(
        opening_debit=start.debit,
        opening_credit=start.credit,
        period_debit=debit,
        period_credit=credit,
        closing_debit=end.debit,
        closing_credit=end.credit,
    )


def party_balance(
    *,
    user: User,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    account_code: str | None = None,
    party: int | None = None,
    is_customer: bool | None = None,
    is_supplier: bool | None = None,
    include_zero: bool = False,
    page: int = 1,
    page_size: int = PARTY_BALANCE_PAGE_SIZE,
) -> PartyBalanceReport:
    """Balance auxiliar por tercero (función 5): para cada tercero y cada cuenta en la que
    tiene líneas, las 6 columnas del balance de comprobación (saldo inicial y final netos
    POR TERCERO Y CUENTA, movimientos del periodo netos de stornos).

    - ``account_code``: prefijo de código (p. ej. ``411``): cuentas cuyo código empieza
      por él. ``is_customer`` / ``is_supplier``: filtran por las marcas del tercero.
    - ``party``: id de un solo tercero de la empresa activa (si no existe en ella,
      ``ReportError``: el mismo error para uno inexistente y uno de otra empresa). Con
      él, los totales son los de ese tercero y ``without_party`` es None (la conciliación
      con el balance de comprobación solo vale sin filtros de tercero).
    - Por defecto solo los pares (tercero, cuenta) con saldo inicial ≠ 0 o movimientos en
      el periodo; ``include_zero=True`` muestra además los que quedan a cero y los
      terceros del filtro sin ninguna línea (sin cuentas).
    - Orden por razón social y id; paginado por terceros. Los totales son de todo el
      informe, no de la página.

    CONCILIACIÓN CON EL BALANCE DE COMPROBACIÓN (probada): sin filtros de tercero, los
    movimientos del periodo (Debe y Haber) y los saldos NETOS (inicial y final, deudor −
    acreedor) de los totales, más ``without_party``, son los del balance de comprobación
    para esas cuentas. Las columnas deudora y acreedora de los saldos pueden ser mayores
    que las del balance de comprobación: aquí no se compensan los saldos de terceros
    distintos (un cliente deudor y otro con anticipo, acreedor), que el balance de la
    cuenta colectiva sí compensa (principio de no compensación, reclasificación tipo 419:
    POR VERIFICAR, ver ARCHITECTURE.md, M3)."""
    ctx = _start(user)
    period = resolve_period(date_from, date_to, ctx.today)
    for name, flag in (
        ("is_customer", is_customer),
        ("is_supplier", is_supplier),
        ("include_zero", include_zero),
    ):
        if flag is not None and not isinstance(flag, bool):
            raise ReportError(f"{name} debe ser verdadero o falso.")
    if account_code is not None and (
        not isinstance(account_code, str)
        or not account_code.isascii()
        or not account_code.isdigit()
        or len(account_code) > MAX_ACCOUNT_LEVEL
    ):
        raise ReportError("El prefijo de cuenta (account_code) solo puede contener dígitos.")
    if party is not None and (
        not isinstance(party, int)
        or isinstance(party, bool)
        or not Party.objects.filter(company_id=ctx.company_id, pk=party).exists()
    ):
        raise ReportError("El tercero indicado no existe.")

    in_period = Q(entry__date__gte=period.date_from)
    columns = {
        "opening": Sum(F("debit") - F("credit"), filter=~in_period, default=ZERO),
        "debit": Sum("debit", filter=in_period, default=ZERO),
        "credit": Sum("credit", filter=in_period, default=ZERO),
        # Líneas del periodo (storno: movimientos que se anulan siguen contando).
        "moves": Count("id", filter=in_period),
    }
    base = _lines(ctx).filter(entry__date__lte=period.date_to)
    if account_code is not None:
        base = base.filter(account__in=_subtree_ids(ctx, account_code))
    party_filter = {
        name: flag
        for name, flag in (("is_customer", is_customer), ("is_supplier", is_supplier))
        if flag is not None
    }
    if party is not None:
        party_filter["id"] = party
    sums = (
        base.filter(party__isnull=False, party__company_id=ctx.company_id)
        .filter(**{f"party__{name}": flag for name, flag in party_filter.items()})
        .values("party_id", "account_id")
        .annotate(**columns)
        .order_by()
    )
    by_party: dict[int, list[tuple[int, TrialBalanceAmounts]]] = {}
    totals = ZERO_AMOUNTS
    with _exact():
        for row in sums:
            amounts = _amounts(row["opening"], row["debit"], row["credit"])
            totals += amounts
            if include_zero or not (row["opening"] == ZERO and row["moves"] == 0):
                by_party.setdefault(row["party_id"], []).append((row["account_id"], amounts))
        without_party = None
        if account_code is not None and party is None:
            rest = base.filter(party__isnull=True).aggregate(**columns)
            without_party = _amounts(rest["opening"], rest["debit"], rest["credit"]).rounded()
        totals = totals.rounded()

    parties = Party.objects.filter(company_id=ctx.company_id, **party_filter)
    if not include_zero:
        parties = parties.filter(pk__in=list(by_party))
    party_rows = list(parties.order_by("name", "id").values(*_PARTY_FIELDS))
    info = _paginate(len(party_rows), page, page_size, PARTY_BALANCE_MAX_PAGE_SIZE)
    page_rows = party_rows[info.offset : info.offset + info.page_size]
    account_ids = {account_id for p in page_rows for account_id, _ in by_party.get(p["id"], [])}
    accounts = {
        a["id"]: a
        for a in Account.objects.filter(company_id=ctx.company_id, pk__in=account_ids).values(
            "id", "code", "name"
        )
    }
    rows = []
    with _exact():
        for p in page_rows:
            items = sorted(
                (
                    PartyBalanceAccountRow(
                        account_id=account_id,
                        code=accounts[account_id]["code"],
                        name=accounts[account_id]["name"],
                        amounts=amounts.rounded(),
                    )
                    for account_id, amounts in by_party.get(p["id"], [])
                ),
                key=lambda item: item.code,
            )
            subtotal = ZERO_AMOUNTS
            for item in items:
                subtotal += item.amounts
            rows.append(
                PartyBalanceRow(party=_report_party(p), accounts=items, totals=subtotal.rounded())
            )
    return PartyBalanceReport(
        period=period,
        currency=ctx.currency,
        snapshot=ctx.snapshot,
        account_code=account_code,
        party_id=party,
        is_customer=is_customer,
        is_supplier=is_supplier,
        include_zero=include_zero,
        page=info,
        rows=rows,
        totals=totals,
        without_party=without_party,
    )
