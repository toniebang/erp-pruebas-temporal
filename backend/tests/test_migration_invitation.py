"""Migración core 0014 (invitaciones, D-152) adelante y atrás, en una base desechable.

- Vacía: se deshace y se vuelve a aplicar (tabla, RLS, trigger y permisos).
- Con invitaciones: deshacerla se niega y no cambia nada (no se pierde su historial).
"""

import copy

import pytest
from django.conf import settings
from django.db import connections
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "migration_check_invitation"
BEFORE = [("core", "0013_membership_last_login")]
AFTER = [("core", "0014_invitation")]


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_migr_inv"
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


def _q(conn, statement, params=None):
    with conn.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def _table_exists(conn) -> bool:
    return _q(conn, "SELECT to_regclass('core_invitation') IS NOT NULL")[0][0]


def _migrate(conn, targets):
    MigrationExecutor(conn).migrate(targets)


def test_reversible_when_empty_and_refused_with_data(scratch):
    conn = scratch
    assert _table_exists(conn)
    _migrate(conn, BEFORE)
    assert not _table_exists(conn)
    assert not _q(conn, "SELECT 1 FROM pg_proc WHERE proname = 'core_invitation_guard'")
    _migrate(conn, AFTER)
    assert _table_exists(conn)

    company_id = _q(conn, INSERT_COMPANY_SQL, ["Migración"])[0][0]
    user_id = _q(
        conn,
        "INSERT INTO core_user (password, email, full_name, is_active, is_staff, "
        "is_superuser, date_joined) VALUES ('', 'm@example.com', '', true, false, false, "
        "now()) RETURNING id",
    )[0][0]
    with conn.cursor() as cursor:
        cursor.execute("BEGIN")
        cursor.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])
        cursor.execute(
            "INSERT INTO core_invitation (company_id, email, role, language, token_hash, "
            "created_by_id, created_at, expires_at) VALUES (%s, 'x@example.com', 'viewer', "
            "'es', repeat('a', 64), %s, now(), now() + interval '72 hours')",
            [company_id, user_id],
        )
        cursor.execute("COMMIT")
    with pytest.raises(RuntimeError, match="hay invitaciones"):
        _migrate(conn, BEFORE)
    assert _table_exists(conn)
    applied = _q(conn, "SELECT max(name) FROM django_migrations WHERE app = 'core'")[0][0]
    assert applied == "0014_invitation"


AFTER_0015 = [("core", "0015_invitation_send_limits")]


def _insert_invitation(conn, company_id, user_id, email):
    with conn.cursor() as cursor:
        cursor.execute("BEGIN")
        cursor.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])
        cursor.execute(
            "INSERT INTO core_invitation (company_id, email, role, language, token_hash, "
            "created_by_id, created_at, expires_at) VALUES (%s, %s, 'viewer', 'es', "
            "repeat('b', 64), %s, now(), now() + interval '72 hours') RETURNING id",
            [company_id, email, user_id],
        )
        invitation_id = cursor.fetchone()[0]
        cursor.execute("COMMIT")
    return invitation_id


def _as_company(conn, company_id, statement, params=None):
    with conn.cursor() as cursor:
        cursor.execute("BEGIN")
        cursor.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])
        cursor.execute(statement, params)
        rows = cursor.fetchall() if cursor.description else None
        cursor.execute("COMMIT")
    return rows


def test_0015_forwards_and_backwards_with_data(scratch):
    """0015 (topes de envío): las invitaciones existentes quedan con send_count = 1; al
    deshacerla se pierden solo los contadores y vuelve el trigger de la 0014."""
    conn = scratch
    _migrate(conn, AFTER)
    company_id = _q(conn, INSERT_COMPANY_SQL, ["Migración 0015"])[0][0]
    user_id = _q(
        conn,
        "INSERT INTO core_user (password, email, full_name, is_active, is_staff, "
        "is_superuser, date_joined) VALUES ('', 'm15@example.com', '', true, false, false, "
        "now()) RETURNING id",
    )[0][0]
    invitation_id = _insert_invitation(conn, company_id, user_id, "y@example.com")

    _migrate(conn, AFTER_0015)
    assert _as_company(
        conn, company_id, "SELECT send_count FROM core_invitation WHERE id = %s", [invitation_id]
    ) == [(1,)]
    _as_company(
        conn,
        company_id,
        "INSERT INTO core_invitationsend (company_id, invitation_id) VALUES (%s, %s)",
        [company_id, invitation_id],
    )
    with pytest.raises(Exception, match="uno en uno"):
        _as_company(
            conn,
            company_id,
            "UPDATE core_invitation SET send_count = 4 WHERE id = %s",
            [invitation_id],
        )
    _q(conn, "ROLLBACK")

    _migrate(conn, AFTER)
    assert _q(conn, "SELECT to_regclass('core_invitationsend') IS NULL")[0][0]
    rows = _as_company(
        conn, company_id, "SELECT email FROM core_invitation WHERE id = %s", [invitation_id]
    )
    assert rows == [("y@example.com",)]
    # Trigger de la 0014 restaurado: sigue impidiendo cambiar los datos de origen.
    with pytest.raises(Exception, match="datos de origen"):
        _as_company(
            conn,
            company_id,
            "UPDATE core_invitation SET email = 'z@example.com' WHERE id = %s",
            [invitation_id],
        )
    _q(conn, "ROLLBACK")

    _migrate(conn, AFTER_0015)
    assert _q(conn, "SELECT to_regclass('core_invitationsend') IS NOT NULL")[0][0]
