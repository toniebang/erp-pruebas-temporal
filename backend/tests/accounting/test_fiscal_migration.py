"""Migración accounting 0017 (ejercicios y periodos) con datos, adelante y atrás.

Base desechable (``<base de pruebas>_fy``) creada y migrada con el rol dueño, como
``test_migration_journals.py``; nunca toca la base de pruebas compartida ni la real.
"""

import copy

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "fiscal_migration_check"
BEFORE = [("accounting", "0016_account_code_prefix_index")]
AFTER = [("accounting", "0017_fiscal_years_periods")]
TABLES = (
    "accounting_accountingperiod",
    "accounting_fiscalyear",
    "accounting_period_status_change",
)


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_fy"
    assert name.startswith("test_") and name != _REAL_DB_NAME
    owner = {**copy.deepcopy(base), **settings.TEST_OWNER_DB_CREDENTIALS, "NAME": name}
    conn = DatabaseWrapper(owner, alias=ALIAS)
    with django_db_blocker.unblock():
        with conn._nodb_cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')
        connections[ALIAS] = conn
        try:
            MigrationExecutor(conn).migrate(MigrationExecutor(conn).loader.graph.leaf_nodes())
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


def _tables(conn):
    rows = _q(conn, "SELECT tablename FROM pg_tables WHERE tablename = ANY(%s)", [list(TABLES)])
    return sorted(r[0] for r in rows)


def _seed(conn):
    """Empresa con diario OD, cuentas 571/601 y un usuario (estado 0016, SQL directo)."""
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'fy@example.com', '', true, false, now())"
            " RETURNING id",
        )[0][0]
        company = _q(
            conn,
            INSERT_COMPANY_SQL,
            ["A"],
        )[0][0]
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


def _post(conn, seed, date):
    """Asiento por SQL directo con todas las comprobaciones inmediatas."""
    company, year = seed["company"], int(date[:4])
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)

        def next_number(key):
            return _q(
                conn,
                "INSERT INTO accounting_sequence (company_id, key, last_value) "
                "VALUES (%s, %s, 1) ON CONFLICT (company_id, key) DO UPDATE "
                "SET last_value = accounting_sequence.last_value + 1 RETURNING last_value",
                [company, key],
            )[0][0]

        registration = next_number("entry_registration")
        number = next_number(f"journal_entry:{seed['journal']}:{year}")
        entry = _q(
            conn,
            "INSERT INTO accounting_journalentry (company_id, journal_id, registration_number, "
            "year, sequence_number, date, description, document_reference, line_count, "
            "created_by_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, 'x', 'FAC-1', 2, %s, "
            "now()) RETURNING id",
            [company, seed["journal"], registration, year, number, date, seed["user"]],
        )[0][0]
        for line_no, code, debit, credit in ((1, "601", "100", "0"), (2, "571", "0", "100")):
            _q(
                conn,
                "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                "account_id, debit, credit, description) VALUES (%s, %s, %s, %s, %s, %s, '')",
                [company, entry, line_no, seed["accounts"][code], debit, credit],
            )
        _q(conn, "SET CONSTRAINTS ALL IMMEDIATE")
    return entry


def _entries(conn, seed):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        return _q(
            conn,
            "SELECT id, registration_number, sequence_number, date "
            "FROM accounting_journalentry ORDER BY id",
        )


def _create_year(conn, seed, year, *, start=None):
    """Ejercicio natural ``year`` o, con ``start``, primer ejercicio corto desde ``start``."""
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        fy = _q(
            conn,
            "INSERT INTO accounting_fiscalyear (company_id, start_date, end_date, created_at, "
            "created_by_id) VALUES (%s, coalesce(%s::date, make_date(%s, 1, 1)), "
            "make_date(%s, 12, 31), now(), %s) RETURNING id",
            [seed["company"], start, year, year, seed["user"]],
        )[0][0]
        _q(
            conn,
            "INSERT INTO accounting_accountingperiod (company_id, fiscal_year_id, start_date, "
            "end_date, status) SELECT %s, %s, greatest(m::date, fy.start_date), "
            "(m + interval '1 month')::date - 1, 'open' "
            "FROM accounting_fiscalyear fy, generate_series("
            "date_trunc('month', fy.start_date::timestamp), "
            "make_date(%s, 12, 1)::timestamp, interval '1 month') AS m "
            "WHERE fy.id = %s ORDER BY m",
            [seed["company"], fy, year, fy],
        )


def test_fiscal_year_migration_forwards_and_backwards_with_data(scratch):
    _migrate(scratch, BEFORE)
    assert _tables(scratch) == []
    seed = _seed(scratch)
    # Antes de la 0017 no había límite hacia atrás (D-025).
    _post(scratch, seed, "2025-05-01")
    before = _entries(scratch, seed)

    _migrate(scratch, AFTER)
    assert _applied(scratch) == "0017_fiscal_years_periods"
    assert _tables(scratch) == sorted(TABLES)
    # Los asientos existentes no cambian; la empresa no recibe ejercicios automáticamente
    # y no puede contabilizar hasta que se cree el primero.
    assert _entries(scratch, seed) == before
    with pytest.raises(DatabaseError) as excinfo:
        _post(scratch, seed, "2025-05-02")
    assert excinfo.value.__cause__.sqlstate == "23514"
    assert _entries(scratch, seed) == before

    # Sin ejercicios, la reversión de la migración no pierde nada: se permite.
    _migrate(scratch, BEFORE)
    assert _tables(scratch) == []
    assert _entries(scratch, seed) == before
    _post(scratch, seed, "2025-05-03")  # vuelve la regla anterior

    _migrate(scratch, AFTER)
    # El primer ejercicio debe cubrir el asiento más antiguo (2025-05-01).
    with pytest.raises(DatabaseError, match="asiento más antiguo"):
        _create_year(scratch, seed, 2025, start="2025-05-02")
    _create_year(scratch, seed, 2025, start="2025-05-01")
    _post(scratch, seed, "2025-06-01")
    with pytest.raises(DatabaseError) as excinfo:
        _post(scratch, seed, "2024-12-31")
    assert excinfo.value.__cause__.sqlstate == "23514"
    assert len(_entries(scratch, seed)) == 3


def test_backward_migration_refuses_to_lose_fiscal_years(scratch):
    seed = _seed(scratch)
    _create_year(scratch, seed, 2025)
    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(scratch, BEFORE)
    assert _applied(scratch) == "0017_fiscal_years_periods"
    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        assert _q(scratch, "SELECT count(*) FROM accounting_fiscalyear") == [(1,)]
        assert _q(scratch, "SELECT count(*) FROM accounting_accountingperiod") == [(12,)]
