"""API de informes de contabilidad (/api/accounting/reports/), solo lectura.

Las vistas solo validan los parámetros de la URL (estrictos: se rechazan los
desconocidos y los repetidos; fechas exactamente AAAA-MM-DD y enteros solo con dígitos
ASCII) y traducen el resultado de ``apps.accounting.reports`` a JSON. Importes como
texto decimal con los decimales de la moneda base (``currency``: XAF sin decimales,
EUR/USD con 2). Cada respuesta lleva ``last_posting_number`` y ``generated_at`` (foto
fija: ver ``apps.accounting.reports``), y ``last_registration_number``, alias del
primero que se mantiene por compatibilidad con la interfaz (desde la migración 0021 el
número de registro vuelve a 1 en cada ejercicio y no sirve como foto fija; en los
asientos anteriores a la 0021 ambos coinciden). Los asientos llevan ``fiscal_year``
(id del ejercicio): el orden de registro es (ejercicio, número de registro).

Permisos: ``CompanyRolePermission`` con ``REPORT_ROLES`` (todos los roles) para GET;
HEAD cuenta como GET; cualquier otro método no está en el mapa y da 403, como en el
resto de la API. Sin auditoría (leer no es un cambio), salvo la exportación CSV (abajo).

Límite de frecuencia por usuario y empresa (decisión del usuario), 429 al superarlo:
- ``ledger/``, ``trial-balance/``, ``financial-statements/``, ``party-ledger/`` y
  ``party-balance/``:
  ``ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE`` (30/min).
- ``general-journal/`` y ``centralization/``: ``ACCOUNTING_REPORT_THROTTLE_RATE`` (60/min).
Cuenta TODAS las peticiones que pasan los permisos, también las que acaban en error.
Por eso estas vistas NO van en la transacción de la petición (``non_atomic_requests``):
el contador se guarda en autocommit antes del informe y ningún rollback lo deshace. El
informe se ejecuta después en su propia transacción (``company_context``).

Tiempo máximo: al empezar, ``SET LOCAL statement_timeout`` a ``REPORT_STATEMENT_TIMEOUT``
(15 s). Si una sentencia lo supera (SQLSTATE 57014), 503 con un mensaje propio y
``Retry-After`` de 60 s; el resto de la API sigue con el tratamiento genérico.

Endpoints:
- ``general-journal/``: ``date_from``, ``date_to``, ``order`` (date | registration:
  ejercicio y número de registro),
  ``page``, ``page_size`` (1..100, 50 por defecto).
- ``centralization/``: ``date_from``, ``date_to``. Cada mes lleva ``partial`` si el
  periodo no lo cubre entero.
- ``ledger/``: ``account`` (id) o ``account_code``, ``date_from``, ``date_to``, ``page``,
  ``page_size`` (1..500, 100 por defecto).
- ``trial-balance/``: ``date_from``, ``date_to``, ``include_zero`` (true | false),
  ``max_level`` (número máximo de dígitos del código, 1..20).
- ``financial-statements/`` (función 9.2): ``fiscal_year`` (id, obligatorio) y
  ``language`` (es | fr | en, nombres de las líneas). Balance y cuenta de resultados.
- ``party-ledger/`` (función 5): ``party`` (obligatorio), ``account`` o ``account_code``
  (opcional), ``date_from``, ``date_to``, ``page``, ``page_size`` (1..500, 100).
- ``party-balance/`` (función 5): ``date_from``, ``date_to``, ``account_code`` (prefijo),
  ``party`` (id de un tercero; inexistente o de otra empresa -> 400), ``is_customer``,
  ``is_supplier``, ``include_zero`` (true | false), ``page``, ``page_size`` (1..500,
  100; por terceros).

El mayor (si la cuenta es de las clases 6-8) y el balance devuelven
``prior_year_result_balance`` y ``warning`` (resultados de años anteriores sin cerrar,
hasta la función 4).

Una página inexistente da 404; una cuenta (por id) o un tercero de otra empresa o
inexistentes, 404. En ``party-ledger/``, un ``account_code`` que no existe da 400 con un
mensaje claro (el código lo escribe el usuario).

Exportación CSV (``apps.accounting.exports``; rutas propias ``<informe>/export/`` y no
``?format=csv``: DRF reserva ``format`` para la negociación de contenido, y la
exportación tiene otros parámetros (``language``, sin paginación), otro límite de
frecuencia y auditoría):
- ``general-journal/export/``: ``date_from``, ``date_to``, ``order``, ``language``.
- ``ledger/export/``: ``account`` o ``account_code``, ``date_from``, ``date_to``,
  ``language``.
- ``trial-balance/export/``: ``date_from``, ``date_to``, ``include_zero``,
  ``max_level``, ``language``.
``language``: es (por defecto), fr o en. Mismos permisos (todos los roles), empresa
activa, tiempo máximo y foto fija que el informe; todo el periodo sin paginar, hasta
``exports.EXPORT_MAX_LINES`` líneas (si no, 400 ``export_too_large``). Límite propio,
``ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE`` (10/min). Cada exportación deja auditoría
(acción ``export``). Respuesta ``text/csv; charset=utf-8`` con
``Content-Disposition: attachment`` y ``Cache-Control: no-store``; los errores, en JSON.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.http import HttpResponse
from rest_framework.exceptions import NotFound
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api import CompanyScopedMixin
from apps.core.fields import MAX_ID
from apps.core.permissions import can_see_internal_user_emails
from apps.core.throttling import CompanyReadThrottle, CompanyWriteThrottle

from . import (
    exports,
    note_layout,
    notes,
    permissions,
    reports,
    statement_exports,
    statements,
)
from .serializers import (
    FinancialStatementsExportParamsSerializer,
    FinancialStatementsParamsSerializer,
    GeneralJournalExportParamsSerializer,
    GeneralJournalParamsSerializer,
    LedgerExportParamsSerializer,
    LedgerParamsSerializer,
    PartyBalanceParamsSerializer,
    PartyLedgerParamsSerializer,
    PeriodParamsSerializer,
    StatementNoteInputSerializer,
    TrialBalanceExportParamsSerializer,
    TrialBalanceParamsSerializer,
)

logger = logging.getLogger("apps.api")

QUERY_CANCELED = "57014"
REPORT_TIMEOUT_MESSAGE = (
    "El informe tarda demasiado: reduce el periodo o elige una cuenta más concreta."
)
REPORT_TIMEOUT_RETRY_AFTER = "60"


def _period(period: reports.Period) -> dict:
    return {"date_from": period.date_from.isoformat(), "date_to": period.date_to.isoformat()}


def _snapshot(snapshot: reports.Snapshot) -> dict:
    return {
        "last_posting_number": snapshot.last_posting_number,
        # Alias por compatibilidad (ver la cabecera): mismo valor. OJO: es el número de
        # contabilización global, NO el número de registro del ejercicio; no mostrarlo
        # como tal. Retirar cuando el frontend use solo ``last_posting_number``.
        "last_registration_number": snapshot.last_posting_number,
        "generated_at": snapshot.generated_at.isoformat(),
    }


def _page(info: reports.PageInfo) -> dict:
    return {
        "count": info.count,
        "page": info.page,
        "page_size": info.page_size,
        "num_pages": info.num_pages,
    }


def _is_query_canceled(exc: BaseException) -> bool:
    return (
        isinstance(exc, DatabaseError)
        and getattr(exc.__cause__, "sqlstate", None) == QUERY_CANCELED
    )


class ReportView(CompanyScopedMixin, APIView):
    action_roles = {"get": permissions.REPORT_ROLES}
    params_serializer = PeriodParamsSerializer
    throttle_scope = "report"
    throttle_rate_setting = "ACCOUNTING_REPORT_THROTTLE_RATE"

    @classmethod
    def as_view(cls, **initkwargs):
        # Fuera de ATOMIC_REQUESTS: ver el docstring del módulo (límite de frecuencia).
        return transaction.non_atomic_requests(super().as_view(**initkwargs))

    def get_throttles(self):
        return [CompanyReadThrottle(self.throttle_scope, self.throttle_rate_setting)]

    def params(self, request) -> dict:
        params = self.params_serializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        return params.validated_data

    def set_statement_timeout(self) -> None:
        # Dentro de la transacción de company_context (CompanyScopedMixin.initial): el
        # SET LOCAL dura hasta el final del informe.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                [settings.REPORT_STATEMENT_TIMEOUT],
            )

    def get(self, request, **kwargs):
        self.set_statement_timeout()
        try:
            return Response(self.build(request, **kwargs, **self.params(request)))
        except reports.PageNotFoundError as exc:
            raise NotFound(str(exc)) from exc

    def handle_exception(self, exc):
        # El manejador de errores marca para deshacer el bloque atómico más interno
        # (``set_rollback``). Esta vista no está en la transacción de la petición: sin
        # este bloque marcaría el de quien la llame (en las pruebas, el de la prueba). La
        # transacción del informe (company_context) se deshace ANTES de abrir el bloque:
        # si un error de la base (p. ej. 57014) la ha abortado, no se puede ejecutar SQL
        # dentro de ella. Salir otra vez después (CompanyScopedMixin) no hace nada.
        self._company_stack.__exit__(type(exc), exc, exc.__traceback__)
        with transaction.atomic():
            response = super().handle_exception(exc)
        if _is_query_canceled(exc):
            logger.warning("Informe cancelado por statement_timeout: %s", type(self).__name__)
            response.data = {"detail": REPORT_TIMEOUT_MESSAGE}
            response["Retry-After"] = REPORT_TIMEOUT_RETRY_AFTER
        return response

    def money(self, value: Decimal) -> str:
        return reports.format_amount(value, self.currency)

    def pair(self, value: reports.DebitCredit) -> dict:
        return {"debit": self.money(value.debit), "credit": self.money(value.credit)}

    def header(self, report) -> dict:
        self.currency = report.currency
        return {
            **_period(report.period),
            "currency": report.currency,
            **_snapshot(report.snapshot),
        }

    def build(self, request, **params) -> dict:  # pragma: no cover - abstracta
        raise NotImplementedError


class GeneralJournalView(ReportView):
    """Libro diario general: asientos del periodo con sus líneas, paginado por asientos,
    con los totales de todo el periodo."""

    params_serializer = GeneralJournalParamsSerializer

    def build(self, request, **params) -> dict:
        report = reports.general_journal(user=request.user, **params)
        return {
            **self.header(report),
            "order": report.order,
            **_page(report.page),
            "totals": self.pair(report.totals),
            "results": [
                {
                    "id": entry.id,
                    "registration_number": entry.registration_number,
                    "fiscal_year": entry.fiscal_year_id,
                    "number": entry.number,
                    "journal": entry.journal_id,
                    "journal_code": entry.journal_code,
                    "date": entry.date.isoformat(),
                    "description": entry.description,
                    "document_reference": entry.document_reference,
                    "document_date": entry.document_date and entry.document_date.isoformat(),
                    "reversal_of": entry.reversal_of_id,
                    "reversal_of_number": entry.reversal_of_number,
                    "lines": [
                        {
                            "line_no": line.line_no,
                            "account": line.account_id,
                            "account_code": line.account_code,
                            "account_name": line.account_name,
                            "debit": self.money(line.debit),
                            "credit": self.money(line.credit),
                            "description": line.description,
                        }
                        for line in entry.lines
                    ],
                }
                for entry in report.entries
            ],
        }


class CentralizationView(ReportView):
    """Centralización mensual: Debe y Haber por diario y mes."""

    def build(self, request, **params) -> dict:
        report = reports.monthly_centralization(user=request.user, **params)
        header = self.header(report)

        def journal_row(row: reports.CentralizationJournalRow) -> dict:
            return {
                "journal": row.journal_id,
                "journal_code": row.journal_code,
                "journal_name": row.journal_name,
                "journal_is_active": row.journal_is_active,
                **self.pair(row),
            }

        return {
            **header,
            "months": [
                {
                    "year": month.year,
                    "month": month.month,
                    "partial": month.partial,
                    "journals": [journal_row(row) for row in month.journals],
                    "totals": self.pair(month.totals),
                }
                for month in report.months
            ],
            "journals": [journal_row(row) for row in report.journals],
            "totals": self.pair(report.totals),
        }


class LedgerView(ReportView):
    """Libro mayor de una cuenta (o de su subárbol, si es de agrupación). Saldos con
    signo: positivo = deudor, negativo = acreedor."""

    params_serializer = LedgerParamsSerializer
    throttle_scope = "report_heavy"
    throttle_rate_setting = "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE"

    def build(self, request, **params) -> dict:
        if "account" in params:
            params["account_id"] = params.pop("account")
        report = reports.general_ledger(user=request.user, **params)
        header = self.header(report)
        account = report.account
        prior = report.prior_year_result_balance
        return {
            **header,
            "account": {
                "id": account.id,
                "code": account.code,
                "name": account.name,
                "is_active": account.is_active,
                "is_leaf": account.is_leaf,
            },
            "opening_balance": self.money(report.opening_balance),
            "totals": self.pair(report.totals),
            "closing_balance": self.money(report.closing_balance),
            "prior_year_result_balance": None if prior is None else self.money(prior),
            "warning": report.warning,
            **_page(report.page),
            "results": [self.ledger_line(line) for line in report.lines],
        }

    def ledger_line(self, line: reports.LedgerLine) -> dict:
        return {
            "entry": line.entry_id,
            "entry_number": line.entry_number,
            "registration_number": line.registration_number,
            "fiscal_year": line.fiscal_year_id,
            "journal_code": line.journal_code,
            "date": line.date.isoformat(),
            "document_reference": line.document_reference,
            "entry_description": line.entry_description,
            "reversal_of_number": line.reversal_of_number,
            "line_no": line.line_no,
            "account": line.account_id,
            "account_code": line.account_code,
            "account_name": line.account_name,
            "description": line.description,
            "debit": self.money(line.debit),
            "credit": self.money(line.credit),
            "balance": self.money(line.balance),
        }


class TrialBalanceView(ReportView):
    """Balance de comprobación de 6 columnas, con subtotales en las cuentas de
    agrupación y totales calculados solo desde las cuentas con movimientos."""

    params_serializer = TrialBalanceParamsSerializer
    throttle_scope = "report_heavy"
    throttle_rate_setting = "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE"

    def amounts(self, amounts: reports.TrialBalanceAmounts) -> dict:
        return {
            "opening_debit": self.money(amounts.opening_debit),
            "opening_credit": self.money(amounts.opening_credit),
            "period_debit": self.money(amounts.period_debit),
            "period_credit": self.money(amounts.period_credit),
            "closing_debit": self.money(amounts.closing_debit),
            "closing_credit": self.money(amounts.closing_credit),
        }

    def build(self, request, **params) -> dict:
        report = reports.trial_balance(user=request.user, **params)
        header = self.header(report)
        return {
            **header,
            "include_zero": report.include_zero,
            "max_level": report.max_level,
            "prior_year_result_balance": self.money(report.prior_year_result_balance),
            "warning": report.warning,
            "rows": [
                {
                    "account": row.account_id,
                    "code": row.code,
                    "name": row.name,
                    "level": row.level,
                    "depth": row.depth,
                    "is_leaf": row.is_leaf,
                    "is_active": row.is_active,
                    "allows_posting": row.allows_posting,
                    **self.amounts(row.amounts),
                }
                for row in report.rows
            ],
            "totals": self.amounts(report.totals),
            "accounts_with_movement": report.accounts_with_movement,
        }


class FinancialStatementsView(ReportView):
    """Balance, cuenta de resultados y flujos de tesorería, con el ejercicio anterior al lado
    (``apps.accounting.statements``). Un ejercicio de otra empresa o inexistente: 404."""

    params_serializer = FinancialStatementsParamsSerializer
    throttle_scope = "report_heavy"
    throttle_rate_setting = "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE"

    def amounts(self, amounts: statements.Amounts, *, asset: bool) -> dict:
        if not asset:
            return {"amount": self.money(amounts.value)}
        return {
            "gross": self.money(amounts.gross),
            "depreciation": self.money(amounts.contra),
            "amount": self.money(amounts.value),
        }

    def rows(self, rows: list[statements.StatementRow], language: str, *, asset=False) -> list:
        def pair(item) -> dict:
            previous = self.money(item.previous.value) if self.has_previous else None
            return {**self.amounts(item.current, asset=asset), "previous": previous}

        return [
            {
                "ref": item.row.ref,
                "kind": item.row.kind,
                "label": item.row.label(language),
                "sign": item.row.sign,
                **pair(item),
                "accounts": [
                    {
                        "account": detail.account_id,
                        "code": detail.code,
                        "name": detail.name,
                        **pair(detail),
                    }
                    for detail in item.accounts
                ],
            }
            for item in rows
        ]

    def checks(self, checks: statements.YearChecks | None) -> dict | None:
        if checks is None:
            return None
        return {
            "difference": self.money(checks.difference),
            "pending_result": self.money(checks.pending_result),
            "customers_in_credit": self.money(checks.customers_in_credit),
            "suppliers_in_debit": self.money(checks.suppliers_in_debit),
            "cash_difference": self.money(checks.cash_difference),
        }

    def build(self, request, fiscal_year, language) -> dict:
        try:
            report = statements.financial_statements(user=request.user, fiscal_year=fiscal_year)
        except statements.FiscalYearNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        header = self.header(report)
        self.has_previous = report.previous_year is not None

        def year(item) -> dict | None:
            return item and {
                "id": item.pk,
                "start_date": item.start_date,
                "end_date": item.end_date,
                "months": statements.months(item),
            }

        return {
            **header,
            "company": {"name": report.company_name, "tax_id": report.tax_id},
            "fiscal_year": year(report.fiscal_year),
            "previous_fiscal_year": year(report.previous_year),
            "provisional": report.provisional,
            "assets": self.rows(report.assets, language, asset=True),
            "liabilities": self.rows(report.liabilities, language),
            "income": self.rows(report.income, language),
            "cash_flows": self.rows(report.cash_flows, language),
            "unassigned": [
                {
                    "account": item.account_id,
                    "code": item.code,
                    "name": item.name,
                    "reason": item.reason,
                    "balance": self.money(item.current),
                    "previous": self.money(item.previous) if self.has_previous else None,
                }
                for item in report.unassigned
            ],
            "shared_accounts": report.shared_accounts,
            "closing_entries": [vars(entry) for entry in report.closing_entries],
            "mixed_entries": [vars(entry) for entry in report.mixed_entries],
            "cash_entries": [vars(entry) for entry in report.cash_entries],
            "checks": self.checks(report.checks),
            "previous_checks": self.checks(report.previous_checks),
            **self.notes(notes.build(report), request.membership.role, language),
        }

    def notes(self, built: notes.Notes, role: str, language: str) -> dict:
        def row(item: notes.NoteRow, percent: bool) -> dict:
            def pair(current, previous) -> dict:
                return {
                    "amount": self.money(current),
                    "previous": self.money(previous) if self.has_previous else None,
                }

            variation = item.variation
            if variation is not None:
                variation = str(variation) if percent else self.money(variation)
            return {
                "kind": item.kind,
                "label": item.text.label(language),
                **pair(item.current, item.previous),
                "variation": variation,
                "notable": item.notable,
                "accounts": [
                    {
                        "account": detail.account_id,
                        "code": detail.code,
                        "name": detail.name,
                        **pair(detail.current.value * item.sign, detail.previous.value * item.sign),
                    }
                    for detail in item.accounts
                ],
            }

        return {
            "notes": [
                {
                    "code": item.note.code,
                    "label": item.note.text.label(language),
                    "status": item.status,
                    "percent": item.note.percent,
                    "tables": [
                        {
                            "title": table.title.label(language) if table.title else "",
                            "rows": [row(line, item.note.percent) for line in table.rows],
                        }
                        for table in item.tables
                    ],
                    "text": note_text(item.text, role),
                }
                for item in built.notes
            ],
            "mandatory": [
                {
                    "section": section,
                    "label": text.label(language),
                    **note_text(built.parts.get(section), role),
                }
                for section, text in note_layout.MANDATORY_PARTS.items()
            ],
            # ``expired``: se declaró, pero después cambió algo. ``basis``: lo que hay que
            # devolver al declarar, para que se declare lo que se ha visto.
            "declaration": {
                "valid": built.declaration is not None,
                "expired": built.expired,
                "basis": built.basis,
            },
        }


def note_text(saved, role: str) -> dict:
    """Texto vigente de un apartado (versión 0: aún no hay). El lector no recibe el email
    de quien lo escribió (D-093)."""
    data = {
        "text": saved.text if saved else "",
        "declared": bool(saved and saved.declared),
        "version": saved.version if saved else 0,
        "saved_at": saved.created_at if saved else None,
    }
    if can_see_internal_user_emails(role):
        data["author"] = saved.author if saved else ""
    return data


class StatementNotesView(CompanyScopedMixin, APIView):
    """Guardar el texto de una nota de un ejercicio (``apps.accounting.notes``)."""

    action_roles = {"post": permissions.WRITE_NOTES_ROLES}

    def get_throttles(self):
        return [*super().get_throttles(), CompanyWriteThrottle()]

    def post(self, request, pk):
        data = StatementNoteInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        if pk > MAX_ID:
            raise NotFound()
        try:
            row = notes.save(user=request.user, fiscal_year=pk, **data.validated_data)
        except statements.FiscalYearNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        return Response(note_text(row, request.membership.role))


def _party(party: reports.ReportParty) -> dict:
    return {
        "id": party.id,
        "code": party.code,
        "name": party.name,
        "tax_id": party.tax_id,
        "is_customer": party.is_customer,
        "is_supplier": party.is_supplier,
        "is_active": party.is_active,
    }


class PartyLedgerView(LedgerView):
    """Mayor auxiliar de un tercero (en todas sus cuentas o en una cuenta y su subárbol).
    Saldos con signo: positivo = deudor, negativo = acreedor."""

    params_serializer = PartyLedgerParamsSerializer

    def build(self, request, **params) -> dict:
        params["party_id"] = params.pop("party")
        if "account" in params:
            params["account_id"] = params.pop("account")
        report = reports.party_ledger(user=request.user, **params)
        header = self.header(report)
        account = report.account
        return {
            **header,
            "party": _party(report.party),
            "account": None
            if account is None
            else {
                "id": account.id,
                "code": account.code,
                "name": account.name,
                "is_active": account.is_active,
                "is_leaf": account.is_leaf,
            },
            "opening_balance": self.money(report.opening_balance),
            "totals": self.pair(report.totals),
            "closing_balance": self.money(report.closing_balance),
            **_page(report.page),
            "results": [self.ledger_line(line) for line in report.lines],
        }


class PartyBalanceView(TrialBalanceView):
    """Balance auxiliar por tercero y cuenta colectiva, paginado por terceros, con los
    totales de todo el informe."""

    params_serializer = PartyBalanceParamsSerializer

    def build(self, request, **params) -> dict:
        report = reports.party_balance(user=request.user, **params)
        header = self.header(report)
        return {
            **header,
            "account_code": report.account_code,
            "party": report.party_id,
            "is_customer": report.is_customer,
            "is_supplier": report.is_supplier,
            "include_zero": report.include_zero,
            **_page(report.page),
            "results": [
                {
                    "party": _party(row.party),
                    "accounts": [
                        {
                            "account": item.account_id,
                            "code": item.code,
                            "name": item.name,
                            **self.amounts(item.amounts),
                        }
                        for item in row.accounts
                    ],
                    "totals": self.amounts(row.totals),
                }
                for row in report.rows
            ],
            "totals": self.amounts(report.totals),
            "without_party": None
            if report.without_party is None
            else self.amounts(report.without_party),
        }


# --------------------------------------------------------------- exportación CSV


class CsvRenderer(BaseRenderer):
    """Solo para la negociación de contenido de las exportaciones (``Accept: text/csv``):
    la vista devuelve un ``HttpResponse`` con los bytes y los errores se fuerzan a JSON
    (``ReportExportView.finalize_response``)."""

    media_type = "text/csv"
    format = "csv"
    charset = "utf-8"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


class PdfRenderer(CsvRenderer):
    media_type = statement_exports.CONTENT_TYPES[statement_exports.PDF]
    format = "pdf"
    charset = None


class XlsxRenderer(PdfRenderer):
    media_type = statement_exports.CONTENT_TYPES[statement_exports.XLSX]
    format = "xlsx"


class ReportExportView(ReportView):
    """Exportación CSV de un informe (``apps.accounting.exports``): mismos permisos,
    empresa activa, tiempo máximo y foto fija que el informe JSON; límite de frecuencia
    propio y auditoría de cada exportación (en la transacción del informe: si algo falla,
    no queda registro porque no se ha entregado nada)."""

    throttle_scope = "report_export"
    throttle_rate_setting = "ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE"

    def get_renderers(self):
        return [JSONRenderer(), CsvRenderer()]

    def finalize_response(self, request, response, *args, **kwargs):
        # Errores (400, 403, 404, 429, 503...) siempre en JSON, aunque se pidiera CSV.
        if isinstance(response, Response):
            request.accepted_renderer = JSONRenderer()
            request.accepted_media_type = JSONRenderer.media_type
        return super().finalize_response(request, response, *args, **kwargs)

    def get(self, request, **kwargs):
        self.set_statement_timeout()
        document = self.export(request, **self.params(request))
        response = HttpResponse(document.content, content_type=document.content_type)
        # Nombre solo con ASCII seguro (``exports.filename``): sin comillas que escapar.
        response["Content-Disposition"] = f'attachment; filename="{document.filename}"'
        response["Cache-Control"] = "no-store"
        return response

    def export(self, request, **params) -> exports.ExportFile:  # pragma: no cover
        raise NotImplementedError


class GeneralJournalExportView(ReportExportView):
    params_serializer = GeneralJournalExportParamsSerializer

    def export(self, request, **params) -> exports.ExportFile:
        return exports.general_journal_csv(user=request.user, **params)


class LedgerExportView(ReportExportView):
    params_serializer = LedgerExportParamsSerializer

    def export(self, request, **params) -> exports.ExportFile:
        if "account" in params:
            params["account_id"] = params.pop("account")
        return exports.ledger_csv(user=request.user, **params)


class TrialBalanceExportView(ReportExportView):
    params_serializer = TrialBalanceExportParamsSerializer

    def export(self, request, **params) -> exports.ExportFile:
        return exports.trial_balance_csv(user=request.user, **params)


class FinancialStatementsExportView(ReportExportView):
    """Balance y cuenta de resultados en PDF o Excel (``apps.accounting.statement_exports``)."""

    params_serializer = FinancialStatementsExportParamsSerializer

    def get_renderers(self):
        return [JSONRenderer(), PdfRenderer(), XlsxRenderer()]

    def export(self, request, **params) -> exports.ExportFile:
        try:
            return statement_exports.export(user=request.user, **params)
        except statements.FiscalYearNotFoundError as exc:
            raise NotFound(str(exc)) from exc
