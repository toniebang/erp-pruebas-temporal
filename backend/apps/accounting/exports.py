"""Exportación a CSV de los informes contables (decisión del usuario): libro diario
general, libro mayor de una cuenta y balance de comprobación.

Reglas:
- Se genera en el servidor y es COMPLETA: todo el periodo pedido, sin paginar, con los
  mismos parámetros, filtros, orden, permisos por rol, empresa activa y foto fija
  (``last_posting_number``) que el informe JSON. Los datos salen de las MISMAS
  funciones de ``apps.accounting.reports`` (parámetro ``max_lines``): aquí no hay
  lógica contable, solo formato.
- Tope técnico: ``EXPORT_MAX_LINES`` líneas de datos (líneas de asiento en el diario y
  el mayor, filas en el balance). Se comprueba con un recuento ANTES de leer las filas;
  si se supera, ``ReportTooLargeError`` (400, ``code="export_too_large"``). 50 000
  líneas son varios años de una pyme (unas 10 000 a 30 000 líneas al año), caben de
  sobra en Excel (1 048 576 filas) y acotan la memoria del proceso (las filas se leen
  por bloques, pero el CSV se arma entero: unos 10-15 MB en el peor caso) y el tiempo,
  que además corta ``REPORT_STATEMENT_TIMEOUT``.
- Formato pensado para Excel en español y francés (en todos los idiomas igual): UTF-8
  con BOM, separador ``;``, saltos de línea ``\\r\\n``, comillas según RFC 4180 (solo
  cuando la celda lleva ``;``, comillas o saltos de línea; las comillas se doblan).
  Importes exactos desde ``Decimal`` (nunca ``float``) con los decimales de la moneda
  base, coma decimal y sin separador de miles; los stornos, con signo menos. Fechas
  ``DD/MM/AAAA``.
- Inyección de fórmulas (CSV injection): toda celda de TEXTO que empiece por ``=``,
  ``+``, ``-``, ``@``, tabulador o retorno de carro lleva delante un apóstrofo. Se aplica
  a todos los textos (datos del usuario y también los del sistema, por si acaso); los
  importes, fechas y números enteros que genera este módulo no se tocan (un importe
  negativo sigue siendo un número para Excel).
- Cabecera de metadatos (empresa y NIF, informe, periodo, moneda, filtros, fecha y hora
  de generación en Africa/Malabo, foto fija y el aviso de documento de trabajo), una
  fila en blanco y la tabla con su fila de encabezados.
- Idioma (``es`` por defecto, ``fr``, ``en``): encabezados y metadatos; los datos van
  tal cual. Las traducciones francesa e inglesa están POR VERIFICAR (no las ha revisado
  un contador ni un traductor).
- Auditoría: cada exportación deja un registro (``AuditAction.EXPORT``, objeto: la
  empresa) con informe, periodo, filtros, idioma, foto fija y número de filas, en la
  misma transacción que la lectura.
"""

from __future__ import annotations

import csv
import datetime
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings

from apps.core import audit
from apps.core.models import AuditAction, Company, User
from apps.core.tenancy import require_current_company_id

from . import reports
from .models import FiscalYear

# Tope de líneas de datos por exportación (justificación en la cabecera del módulo).
EXPORT_MAX_LINES = 50_000

LANGUAGES = ("es", "fr", "en")
DEFAULT_LANGUAGE = "es"

DELIMITER = ";"
LINE_TERMINATOR = "\r\n"
BOM = "﻿"
DATE_FORMAT = "%d/%m/%Y"
DATETIME_FORMAT = "%d/%m/%Y %H:%M:%S"
# Primeros caracteres que una hoja de cálculo puede interpretar como fórmula.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

REPORT_JOURNAL = "general_journal"
REPORT_LEDGER = "ledger"
REPORT_TRIAL_BALANCE = "trial_balance"
REPORT_STATEMENTS = "financial_statements"  # PDF y Excel: ``statement_exports``

