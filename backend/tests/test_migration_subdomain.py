"""Migración core 0010 (subdominio por empresa, D-111) con datos, adelante y atrás.

Base desechable propia (``<base de pruebas>_migr_sub``), creada y migrada con el rol dueño
y borrada al terminar, como en tests/test_migration_idempotency.py.

- Adelante: las empresas existentes reciben ``empresa-<id>``; columna NOT NULL y única,
  CHECK de formato y de reservados, trigger de inmutabilidad para el rol de la aplicación.
- Atrás: solo si todos los subdominios son los derivados (no se pierde nada); si el
  proveedor asignó alguno distinto, se niega y no cambia nada.

Migración core 0011 (auditoría del cambio de subdominio y reservados ampliados):

- Adelante: no toca datos; restricción única con nombre ``company_subdomain_unique``,
  CHECK de reservados regenerado y trigger de auditoría (un registro por cambio).
- Si una empresa ya tiene un subdominio que pasa a estar reservado, falla con un mensaje
  claro y no cambia nada.
- Atrás: vuelve al estado de la 0010 sin perder datos (la auditoría escrita se queda).
"""

import copy
import json

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db

ALIAS = "migration_check_subdomain"
APP_ALIAS = "migration_check_subdomain_app"
BEFORE = [("core", "0009_auditlog_issue_action")]
AFTER = [("core", "0010_company_subdomain")]
AFTER_0011 = [("core", "0011_subdomain_audit_and_reserved")]


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_migr_sub"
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


def _app_connection(owner_conn):
    """Conexión con el rol de la aplicación a la base desechable."""
    settings_dict = {
        **copy.deepcopy(owner_conn.settings_dict),
        **settings.TEST_APP_DB_CREDENTIALS,
    }
    return DatabaseWrapper(settings_dict, alias=APP_ALIAS)


def _has_column(conn):
    return bool(
        _q(
            conn,
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'core_company' AND column_name = 'subdomain'",
        )
    )


def _companies(conn):
    return _q(conn, "SELECT id, name, base_currency, is_active FROM core_company ORDER BY id")


def _seed(conn, names):
    """Empresas creadas ANTES de la 0010 (sin subdominio)."""
    with transaction.atomic(using=ALIAS):
        return [
            _q(
                conn,
                "INSERT INTO core_company (name, tax_id, base_currency, is_active, created_at) "
                "VALUES (%s, '', 'XAF', %s, now()) RETURNING id",
                [name, active],
            )[0][0]
            for name, active in names
        ]


def _set_subdomain(conn, company, value):
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        return _q(conn, "UPDATE core_company SET subdomain = %s WHERE id = %s", [value, company])


def test_migration_forwards_and_backwards_with_data(scratch):
    _migrate(scratch, BEFORE)
    assert not _has_column(scratch)
    ids = _seed(scratch, [("Uno", True), ("Dos", False), ("Tres", True)])
    before = _companies(scratch)

    _migrate(scratch, AFTER)

    assert _has_column(scratch)
    assert _companies(scratch) == before
    rows = _q(scratch, "SELECT id, subdomain FROM core_company ORDER BY id")
    assert rows == [(pk, f"empresa-{pk}") for pk in ids]
    nullable = _q(
        scratch,
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_name = 'core_company' AND column_name = 'subdomain'",
    )
    assert nullable == [("NO",)]
    constraints = {
        r[0]
        for r in _q(
            scratch, "SELECT conname FROM pg_constraint WHERE conrelid = 'core_company'::regclass"
        )
    }
    assert {"company_subdomain_format", "company_subdomain_not_reserved"} <= constraints
    unique = _q(
        scratch,
        "SELECT count(*) FROM pg_constraint c JOIN pg_attribute a "
        "ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
        "WHERE c.conrelid = 'core_company'::regclass AND c.contype = 'u' "
        "AND a.attname = 'subdomain'",
    )
    assert unique == [(1,)]
    triggers = {
        r[0]
        for r in _q(
            scratch,
            "SELECT tgname FROM pg_trigger "
            "WHERE tgrelid = 'core_company'::regclass AND NOT tgisinternal",
        )
    }
    assert "core_company_subdomain_guard" in triggers
    # app.company_id vacío tras el relleno (no se queda fijado en la sesión).
    assert _q(scratch, "SELECT coalesce(current_setting('app.company_id', true), '')") == [("",)]

    # Atrás: todos los subdominios son los derivados, se puede.
    _migrate(scratch, BEFORE)
    assert not _has_column(scratch)
    assert _companies(scratch) == before
    assert _q(
        scratch,
        "SELECT count(*) FROM pg_proc WHERE proname = 'core_company_subdomain_guard'",
    ) == [(0,)]

    # Y otra vez adelante: mismos subdominios derivados.
    _migrate(scratch, AFTER)
    assert _q(scratch, "SELECT id, subdomain FROM core_company ORDER BY id") == rows


