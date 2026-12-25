"""Migración accounting 0021 (storno y número de registro por ejercicio) con datos,
adelante y atrás.

Base desechable (``<base de pruebas>_stn``) creada y migrada con el rol dueño, como
``test_fiscal_migration.py``; nunca toca la base de pruebas compartida ni la real.
"""

import copy
import json

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "storno_migration_check"
BEFORE = [("accounting", "0020_purchase_invoice_reference")]
AFTER = [("accounting", "0021_storno_and_registration_by_fiscal_year")]
NO_FISCAL_YEARS = [("accounting", "0016_account_code_prefix_index")]
MIGRATION = "accounting.0021_storno_and_registration_by_fiscal_year"


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_stn"
    assert name.startswith("test_") and name != _REAL_DB_NAME
    owner = {**copy.deepcopy(base), **settings.TEST_OWNER_DB_CREDENTIALS, "NAME": name}
    conn = DatabaseWrapper(owner, alias=ALIAS)
    with django_db_blocker.unblock():
        with conn._nodb_cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')
        connections[ALIAS] = conn
        try:
            _migrate(conn, MigrationExecutor(conn).loader.graph.leaf_nodes())
            yield conn
        finally:
            conn.close()
            del connections[ALIAS]
            with conn._nodb_cursor() as cursor:
                cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')


def _migrate(conn, targets):
    MigrationExecutor(conn).migrate(targets)


def _q(conn, statement, params=None):
    with conn.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def _as_company(conn, company_id):
    _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company_id)])


def _applied(conn):
    return _q(conn, "SELECT max(name) FROM django_migrations WHERE app = 'accounting'")[0][0]


def _column_exists(conn, table, column):
    return bool(
        _q(
            conn,
            "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            [table, column],
        )
    )


def _seed(conn):
    """Empresa con administrador, diario OD y cuentas 571/601 (SQL directo)."""
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'stn@example.com', '', true, false, "
            "now()) RETURNING id",
        )[0][0]
        company = _q(conn, INSERT_COMPANY_SQL, ["A"])[0][0]
        _q(
            conn,
            "INSERT INTO core_membership (user_id, company_id, role, is_active, created_at) "
            "VALUES (%s, %s, 'admin', true, now())",
            [user, company],
        )
        _as_company(conn, company)
        journal = _q(
            conn,
            "INSERT INTO accounting_journal (company_id, code, name, is_active, created_at) "
            "VALUES (%s, 'OD', 'Operaciones diversas', true, now()) RETURNING id",
            [company],
        )[0][0]
        accounts = {
            code: _q(
                conn,
                "INSERT INTO accounting_account (company_id, code, name, is_active, created_at)"
                " VALUES (%s, %s, 'x', true, now()) RETURNING id",
                [company, code],
            )[0][0]
            for code in ("571", "601")
        }
    return {"user": user, "company": company, "journal": journal, "accounts": accounts}


def _create_year(conn, seed, year):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        fy = _q(
            conn,
            "INSERT INTO accounting_fiscalyear (company_id, start_date, end_date, created_at, "
            "created_by_id) VALUES (%s, make_date(%s, 1, 1), make_date(%s, 12, 31), now(), %s)"
            " RETURNING id",
            [seed["company"], year, year, seed["user"]],
        )[0][0]
        _q(
            conn,
            "INSERT INTO accounting_accountingperiod (company_id, fiscal_year_id, start_date, "
            "end_date, status) SELECT %s, %s, m::date, (m + interval '1 month')::date - 1, "
            "'open' FROM generate_series(make_date(%s, 1, 1)::timestamp, "
            "make_date(%s, 12, 1)::timestamp, interval '1 month') AS m ORDER BY m",
            [seed["company"], fy, year, year],
        )
    return fy


def _next(conn, company, key):
    return _q(
        conn,
        "INSERT INTO accounting_sequence (company_id, key, last_value) VALUES (%s, %s, 1) "
        "ON CONFLICT (company_id, key) DO UPDATE "
        "SET last_value = accounting_sequence.last_value + 1 RETURNING last_value",
        [company, key],
    )[0][0]