# Parte del nombre del archivo por informe e idioma (solo ASCII).
FILENAME_SLUGS = {
    REPORT_JOURNAL: {"es": "libro-diario", "fr": "journal-general", "en": "general-journal"},
    REPORT_LEDGER: {"es": "libro-mayor", "fr": "grand-livre", "en": "general-ledger"},
    REPORT_TRIAL_BALANCE: {
        "es": "balance-comprobacion",
        "fr": "balance-generale",
        "en": "trial-balance",
    },
    REPORT_STATEMENTS: {
        "es": "estados-financieros",
        "fr": "etats-financiers",
        "en": "financial-statements",
    },
}
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")

# Textos fijos por idioma. Francés e inglés: POR VERIFICAR.
TEXTS: dict[str, dict[str, str]] = {
    "es": {
        REPORT_JOURNAL: "Libro diario general",
        REPORT_LEDGER: "Libro mayor",
        REPORT_TRIAL_BALANCE: "Balance de comprobación",
        "company": "Empresa",
        "tax_id": "NIF",
        "report": "Informe",
        "period": "Periodo",
        "period_value": "{date_from} - {date_to}",
        "currency": "Moneda",
        "generated_at": "Generado",
        "snapshot": "Foto fija",
        "snapshot_value": "Incluye hasta el nº {n} de la numeración general",
        "notice": "Aviso",
        "notice_value": (
            "Documento de trabajo: no es el libro legal. Los borradores no se incluyen."
        ),
        "order": "Orden",
        "order_date": "Por fecha",
        "order_registration": "Por ejercicio y número de registro",
        "account_filter": "Cuenta",
        "balances": "Saldos",
        "balances_value": "positivo = deudor, negativo = acreedor",
        "include_zero": "Cuentas sin saldo ni movimientos",
        "max_level": "Nivel máximo (dígitos)",
        "all_levels": "Todos",
        "yes": "Sí",
        "no": "No",
        "warning": "Advertencia",
        "prior_year_warning": reports.PRIOR_YEAR_RESULT_WARNING,
        # Columnas
        "date": "Fecha",
        "registration_number": "Nº de registro",
        "fiscal_year": "Ejercicio",
        "entry_number": "Nº de asiento",
        "journal": "Diario",
        "document_reference": "Justificante",
        "entry_description": "Concepto",
        "line_description": "Concepto de la línea",
        "account_code": "Cuenta",
        "account_name": "Nombre de la cuenta",
        "party_code": "Código del tercero",
        "party_name": "Tercero",
        "debit": "Debe",
        "credit": "Haber",
        "balance": "Saldo",
        "reversal_of": "Storno de",
        "code": "Código",
        "name": "Nombre",
        "level": "Nivel",
        "opening_debit": "Saldo inicial deudor",
        "opening_credit": "Saldo inicial acreedor",
        "period_debit": "Movimientos Debe",
        "period_credit": "Movimientos Haber",
        "closing_debit": "Saldo final deudor",
        "closing_credit": "Saldo final acreedor",
        # Filas de totales
        "total": "Total",
        "opening_balance": "Saldo inicial",
        "period_total": "Total del periodo",
        "closing_balance": "Saldo final",
    },
    "fr": {
        REPORT_JOURNAL: "Journal général",
        REPORT_LEDGER: "Grand livre",
        REPORT_TRIAL_BALANCE: "Balance générale",
        "company": "Société",
        "tax_id": "NIF",
        "report": "Rapport",
        "period": "Période",
        "period_value": "{date_from} - {date_to}",
        "currency": "Devise",
        "generated_at": "Généré le",
        "snapshot": "Instantané",
        "snapshot_value": "Inclut jusqu’au n° {n} de la numérotation générale",
        "notice": "Avertissement",
        "notice_value": (
            "Document de travail : ce n’est pas le livre légal. Les brouillons ne sont pas inclus."
        ),
        "order": "Ordre",
        "order_date": "Par date",
        "order_registration": "Par exercice et numéro d’enregistrement",
        "account_filter": "Compte",
        "balances": "Soldes",
        "balances_value": "positif = débiteur, négatif = créditeur",
        "include_zero": "Comptes sans solde ni mouvements",
        "max_level": "Niveau maximal (chiffres)",
        "all_levels": "Tous",
        "yes": "Oui",
        "no": "Non",
        "warning": "Attention",
        "prior_year_warning": (
            "Inclut des résultats d’exercices antérieurs non clôturés ; les soldes "
            "des classes 6 à 8 ne sont pas le résultat de l’exercice."
        ),
        "date": "Date",
        "registration_number": "N° d’enregistrement",
        "fiscal_year": "Exercice",
        "entry_number": "N° d’écriture",
        "journal": "Journal",
        "document_reference": "Pièce justificative",
        "entry_description": "Libellé",
        "line_description": "Libellé de la ligne",
        "account_code": "Compte",
        "account_name": "Intitulé du compte",
        "party_code": "Code du tiers",
        "party_name": "Tiers",
        "debit": "Débit",
        "credit": "Crédit",
        "balance": "Solde",
        "reversal_of": "Extourne de",
        "code": "Code",
        "name": "Intitulé",
        "level": "Niveau",
        "opening_debit": "Solde initial débiteur",
        "opening_credit": "Solde initial créditeur",
        "period_debit": "Mouvements débit",
        "period_credit": "Mouvements crédit",
        "closing_debit": "Solde final débiteur",
        "closing_credit": "Solde final créditeur",
        "total": "Total",
        "opening_balance": "Solde initial",
        "period_total": "Total de la période",
        "closing_balance": "Solde final",
    },
    "en": {
        REPORT_JOURNAL: "General journal",
        REPORT_LEDGER: "General ledger",
        REPORT_TRIAL_BALANCE: "Trial balance",
        "company": "Company",
        "tax_id": "Tax ID (NIF)",
        "report": "Report",
        "period": "Period",
        "period_value": "{date_from} - {date_to}",
        "currency": "Currency",
        "generated_at": "Generated",
        "snapshot": "Snapshot",
        "snapshot_value": "Includes up to no. {n} of the general posting sequence",
        "notice": "Notice",
        "notice_value": "Working document: not the legal book. Drafts are not included.",
        "order": "Order",
        "order_date": "By date",
        "order_registration": "By fiscal year and registration number",
        "account_filter": "Account",
        "balances": "Balances",
        "balances_value": "positive = debit, negative = credit",
        "include_zero": "Accounts without balance or movements",
        "max_level": "Maximum level (digits)",
        "all_levels": "All",
        "yes": "Yes",
        "no": "No",
        "warning": "Warning",
        "prior_year_warning": (
            "Includes results of prior fiscal years not yet closed; the balances of "
            "classes 6 to 8 are not the result of the fiscal year."
        ),
        "date": "Date",
        "registration_number": "Registration no.",
        "fiscal_year": "Fiscal year",
        "entry_number": "Entry no.",
        "journal": "Journal",
        "document_reference": "Supporting document",
        "entry_description": "Description",
        "line_description": "Line description",
        "account_code": "Account",
        "account_name": "Account name",
        "party_code": "Party code",
        "party_name": "Party",
        "debit": "Debit",
        "credit": "Credit",
        "balance": "Balance",
        "reversal_of": "Reversal of",
        "code": "Code",
        "name": "Name",
        "level": "Level",
        "opening_debit": "Opening debit balance",
        "opening_credit": "Opening credit balance",
        "period_debit": "Period debit",
        "period_credit": "Period credit",
        "closing_debit": "Closing debit balance",
        "closing_credit": "Closing credit balance",
        "total": "Total",
        "opening_balance": "Opening balance",
        "period_total": "Period total",
        "closing_balance": "Closing balance",
    },
}

