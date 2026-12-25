"""Migraciones de la función 2b-2b con datos, adelante y atrás: core 0008 (claves de
idempotencia) y accounting 0013 (cuentas solo de agrupación).

Base desechable propia (``<base de pruebas>_migr_idem``), creada y migrada con el rol
dueño (``MigrationExecutor``) y borrada al terminar, como en
tests/accounting/test_migration_journals.py.

Al revertir solo se pierde la tabla de claves (respuestas guardadas 24 h para repetir
peticiones); la auditoría, incluidos los registros ``load_template``, se conserva.
"""

import copy

import pytest
from django.conf import settings
from django.db import connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "migration_check_idempotency"
BEFORE = [("core", "0007_company_managers")]
AFTER = [("core", "0008_idempotency_keys")]
TABLE = "core_idempotencykey"


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_migr_idem"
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


def _table_exists(conn):
    return _q(conn, "SELECT to_regclass(%s) IS NOT NULL", [TABLE])[0][0]


def _seed(conn):
    with transaction.atomic(using=ALIAS):
        company = _q(
            conn,
            INSERT_COMPANY_SQL,
            ["Migración"],
        )[0][0]
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'migr-idem@example.com', '', true, "
            "false, now()) RETURNING id",
        )[0][0]
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        # Como la aplicación: nace pendiente y se completa con el UPDATE.
        _q(
            conn,
            f"INSERT INTO {TABLE} (company_id, user_id, endpoint, key, request_hash, "  # noqa: S608
            "created_at, expires_at) VALUES "
            "(%s, %s, 'POST /api/accounting/entries/', 'k1', repeat('a', 64), now(), now())",
            [company, user],
        )
        _q(conn, f"UPDATE {TABLE} SET response_status = 201, response_body = '{{}}'")  # noqa: S608
        _q(
            conn,
            "INSERT INTO core_auditlog (company_id, user_id, action, object_type, object_id, "
            "changes, created_at) VALUES (%s, %s, 'load_template', 'core.Company', %s, "
            '\'{"template": "syscohada_2017"}\', now())',
            [company, user, str(company)],
        )
    return company


def _audit_actions(conn, company):
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        return sorted(r[0] for r in _q(conn, "SELECT action FROM core_auditlog"))


def test_migration_backwards_and_forwards_keeps_audit(scratch):
    assert _table_exists(scratch)
    company = _seed(scratch)
    actions = _audit_actions(scratch, company)
    assert "load_template" in actions

    _migrate(scratch, BEFORE)
    assert not _table_exists(scratch)
    assert _audit_actions(scratch, company) == actions
    assert _q(
        scratch,
        "SELECT count(*) FROM pg_proc WHERE proname LIKE 'core_idempotencykey%%'",
    ) == [(0,)]

    _migrate(scratch, AFTER)
    assert _table_exists(scratch)
    enabled, forced = _q(
        scratch,
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = to_regclass(%s)",
        [TABLE],
    )[0]
    assert enabled and forced
    triggers = {
        r[0]
        for r in _q(
            scratch,
            "SELECT tgname FROM pg_trigger WHERE tgrelid = to_regclass(%s) AND NOT tgisinternal",
            [TABLE],
        )
    }
    assert triggers == {
        "core_idempotencykey_insert_guard",
        "core_idempotencykey_guard",
        "core_idempotencykey_completed",
    }
    constraints = {
        r[0]
        for r in _q(
            scratch,
            "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(%s)",
            [TABLE],
        )
    }
    assert "idempotency_response_body_size" in constraints
    role = settings.DB_APP_ROLE
    privileges = _q(
        scratch,
        "SELECT has_column_privilege(%s, %s, 'response_status', 'UPDATE'), "
        "has_column_privilege(%s, %s, 'key', 'UPDATE'), "
        "has_table_privilege(%s, %s, 'UPDATE'), "
        "has_table_privilege(%s, %s, 'DELETE'), "
        "has_table_privilege(%s, %s, 'TRUNCATE')",
        [role, TABLE] * 5,
    )[0]
    assert privileges == (True, False, False, True, False)
    assert _audit_actions(scratch, company) == actions


ACCOUNTING_BEFORE = [("accounting", "0012_journal_guarantees")]
ACCOUNTING_AFTER = [("accounting", "0013_account_allows_posting")]


def _accounts(conn, company):
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        return _q(conn, "SELECT code, name, is_active FROM accounting_account ORDER BY code")


def test_allows_posting_migration_backwards_and_forwards(scratch):
    _migrate(scratch, ACCOUNTING_BEFORE)
    company = _seed(scratch)
    with transaction.atomic(using=ALIAS):
        _q(scratch, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        _q(
            scratch,
            "INSERT INTO accounting_account (company_id, code, name, is_active, created_at) "
            "VALUES (%s, '571', 'Caja', true, now()), (%s, '6', 'Gastos', false, now())",
            [company, company],
        )
    before = _accounts(scratch, company)

    _migrate(scratch, ACCOUNTING_AFTER)
    with transaction.atomic(using=ALIAS):
        _q(scratch, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        assert _q(scratch, "SELECT bool_and(allows_posting) FROM accounting_account") == [(True,)]
        _q(scratch, "UPDATE accounting_account SET allows_posting = false WHERE code = '6'")
    source = _q(scratch, "SELECT prosrc FROM pg_proc WHERE proname = 'accounting_line_guard'")
    assert "allows_posting" in source[0][0]

    _migrate(scratch, ACCOUNTING_BEFORE)
    assert _accounts(scratch, company) == before
    columns = _q(
        scratch,
        "SELECT column_name FROM information_schema.columns WHERE table_name = "
        "'accounting_account' AND column_name = 'allows_posting'",
    )
    assert columns == []
    for name in ("accounting_line_guard", "accounting_account_guard"):
        source, config = _q(
            scratch, "SELECT prosrc, proconfig FROM pg_proc WHERE proname = %s", [name]
        )[0]
        assert "allows_posting" not in source
        assert "search_path=pg_catalog, public, pg_temp" in config

    _migrate(scratch, ACCOUNTING_AFTER)
    assert len(_accounts(scratch, company)) == 2