def _post_old(conn, seed, date, *, reversal_of=None, swap=False):
    """Asiento con el esquema anterior a la 0021 (serie global ``entry_registration``);
    ``swap``: reversión con Debe y Haber intercambiados (método anterior)."""
    company, year = seed["company"], int(date[:4])
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        registration = _next(conn, company, "entry_registration")
        number = _next(conn, company, f"journal_entry:{seed['journal']}:{year}")
        entry = _q(
            conn,
            "INSERT INTO accounting_journalentry (company_id, journal_id, registration_number, "
            "year, sequence_number, date, description, document_reference, line_count, "
            "reversal_of_id, created_by_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, 'x', "
            "'FAC-1', 2, %s, %s, now()) RETURNING id",
            [company, seed["journal"], registration, year, number, date, reversal_of, seed["user"]],
        )[0][0]
        rows = ((1, "601", "100", "0"), (2, "571", "0", "100"))
        for line_no, code, debit, credit in rows:
            if swap:
                debit, credit = credit, debit
            _q(
                conn,
                "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                "account_id, debit, credit, description) VALUES (%s, %s, %s, %s, %s, %s, '')",
                [company, entry, line_no, seed["accounts"][code], debit, credit],
            )
        _q(conn, "SET CONSTRAINTS ALL IMMEDIATE")
    return entry


def _post_new(conn, seed, date, *, reversal_of=None):
    """Asiento con el esquema de la 0021; con ``reversal_of``, storno en negativo."""
    company, year = seed["company"], int(date[:4])
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        fy = _q(
            conn,
            "SELECT id FROM accounting_fiscalyear WHERE company_id = %s "
            "AND %s::date BETWEEN start_date AND end_date",
            [company, date],
        )[0][0]
        posting = _next(conn, company, "entry_posting")
        registration = _next(conn, company, f"entry_registration:{fy}")
        number = _next(conn, company, f"journal_entry:{seed['journal']}:{year}")
        entry = _q(
            conn,
            "INSERT INTO accounting_journalentry (company_id, journal_id, fiscal_year_id, "
            "registration_number, posting_number, year, sequence_number, date, description, "
            "document_reference, line_count, reversal_of_id, created_by_id, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'x', 'FAC-2', 2, %s, %s, now()) "
            "RETURNING id",
            [
                company,
                seed["journal"],
                fy,
                registration,
                posting,
                year,
                number,
                date,
                reversal_of,
                seed["user"],
            ],
        )[0][0]
        sign = "-" if reversal_of else ""
        rows = ((1, "601", f"{sign}100", "0"), (2, "571", "0", f"{sign}100"))
        for line_no, code, debit, credit in rows:
            _q(
                conn,
                "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                "account_id, debit, credit, description, is_storno) "
                "VALUES (%s, %s, %s, %s, %s, %s, '', %s)",
                [company, entry, line_no, seed["accounts"][code], debit, credit, bool(sign)],
            )
        _q(conn, "SET CONSTRAINTS ALL IMMEDIATE")
    return entry


def _rows(conn, seed, columns):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        return _q(conn, f"SELECT id, {columns} FROM accounting_journalentry ORDER BY id")  # noqa: S608


def _balances(conn, seed):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        return _q(
            conn,
            "SELECT account_id, sum(debit), sum(credit), sum(debit - credit) "
            "FROM accounting_journalentryline GROUP BY account_id ORDER BY account_id",
        )


def _sequences(conn, seed):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        return dict(
            _q(
                conn,
                "SELECT key, last_value FROM accounting_sequence "
                "WHERE key NOT LIKE 'journal_entry:%%'",
            )
        )


def _legacy_data(scratch):
    """Estado 0020: ejercicios 2024 (vacío), 2025 y 2026; asientos intercalados entre
    ejercicios y una reversión con columnas intercambiadas."""
    _migrate(scratch, BEFORE)
    seed = _seed(scratch)
    fys = {year: _create_year(scratch, seed, year) for year in (2024, 2025, 2026)}
    e1 = _post_old(scratch, seed, "2025-03-01")  # registro 1
    e2 = _post_old(scratch, seed, "2026-02-01")  # registro 2
    e3 = _post_old(scratch, seed, "2025-06-01")  # registro 3 (tardío en 2025)
    e4 = _post_old(scratch, seed, "2026-03-01", reversal_of=e1, swap=True)  # registro 4
    return seed, fys, (e1, e2, e3, e4)