JOURNAL_COLUMNS = (
    "date",
    "registration_number",
    "fiscal_year",
    "entry_number",
    "journal",
    "document_reference",
    "entry_description",
    "account_code",
    "account_name",
    "party_code",
    "party_name",
    "line_description",
    "debit",
    "credit",
    "reversal_of",
)
LEDGER_COLUMNS = (
    "date",
    "registration_number",
    "fiscal_year",
    "entry_number",
    "journal",
    "document_reference",
    "entry_description",
    "account_code",
    "account_name",
    "party_code",
    "party_name",
    "line_description",
    "debit",
    "credit",
    "balance",
    "reversal_of",
)
AMOUNT_COLUMNS = (
    "opening_debit",
    "opening_credit",
    "period_debit",
    "period_credit",
    "closing_debit",
    "closing_credit",
)
TRIAL_BALANCE_COLUMNS = ("code", "name", "level", *AMOUNT_COLUMNS)


class Value(str):
    """Celda generada por este módulo (importe, fecha, entero): no se neutraliza."""


@dataclass(frozen=True)
class ExportFile:
    filename: str
    content: bytes
    rows: int  # filas de datos (sin metadatos, encabezados ni totales)
    content_type: str = "text/csv; charset=utf-8"


# ------------------------------------------------------------------------ formato