def test_migration_backwards_refuses_to_lose_an_assigned_subdomain(scratch):
    _migrate(scratch, BEFORE)
    (company,) = _seed(scratch, [("Asignada", True)])
    _migrate(scratch, AFTER)
    _set_subdomain(scratch, company, "asignada-sa")  # como el comando, con el dueño

    with pytest.raises(DatabaseError, match="subdominio"):
        _migrate(scratch, BEFORE)

    assert _has_column(scratch)
    assert _q(scratch, "SELECT subdomain FROM core_company WHERE id = %s", [company]) == [
        ("asignada-sa",)
    ]


def test_migrated_subdomain_is_immutable_for_the_app_role(scratch, django_db_blocker):
    _migrate(scratch, BEFORE)
    (company,) = _seed(scratch, [("Inmutable", True)])
    _migrate(scratch, AFTER)

    app = _app_connection(scratch)
    try:
        with app.cursor() as cursor:
            cursor.execute("SELECT current_user")
            assert cursor.fetchone()[0] == settings.DB_APP_ROLE
            cursor.execute("BEGIN")
            cursor.execute("SELECT set_config('app.company_id', %s, true)", [str(company)])
            with pytest.raises(DatabaseError) as excinfo:
                cursor.execute(
                    "UPDATE core_company SET subdomain = 'cambiada' WHERE id = %s", [company]
                )
            cursor.execute("ROLLBACK")
            assert excinfo.value.__cause__.sqlstate == "23514"
            # El resto de la empresa sí lo puede cambiar (RLS: la empresa activa).
            cursor.execute("BEGIN")
            cursor.execute("SELECT set_config('app.company_id', %s, true)", [str(company)])
            cursor.execute("UPDATE core_company SET name = 'Renombrada' WHERE id = %s", [company])
            cursor.execute("COMMIT")
    finally:
        app.close()
    assert _q(scratch, "SELECT name, subdomain FROM core_company WHERE id = %s", [company]) == [
        ("Renombrada", f"empresa-{company}")
    ]
    # El dueño (comando change_company_subdomain) sí puede.
    _set_subdomain(scratch, company, "nuevo-nombre")
    assert _q(scratch, "SELECT subdomain FROM core_company WHERE id = %s", [company]) == [
        ("nuevo-nombre",)
    ]


# ============================================================================ core 0011


def _constraints(conn):
    return {
        r[0]
        for r in _q(
            conn, "SELECT conname FROM pg_constraint WHERE conrelid = 'core_company'::regclass"
        )
    }


def _triggers(conn):
    return {
        r[0]
        for r in _q(
            conn,
            "SELECT tgname FROM pg_trigger "
            "WHERE tgrelid = 'core_company'::regclass AND NOT tgisinternal",
        )
    }


def _unique_on_subdomain(conn):
    return _q(
        conn,
        "SELECT count(*) FROM pg_constraint c JOIN pg_attribute a "
        "ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
        "WHERE c.conrelid = 'core_company'::regclass AND c.contype = 'u' "
        "AND a.attname = 'subdomain'",
    )[0][0]


def _subdomain_audit(conn):
    """Auditoría de core.Company de todas las empresas (la RLS, forzada también para el
    dueño, solo deja ver la de la empresa activa: se recorre una a una)."""
    rows = []
    for (company,) in _q(conn, "SELECT id FROM core_company ORDER BY id"):
        with transaction.atomic(using=ALIAS):
            _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
            rows += _q(
                conn,
                "SELECT id, company_id, user_id, action, object_id, changes FROM core_auditlog "
                "WHERE object_type = 'core.Company' AND company_id = %s",
                [company],
            )
    # Django desactiva la conversión de jsonb del driver: llega como texto.
    return [(*row[1:5], json.loads(row[5])) for row in sorted(rows)]


def _all_subdomains(conn):
    return _q(conn, "SELECT id, name, subdomain, is_active FROM core_company ORDER BY id")