def test_forwards_keeps_numbers_and_balances_and_applies_new_rules(scratch):
    seed, fys, (e1, e2, e3, e4) = _legacy_data(scratch)
    before = _rows(scratch, seed, "registration_number, sequence_number, date, reversal_of_id")
    balances = _balances(scratch, seed)

    _migrate(scratch, AFTER)
    assert _applied(scratch) == "0021_storno_and_registration_by_fiscal_year"
    # Sin renumerar ni reescribir: mismos números, fechas y vínculos.
    assert _rows(scratch, seed, "registration_number, sequence_number, date, reversal_of_id") == (
        before
    )
    assert _rows(scratch, seed, "posting_number, fiscal_year_id") == [
        (e1, 1, fys[2025]),
        (e2, 2, fys[2026]),
        (e3, 3, fys[2025]),
        (e4, 4, fys[2026]),
    ]
    assert _balances(scratch, seed) == balances
    # La reversión anterior (columnas intercambiadas) queda como histórico válido.
    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        assert _q(
            scratch,
            "SELECT line_no, debit, credit, is_storno FROM accounting_journalentryline "
            "WHERE entry_id = %s ORDER BY line_no",
            [e4],
        ) == [(1, 0, 100, False), (2, 100, 0, False)]
        audit = _q(
            scratch,
            "SELECT changes FROM core_auditlog WHERE changes->>'migration' = %s",
            [MIGRATION],
        )
    assert len(audit) == 1
    changes = audit[0][0]
    if isinstance(changes, str):  # la conexión del dueño no decodifica jsonb
        changes = json.loads(changes)
    assert changes["entries"] == 4 and changes["renumbered"] is False
    assert changes["posting_numbers"] == [1, 4]
    assert changes["registration_series_by_fiscal_year"] == {
        str(fys[2025]): {"entries": 2, "first": 1, "last": 3},
        str(fys[2026]): {"entries": 2, "first": 2, "last": 4},
    }
    assert _sequences(scratch, seed) == {
        "entry_posting": 4,
        f"entry_registration:{fys[2025]}": 3,
        f"entry_registration:{fys[2026]}": 4,
    }

    # Reglas nuevas: un ejercicio sin asientos empieza en 1; los demás siguen su serie.
    e5 = _post_new(scratch, seed, "2024-05-01")
    e6 = _post_new(scratch, seed, "2026-04-01")
    e7 = _post_new(scratch, seed, "2026-04-02", reversal_of=e2)  # storno
    rows = dict((r[0], r[1:]) for r in _rows(scratch, seed, "registration_number, posting_number"))
    assert rows[e5] == (1, 5) and rows[e6] == (5, 6) and rows[e7] == (6, 7)
    # El método anterior ya no se admite.
    with pytest.raises(DatabaseError):
        _post_old(scratch, seed, "2026-04-03")

    # Con storno o series reiniciadas, la migración no se revierte.
    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(scratch, BEFORE)
    assert _applied(scratch) == "0021_storno_and_registration_by_fiscal_year"


def test_backwards_restores_the_global_series_when_nothing_is_lost(scratch):
    seed, _, entries = _legacy_data(scratch)
    before = _rows(scratch, seed, "registration_number, sequence_number")
    _migrate(scratch, AFTER)
    _migrate(scratch, BEFORE)
    assert _applied(scratch) == "0020_purchase_invoice_reference"
    assert not _column_exists(scratch, "accounting_journalentry", "posting_number")
    assert not _column_exists(scratch, "accounting_journalentry", "fiscal_year_id")
    assert not _column_exists(scratch, "accounting_journalentryline", "is_storno")
    assert _rows(scratch, seed, "registration_number, sequence_number") == before
    assert _sequences(scratch, seed) == {"entry_registration": 4}
    # Vuelve la regla anterior y se puede migrar otra vez.
    _post_old(scratch, seed, "2026-05-01")
    _migrate(scratch, AFTER)
    assert _sequences(scratch, seed)["entry_posting"] == 5


def test_forwards_fails_if_an_entry_has_no_fiscal_year(scratch):
    _migrate(scratch, NO_FISCAL_YEARS)
    seed = _seed(scratch)
    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        _q(
            scratch,
            "INSERT INTO accounting_sequence (company_id, key, last_value) "
            "VALUES (%s, 'entry_registration', 1)",
            [seed["company"]],
        )
        number = _next(scratch, seed["company"], f"journal_entry:{seed['journal']}:2025")
        entry = _q(
            scratch,
            "INSERT INTO accounting_journalentry (company_id, journal_id, registration_number, "
            "year, sequence_number, date, description, document_reference, line_count, "
            "created_by_id, created_at) VALUES (%s, %s, 1, 2025, %s, '2025-05-01', 'x', "
            "'FAC-1', 2, %s, now()) RETURNING id",
            [seed["company"], seed["journal"], number, seed["user"]],
        )[0][0]
        for line_no, code, debit, credit in ((1, "601", 100, 0), (2, "571", 0, 100)):
            _q(
                scratch,
                "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                "account_id, debit, credit, description) VALUES (%s, %s, %s, %s, %s, %s, '')",
                [seed["company"], entry, line_no, seed["accounts"][code], debit, credit],
            )
    _migrate(scratch, BEFORE)
    with pytest.raises(DatabaseError, match="no caen en ningún ejercicio"):
        _migrate(scratch, AFTER)
    assert _applied(scratch) == "0020_purchase_invoice_reference"
    assert not _column_exists(scratch, "accounting_journalentry", "posting_number")