def text_cell(value) -> str:
    """Celda de texto, neutralizada contra la inyección de fórmulas."""
    if value is None:
        return ""
    value = str(value)
    if value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def amount_cell(value: Decimal, currency: str) -> Value:
    """Importe exacto con los decimales de la moneda, coma decimal, sin miles."""
    return Value(reports.format_amount(value, currency).replace(".", ","))


def date_cell(value: datetime.date | None) -> Value:
    return Value("" if value is None else value.strftime(DATE_FORMAT))


def int_cell(value: int | None) -> Value:
    return Value("" if value is None else str(int(value)))


def _cell(value) -> str:
    return value if isinstance(value, Value) else text_cell(value)


def render(rows: Iterable[list]) -> bytes:
    """CSV con BOM, ``;``, ``\\r\\n`` y comillas RFC 4180."""
    buffer = io.StringIO()
    buffer.write(BOM)
    writer = csv.writer(
        buffer,
        delimiter=DELIMITER,
        quotechar='"',
        doublequote=True,
        quoting=csv.QUOTE_MINIMAL,
        lineterminator=LINE_TERMINATOR,
    )
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return buffer.getvalue().encode("utf-8")


def filename(
    subdomain: str,
    report: str,
    language: str,
    period: reports.Period,
    extra: str = "",
    extension: str = "csv",
) -> str:
    """``<empresa>_<informe>[-<cuenta>]_<desde>_<hasta>.<ext>``, solo ASCII seguro."""
    parts = [
        subdomain,
        FILENAME_SLUGS[report][language] + (f"-{extra}" if extra else ""),
        period.date_from.isoformat(),
        period.date_to.isoformat(),
    ]
    return SAFE_FILENAME_RE.sub("", "_".join(parts)) + f".{extension}"


# ------------------------------------------------------------------------ comunes


@dataclass(frozen=True)
class _Company:
    name: str
    tax_id: str
    subdomain: str


def current_company() -> _Company:
    values = Company.objects.values("name", "tax_id", "subdomain").get(
        pk=require_current_company_id()
    )
    return _Company(**values)


def _fiscal_year_labels() -> dict[int, str]:
    """Etiqueta de cada ejercicio de la empresa activa: ``2026`` o ``2025-2026`` (primer
    ejercicio largo)."""
    labels = {}
    for fy in FiscalYear.objects.filter(company_id=require_current_company_id()).values(
        "id", "start_date", "end_date"
    ):
        start, end = fy["start_date"].year, fy["end_date"].year
        labels[fy["id"]] = str(start) if start == end else f"{start}-{end}"
    return labels


def _metadata(
    texts: dict[str, str], company: _Company, report_key: str, report, extra=()
) -> list[list]:
    generated = report.snapshot.generated_at.astimezone(ZoneInfo(settings.TIME_ZONE))
    period = texts["period_value"].format(
        date_from=report.period.date_from.strftime(DATE_FORMAT),
        date_to=report.period.date_to.strftime(DATE_FORMAT),
    )
    rows = [
        [texts["company"], company.name],
        [texts["tax_id"], company.tax_id],
        [texts["report"], texts[report_key]],
        [texts["period"], Value(period)],
        [texts["currency"], report.currency],
        *extra,
        [
            texts["generated_at"],
            Value(f"{generated.strftime(DATETIME_FORMAT)} ({settings.TIME_ZONE})"),
        ],
        [
            texts["snapshot"],
            texts["snapshot_value"].format(n=report.snapshot.last_posting_number),
        ],
        [texts["notice"], texts["notice_value"]],
    ]
    if getattr(report, "warning", None):
        rows.append([texts["warning"], texts["prior_year_warning"]])
    return [*rows, []]