def test_migration_0011_forwards_and_backwards_with_data(scratch):
    _migrate(scratch, BEFORE)
    ids = _seed(scratch, [("Uno", True), ("Dos", False)])
    _migrate(scratch, AFTER)
    _set_subdomain(scratch, ids[1], "dos-asignada")
    before = _all_subdomains(scratch)
    assert "core_company_subdomain_audit" not in _triggers(scratch)

    _migrate(scratch, AFTER_0011)

    assert _all_subdomains(scratch) == before
    assert {
        "company_subdomain_unique",
        "company_subdomain_format",
        "company_subdomain_not_reserved",
    } <= _constraints(scratch)
    assert _unique_on_subdomain(scratch) == 1
    assert {"core_company_subdomain_guard", "core_company_subdomain_audit"} <= _triggers(scratch)
    assert _subdomain_audit(scratch) == []  # migrar no audita nada

    # Un cambio con el dueño: exactamente un registro, source=sql sin operador.
    _set_subdomain(scratch, ids[0], "uno-nuevo")
    owner_role = settings.TEST_OWNER_DB_CREDENTIALS["USER"]
    audit = [
        (
            ids[0],
            None,
            "update",
            str(ids[0]),
            {
                "subdomain": {"old": f"empresa-{ids[0]}", "new": "uno-nuevo"},
                "source": "sql",
                "operator": None,
                "db_role": owner_role,
            },
        )
    ]
    assert _subdomain_audit(scratch) == audit
    # Con operador en la sesión (lo que fija el comando): source=command.
    with transaction.atomic(using=ALIAS):
        _q(scratch, "SELECT set_config('app.audit_operator', 'op@proveedor.example', true)")
        _q(scratch, "SELECT set_config('app.company_id', %s, true)", [str(ids[1])])
        _q(scratch, "UPDATE core_company SET subdomain = 'dos-otra' WHERE id = %s", [ids[1]])
    last = _subdomain_audit(scratch)[-1][4]
    assert (last["source"], last["operator"]) == ("command", "op@proveedor.example")
    # Los valores de sesión eran locales a la transacción.
    assert _q(
        scratch,
        "SELECT coalesce(current_setting('app.company_id', true), ''), "
        "coalesce(current_setting('app.audit_operator', true), '')",
    ) == [("", "")]
    # Ahora "soporte" está reservado en la base.
    with pytest.raises(DatabaseError, match="company_subdomain_not_reserved"):
        _set_subdomain(scratch, ids[0], "soporte")
    after = _all_subdomains(scratch)
    audit_rows = _subdomain_audit(scratch)
    assert len(audit_rows) == 2

    # Atrás: a la 0010 sin perder datos; se va el trigger de auditoría y su función.
    _migrate(scratch, AFTER)
    assert _all_subdomains(scratch) == after
    assert _subdomain_audit(scratch) == audit_rows
    assert "core_company_subdomain_audit" not in _triggers(scratch)
    assert "core_company_subdomain_guard" in _triggers(scratch)
    assert _q(
        scratch, "SELECT count(*) FROM pg_proc WHERE proname = 'core_company_subdomain_audit'"
    ) == [(0,)]
    assert _unique_on_subdomain(scratch) == 1
    assert "company_subdomain_unique" not in _constraints(scratch)
    # En la 0010 el cambio ya no se audita y "soporte" no estaba reservado.
    _set_subdomain(scratch, ids[0], "soporte")
    assert _subdomain_audit(scratch) == audit_rows
    _set_subdomain(scratch, ids[0], "uno-nuevo")

    # Y otra vez adelante.
    _migrate(scratch, AFTER_0011)
    assert _all_subdomains(scratch) == after
    assert "core_company_subdomain_audit" in _triggers(scratch)


def test_migration_0011_refuses_a_newly_reserved_subdomain(scratch):
    _migrate(scratch, BEFORE)
    ids = _seed(scratch, [("Soporte SA", True), ("Normal", True), ("Portal", True)])
    _migrate(scratch, AFTER)
    _set_subdomain(scratch, ids[0], "soporte")
    _set_subdomain(scratch, ids[2], "portal")
    before = _all_subdomains(scratch)

    with pytest.raises(DatabaseError) as excinfo:
        _migrate(scratch, AFTER_0011)

    message = str(excinfo.value)
    assert "pasa a estar reservado" in message
    assert f"{ids[0]} (soporte)" in message and f"{ids[2]} (portal)" in message
    assert "change_company_subdomain" in message
    assert str(ids[1]) + " (" not in message
    # Nada cambió: sigue en la 0010.
    assert _all_subdomains(scratch) == before
    assert "core_company_subdomain_audit" not in _triggers(scratch)
    assert "company_subdomain_unique" not in _constraints(scratch)
    applied = _q(
        scratch,
        "SELECT name FROM django_migrations WHERE app = 'core' ORDER BY id DESC LIMIT 1",
    )
    assert applied == [("0010_company_subdomain",)]

    # Tras reasignarlos, la migración pasa.
    _set_subdomain(scratch, ids[0], "soporte-sa")
    _set_subdomain(scratch, ids[2], "portal-sa")
    _migrate(scratch, AFTER_0011)
    assert "core_company_subdomain_audit" in _triggers(scratch)
