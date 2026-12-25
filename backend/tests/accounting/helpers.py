"""Utilidades comunes de las pruebas de contabilidad."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounting import services
from apps.accounting.models import DEFAULT_JOURNAL_CODE, Journal
from apps.accounting.services import LineInput
from apps.core.models import Membership, Role, User
from apps.core.tenancy import require_current_company_id

D = Decimal
DAY = datetime.date(2026, 3, 1)
DOCUMENT = "FAC-2026-0001"
REVERSAL_DOCUMENT = "CORR-2026-0001"

# SQLSTATE: se comparan códigos, no mensajes (el idioma del servidor puede variar).
CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"
FK_VIOLATION = "23503"
INSUFFICIENT_PRIVILEGE = "42501"
NUMERIC_OVERFLOW = "22003"


def member_of_active_company(role=Role.ADMIN):
    """Usuario con membresía (rol ``role``) en la empresa activa: los servicios lo exigen."""
    company_id = require_current_company_id()
    user, _ = User.objects.get_or_create(email=f"{role}-{company_id}@example.com")
    Membership.objects.get_or_create(user=user, company_id=company_id, defaults={"role": role})
    return user


def od_journal() -> Journal:
    """Diario "OD" de la empresa activa (se crea con cada empresa)."""
    return Journal.objects.get(code=DEFAULT_JOURNAL_CODE)


def series_key(year, journal_id=None) -> str:
    """Clave de la secuencia de asientos de un diario (por defecto, el OD) y año."""
    if journal_id is None:
        journal_id = od_journal().pk
    return services.ENTRY_SERIES.format(journal_id=journal_id, year=year)


def registration_series(fiscal_year_id) -> str:
    """Clave de la secuencia del número de registro de un ejercicio (migración 0021)."""
    return services.REGISTRATION_SERIES.format(fiscal_year_id=fiscal_year_id)


def fiscal_year_of(company_id, date):
    """Id del ejercicio de la empresa que contiene ``date`` (None si no hay)."""
    rows = sql(
        "SELECT id FROM accounting_fiscalyear WHERE company_id = %s "
        "AND start_date <= %s AND end_date >= %s",
        [company_id, date, date],
    )
    return rows[0][0] if rows else None


def malabo_today() -> datetime.date:
    """Hoy en Africa/Malabo según Postgres (como el servicio y el trigger); nunca
    date.today() del sistema, que puede ser otro día cerca de medianoche."""
    return services.today()


def line(account, debit="0", credit="0", **extra) -> LineInput:
    return LineInput(account=account, debit=D(debit), credit=D(credit), **extra)


def post(
    user,
    lines,
    *,
    date=DAY,
    description="Asiento de prueba",
    journal=None,
    document_reference=DOCUMENT,
    **extra,
):
    return services.create_entry(
        journal=journal if journal is not None else od_journal(),
        date=date,
        description=description,
        document_reference=document_reference,
        lines=lines,
        user=user,
        **extra,
    )


def reverse_entry(entry, *, date, user, document_reference=REVERSAL_DOCUMENT, **extra):
    """``services.reverse_entry`` con un justificante de corrección por defecto (la
    reversión lleva el suyo, obligatorio)."""
    return services.reverse_entry(
        entry, date=date, user=user, document_reference=document_reference, **extra
    )


def reverse_in_fiscal_year(entry, *, date, user, **extra):
    """Para los generadores aleatorios (regla del 17-12-2026, POR VERIFICAR): un storno
    con fecha posterior al fin del ejercicio del original debe rechazarse con
    ``other_fiscal_year`` sin dejar nada; entonces se hace el último día de ese
    ejercicio, que sí se admite. Devuelve el storno."""
    from apps.accounting.models import FiscalYear, JournalEntry

    end = FiscalYear.objects.get(pk=entry.fiscal_year_id).end_date
    if date > end:
        with pytest.raises(services.AccountingError) as excinfo:
            reverse_entry(entry, date=date, user=user, **extra)
        assert excinfo.value.code == "other_fiscal_year"
        assert not JournalEntry.objects.filter(reversal_of_id=entry.pk).exists()
        date = min(end, services.today())
    return reverse_entry(entry, date=date, user=user, **extra)


def simple_entry(user, debit_account, credit_account, amount="1000", **extra):
    return post(
        user, [line(debit_account, debit=amount), line(credit_account, credit=amount)], **extra
    )


def sql(statement, params=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        if cursor.description:
            return cursor.fetchall()
        return None


def _run_with_checks(fn):
    """Ejecuta fn en un savepoint y fuerza los triggers diferidos de partida doble."""
    with transaction.atomic():
        result = fn()
        sql("SET CONSTRAINTS ALL IMMEDIATE")
        sql("SET CONSTRAINTS ALL DEFERRED")
    return result


def db_rejects(fn) -> str:
    """Ejecuta fn (SQL directo) con todas las comprobaciones inmediatas y devuelve el
    SQLSTATE del error. Falla la prueba si la base de datos lo acepta."""
    with pytest.raises(DatabaseError) as excinfo:
        _run_with_checks(fn)
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def db_accepts(fn):
    """Control positivo: el mismo SQL directo con datos válidos se acepta."""
    return _run_with_checks(fn)


def raw_entry(
    company_id,
    user_id,
    *,
    number=None,
    registration_number=None,
    year=2026,
    date="2026-03-01",
    reversal_of_id=None,
    line_count=2,
    journal_id=None,
    document_reference="SQL directo",
    document_date=None,
    operation_date=None,
    posting_number=None,
    fiscal_year_id=None,
):
    """Asiento por SQL directo. Por defecto, en el diario OD; una reversión va al
    diario del original (como exige la base) con su propio justificante. Por defecto, el
    ejercicio es el que contiene ``date`` y los números los que dan las secuencias
    (contabilización, registro del ejercicio y diario, en el orden del servicio)."""
    if reversal_of_id is not None and journal_id is None:
        original = sql(
            "SELECT journal_id FROM accounting_journalentry WHERE id = %s", [reversal_of_id]
        )
        if original:  # vacío si la RLS lo oculta (asiento de otra empresa)
            journal_id = original[0][0]
    if journal_id is None:
        journal_id = od_journal().pk
    if fiscal_year_id is None:
        fiscal_year_id = fiscal_year_of(company_id, date)
    # La base exige que los números sean los que acaban de dar las secuencias, en el
    # mismo orden que el servicio: contabilización, registro del ejercicio y diario.
    if posting_number is None:
        posting_number = services._next_number(services.POSTING_SERIES)
    if registration_number is None and fiscal_year_id is not None:
        registration_number = services._next_number(registration_series(fiscal_year_id))
    if number is None:
        number = services._next_number(series_key(year, journal_id))
    rows = sql(
        "INSERT INTO accounting_journalentry "
        "(company_id, journal_id, fiscal_year_id, registration_number, posting_number, year, "
        " sequence_number, date, operation_date, description, document_reference, document_date, "
        " line_count, reversal_of_id, created_by_id, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'SQL directo', %s, %s, %s, %s, %s, now()) "
        "RETURNING id",
        [
            company_id,
            journal_id,
            fiscal_year_id,
            registration_number,
            posting_number,
            year,
            number,
            date,
            operation_date,
            document_reference,
            document_date,
            line_count,
            reversal_of_id,
            user_id,
        ],
    )
    return rows[0][0]


def raw_line(
    company_id,
    entry_id,
    line_no,
    account_id,
    debit="0",
    credit="0",
    currency=None,
    amount_currency=None,
    exchange_rate=None,
    is_storno=None,
):
    """Línea por SQL directo. ``is_storno`` por defecto: si el asiento es una reversión
    (como hace el servicio, migración 0021)."""
    if is_storno is None:
        rows = sql(
            "SELECT reversal_of_id IS NOT NULL FROM accounting_journalentry WHERE id = %s",
            [entry_id],
        )
        is_storno = bool(rows and rows[0][0])
    sql(
        "INSERT INTO accounting_journalentryline "
        "(company_id, entry_id, line_no, account_id, debit, credit, description, "
        " currency, amount_currency, exchange_rate, is_storno) "
        "VALUES (%s, %s, %s, %s, %s, %s, '', %s, %s, %s, %s)",
        [
            company_id,
            entry_id,
            line_no,
            account_id,
            D(debit),
            D(credit),
            currency,
            None if amount_currency is None else D(amount_currency),
            None if exchange_rate is None else D(exchange_rate),
            is_storno,
        ],
    )


def raw_account(company_id, code, parent_id=None):
    rows = sql(
        "INSERT INTO accounting_account (company_id, code, name, parent_id, is_active, "
        "created_at) VALUES (%s, %s, 'SQL directo', %s, true, now()) RETURNING id",
        [company_id, code, parent_id],
    )
    return rows[0][0]