def record_export(
    *,
    user: User,
    report_key: str,
    report,
    filters: dict,
    language: str,
    rows: int,
    file_format: str = "csv",
) -> None:
    company_id = require_current_company_id()
    audit.record(
        action=AuditAction.EXPORT,
        obj=Company.objects.get(pk=company_id),
        user=user,
        changes={
            "report": report_key,
            "format": file_format,
            "date_from": report.period.date_from.isoformat(),
            "date_to": report.period.date_to.isoformat(),
            "filters": filters,
            "language": language,
            "last_posting_number": report.snapshot.last_posting_number,
            "rows": rows,
        },
    )


def _check_language(language: str) -> None:
    if language not in LANGUAGES:
        raise reports.ReportError(
            "Idioma no válido: usa es, fr o en.", code="invalid_choice", field="language"
        )


# ------------------------------------------------------------------------ informes


def general_journal_csv(
    *,
    user: User,
    language: str = DEFAULT_LANGUAGE,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    order: str = reports.ORDER_DATE,
) -> ExportFile:
    """Libro diario general: una fila por línea de asiento, en el orden del informe, y
    una fila final de totales (Debe y Haber de todo el periodo)."""
    _check_language(language)
    report = reports.general_journal(
        user=user, date_from=date_from, date_to=date_to, order=order, max_lines=EXPORT_MAX_LINES
    )
    texts, currency = TEXTS[language], report.currency
    company, years = current_company(), _fiscal_year_labels()
    order_text = texts["order_date" if report.order == reports.ORDER_DATE else "order_registration"]
    rows = _metadata(texts, company, REPORT_JOURNAL, report, [[texts["order"], order_text]])
    rows.append([texts[column] for column in JOURNAL_COLUMNS])
    count = 0
    for entry in report.entries:
        for line in entry.lines:
            rows.append(
                [
                    date_cell(entry.date),
                    int_cell(entry.registration_number),
                    years.get(entry.fiscal_year_id, ""),
                    entry.number,
                    entry.journal_code,
                    entry.document_reference,
                    entry.description,
                    line.account_code,
                    line.account_name,
                    line.party_code,
                    line.party_name,
                    line.description,
                    amount_cell(line.debit, currency),
                    amount_cell(line.credit, currency),
                    entry.reversal_of_number or "",
                ]
            )
            count += 1
    total = [""] * len(JOURNAL_COLUMNS)
    total[0] = texts["total"]
    total[JOURNAL_COLUMNS.index("debit")] = amount_cell(report.totals.debit, currency)
    total[JOURNAL_COLUMNS.index("credit")] = amount_cell(report.totals.credit, currency)
    rows.append(total)
    record_export(
        user=user,
        report_key=REPORT_JOURNAL,
        report=report,
        filters={"order": report.order},
        language=language,
        rows=count,
    )
    return ExportFile(
        filename=filename(company.subdomain, REPORT_JOURNAL, language, report.period),
        content=render(rows),
        rows=count,
    )


def ledger_csv(
    *,
    user: User,
    language: str = DEFAULT_LANGUAGE,
    account_id: int | None = None,
    account_code: str | None = None,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> ExportFile:
    """Libro mayor de una cuenta (con su subárbol si es de agrupación): fila de saldo
    inicial, una fila por línea con el saldo acumulado, fila de totales del periodo y
    fila de saldo final. Saldos con signo: positivo = deudor, negativo = acreedor."""
    _check_language(language)
    report = reports.general_ledger(
        user=user,
        account_id=account_id,
        account_code=account_code,
        date_from=date_from,
        date_to=date_to,
        max_lines=EXPORT_MAX_LINES,
    )
    texts, currency = TEXTS[language], report.currency
    company, years = current_company(), _fiscal_year_labels()
    account = report.account
    rows = _metadata(
        texts,
        company,
        REPORT_LEDGER,
        report,
        [
            [texts["account_filter"], account.code, account.name],
            [texts["balances"], texts["balances_value"]],
        ],
    )
    rows.append([texts[column] for column in LEDGER_COLUMNS])

    def summary(label: str, **amounts) -> list:
        row = [""] * len(LEDGER_COLUMNS)
        row[0] = label
        for column, value in amounts.items():
            row[LEDGER_COLUMNS.index(column)] = amount_cell(value, currency)
        return row

    rows.append(summary(texts["opening_balance"], balance=report.opening_balance))
    count = 0
    for line in report.lines:
        rows.append(
            [
                date_cell(line.date),
                int_cell(line.registration_number),
                years.get(line.fiscal_year_id, ""),
                line.entry_number,
                line.journal_code,
                line.document_reference,
                line.entry_description,
                line.account_code,
                line.account_name,
                line.party_code,
                line.party_name,
                line.description,
                amount_cell(line.debit, currency),
                amount_cell(line.credit, currency),
                amount_cell(line.balance, currency),
                line.reversal_of_number or "",
            ]
        )
        count += 1
    rows.append(
        summary(texts["period_total"], debit=report.totals.debit, credit=report.totals.credit)
    )
    rows.append(summary(texts["closing_balance"], balance=report.closing_balance))
    record_export(
        user=user,
        report_key=REPORT_LEDGER,
        report=report,
        filters={"account": account.id, "account_code": account.code},
        language=language,
        rows=count,
    )
    return ExportFile(
        filename=filename(
            company.subdomain, REPORT_LEDGER, language, report.period, extra=account.code
        ),
        content=render(rows),
        rows=count,
    )


def trial_balance_csv(
    *,
    user: User,
    language: str = DEFAULT_LANGUAGE,
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    include_zero: bool = False,
    max_level: int | None = None,
) -> ExportFile:
    """Balance de comprobación de 6 columnas: una fila por cuenta (código, nombre, nivel
    y las 6 columnas; las de agrupación con sus subtotales, como el informe) y una fila
    de totales (los del informe: solo de las cuentas con movimientos, sin doble
    cómputo). Cuidado al sumar en la hoja: las filas de agrupación repiten los importes
    de sus subcuentas."""
    _check_language(language)
    report = reports.trial_balance(
        user=user,
        date_from=date_from,
        date_to=date_to,
        include_zero=include_zero,
        max_level=max_level,
        max_lines=EXPORT_MAX_LINES,
    )
    texts, currency = TEXTS[language], report.currency
    company = current_company()
    rows = _metadata(
        texts,
        company,
        REPORT_TRIAL_BALANCE,
        report,
        [
            [texts["include_zero"], texts["yes" if report.include_zero else "no"]],
            [
                texts["max_level"],
                texts["all_levels"] if report.max_level is None else int_cell(report.max_level),
            ],
        ],
    )
    rows.append([texts[column] for column in TRIAL_BALANCE_COLUMNS])

    def amounts(values: reports.TrialBalanceAmounts) -> list:
        return [amount_cell(getattr(values, column), currency) for column in AMOUNT_COLUMNS]

    for row in report.rows:
        rows.append([row.code, row.name, int_cell(row.level), *amounts(row.amounts)])
    rows.append([texts["total"], "", "", *amounts(report.totals)])
    record_export(
        user=user,
        report_key=REPORT_TRIAL_BALANCE,
        report=report,
        filters={"include_zero": report.include_zero, "max_level": report.max_level},
        language=language,
        rows=len(report.rows),
    )
    return ExportFile(
        filename=filename(company.subdomain, REPORT_TRIAL_BALANCE, language, report.period),
        content=render(rows),
        rows=len(report.rows),
    )
