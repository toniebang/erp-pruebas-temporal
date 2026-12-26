"""Garantías de la base de datos. Si fallan, las pruebas de RLS no significan nada."""

import pytest
from django.apps import apps
from django.db import DatabaseError, connection, transaction

from apps.core.models import TenantModel

pytestmark = pytest.mark.django_db

TENANT_MODELS = [
    m for m in apps.get_models() if issubclass(m, TenantModel) and not m._meta.abstract
]
APPEND_ONLY_TABLES = [
    "core_accessevent",
    "core_auditlog",
    "core_invitationsend",
    "accounting_journalentry",
    "accounting_journalentryline",
    "accounting_fiscalyear",
    "accounting_period_status_change",
    "accounting_statementnote",
    "payroll_advance",
    "payroll_advancemovement",
    "payroll_contractrevision",
    "payroll_employee",
    "payroll_employeeprofile",
    "payroll_employeevoid",
    "payroll_incident",
    "payroll_incidentrevision",
    "payroll_payrollapproval",
    "payroll_payrollsettings",
    "payroll_payslip",
    "payroll_salarypayment",
    "payroll_salarypaymentreversal",
    "payroll_vacationmovement",
]


def _fetchone(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()


def test_app_role_is_not_superuser_nor_bypassrls():
    is_super, bypass_rls = _fetchone(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
    )
    assert not is_super, "La aplicación no debe conectarse como superusuario."
    assert not bypass_rls, "La aplicación no debe tener BYPASSRLS."


def test_app_role_owns_no_table():
    """El dueño puede desactivar RLS y triggers: la aplicación no debe serlo."""
    (owned,) = _fetchone(
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user"
    )
    assert owned == 0


def test_app_role_cannot_truncate_any_table():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' "
            "AND has_table_privilege(current_user, c.oid, 'TRUNCATE')"
        )
        truncatable = [row[0] for row in cursor.fetchall()]
    assert truncatable == []


def test_append_only_list_matches_the_database():
    """Toda tabla con el trigger de inmutabilidad está en APPEND_ONLY_TABLES (y al revés),
    para que las dos pruebas siguientes cubran también las tablas nuevas."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND NOT t.tgisinternal "
            "AND t.tgname = c.relname || '_no_update_delete'"
        )
        protected = {row[0] for row in cursor.fetchall()}
    assert protected == set(APPEND_ONLY_TABLES)


def test_app_role_system_check_passes():
    """core.E001 (``check --database default``) no falla con el rol de la aplicación."""
    from apps.core.checks import check_app_role, role_problems

    assert check_app_role(databases=["default"]) == []
    assert check_app_role(databases=["owner"]) == []  # el dueño no se comprueba
    assert role_problems(False, False, False, 0) == []
    assert role_problems(True, True, True, 3) == [
        "es superusuario",
        "tiene BYPASSRLS",
        "tiene CREATEROLE",
        "es dueño (o miembro del dueño) de 3 tablas",
    ]


def test_there_is_at_least_one_tenant_model():
    assert TENANT_MODELS


@pytest.mark.parametrize("model", TENANT_MODELS, ids=lambda m: m._meta.label)
def test_every_tenant_table_has_forced_rls_with_only_the_isolation_policy(model):
    table = model._meta.db_table
    enabled, forced = _fetchone(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = to_regclass(%s)",
        [table],
    )
    assert enabled and forced
    with connection.cursor() as cursor:
        cursor.execute("SELECT policyname FROM pg_policies WHERE tablename = %s", [table])
        policies = [row[0] for row in cursor.fetchall()]
    # Una política PERMISSIVE extra se combinaría con OR y abriría la tabla.
    assert policies == [f"{table}_company_isolation"]


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_append_only_table_denies_update_delete_to_app_role(table):
    can_update, can_delete, can_insert = _fetchone(
        "SELECT has_table_privilege(current_user, %s, 'UPDATE'), "
        "has_table_privilege(current_user, %s, 'DELETE'), "
        "has_table_privilege(current_user, %s, 'INSERT')",
        [table, table, table],
    )
    # Los cambios de acceso solo los escribe su trigger (D-268).
    assert can_insert == (table != "core_accessevent")
    assert not can_update and not can_delete


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_append_only_table_has_update_delete_and_truncate_triggers(table):
    """Segunda barrera, por si alguien concede permisos de más en el futuro.

    La tabla puede tener otros triggers (p. ej. los de partida doble de los asientos);
    aquí se exige que los de inmutabilidad existan y estén activos."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname, tgenabled FROM pg_trigger "
            "WHERE tgrelid = to_regclass(%s) AND NOT tgisinternal",
            [table],
        )
        triggers = dict(cursor.fetchall())
    for name in (f"{table}_no_truncate", f"{table}_no_update_delete"):
        assert name in triggers
        assert triggers[name] != "D", f"El trigger {name} está deshabilitado."


# ------------------------------------------------- funciones blindadas (core 0004, acc. 0005)

EXPECTED_SEARCH_PATH = "search_path=pg_catalog, public, pg_temp"


def test_every_function_in_public_has_a_fixed_search_path():
    """Con search_path variable, una función resuelve los nombres según quien la llama.
    Toda función nueva debe llevar SET search_path (también en cada CREATE OR REPLACE)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT p.oid::regprocedure::text, p.proconfig FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND NOT EXISTS ("
            "  SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')"
        )
        functions = dict(cursor.fetchall())
    # Al menos las 11 conocidas (auditoría, contabilidad y la guarda de moneda base).
    assert len(functions) >= 11, functions
    unhardened = {
        name: config
        for name, config in functions.items()
        if EXPECTED_SEARCH_PATH not in (config or [])
    }
    assert unhardened == {}


def test_no_trigger_in_public_is_left_disabled():
    """Ninguna migración (p. ej. accounting 0011, que los desactiva temporalmente) deja un
    trigger de usuario desactivado. Se comprueba también que existen triggers."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, t.tgname, t.tgenabled FROM pg_trigger t "
            "JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND NOT t.tgisinternal"
        )
        triggers = cursor.fetchall()
    assert len(triggers) > 10
    assert [(table, name) for table, name, enabled in triggers if enabled == "D"] == []


def test_app_role_cannot_create_temporary_tables():
    (can_temp,) = _fetchone(
        "SELECT has_database_privilege(current_user, current_database(), 'TEMPORARY')"
    )
    assert not can_temp
    # Una tabla temporal homónima de una real engañaría a funciones sin search_path
    # fijo (pg_temp se busca primero).
    with (
        pytest.raises(DatabaseError) as excinfo,
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("CREATE TEMPORARY TABLE accounting_account (id bigint)")
    assert excinfo.value.__cause__.sqlstate == "42501"


def test_app_role_cannot_create_objects_in_public_schema():
    (can_create,) = _fetchone("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
    assert not can_create


def test_public_role_cannot_create_objects_in_public_schema():
    """core 0005. En Postgres 15+ ya es así por defecto; protege bases antiguas."""
    (granted,) = _fetchone(
        "SELECT EXISTS (SELECT 1 FROM pg_namespace n, aclexplode(n.nspacl) a "
        "WHERE n.nspname = 'public' AND a.grantee = 0 AND a.privilege_type = 'CREATE')"
    )
    assert not granted


@pytest.mark.slow
@pytest.mark.parametrize("workers", ["0", "2"])  # en serie y en paralelo (pytest-xdist)
def test_unmarked_db_test_run_alone_stops_instead_of_using_real_database(workers):
    """Una prueba que desbloquea la base sin la marca django_db, ejecutada sola, no
    crea la base de pruebas: la sesión debe detenerse antes de tocar la base real."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    target = (
        "tests/accounting/test_concurrency.py::"
        "test_currency_change_by_sql_waits_for_entry_inserted_by_sql"
    )
    # Sin las variables de xdist de este proceso: el pytest hijo es una sesión aparte.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_XDIST_")}
    result = subprocess.run(  # noqa: S603 - argumentos fijos, sin entrada externa
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", workers, target],
        cwd=Path(__file__).resolve().parent.parent,
        env=env,
        capture_output=True,
        timeout=120,
    )
    output = result.stdout.decode(errors="replace") + result.stderr.decode(errors="replace")
    assert result.returncode != 0
    assert "La base de pruebas no se ha creado" in output
    assert "passed" not in output


# ------------------------------------- nombre exacto de la base de pruebas (conftest)


def _settings_dict(name, test_name=None):
    """Plantillas con {real} = nombre de la base real."""
    from tests.conftest import _REAL_DB_NAME

    return {
        "NAME": name.format(real=_REAL_DB_NAME),
        "TEST": {"NAME": test_name.format(real=_REAL_DB_NAME) if test_name else None},
    }


def test_current_connection_uses_the_exact_test_database_name():
    from tests.conftest import (
        _REAL_DB_NAME,
        check_test_database,
        expected_test_db_name,
        xdist_worker_id,
    )

    assert connection.settings_dict["NAME"] == expected_test_db_name(connection.settings_dict)
    assert connection.settings_dict["NAME"] != _REAL_DB_NAME
    if xdist_worker_id():  # en paralelo, la base propia de este proceso
        assert connection.settings_dict["NAME"].endswith(f"_{xdist_worker_id()}")
    check_test_database(connection.settings_dict)  # no detiene la sesión


# worker: "" = sesión en serie; "gw0"/"gw1" = proceso de pytest-xdist.
@pytest.mark.parametrize(
    "name, test_name, worker",
    [
        ("{real}", None, ""),  # la base real
        ("test_{real}_otra", None, ""),  # empieza por test_ pero no es la esperada
        ("test_otra", None, ""),
        ("test_{real}", "test_{real}_gw1", "gw1"),  # con xdist se espera el sufijo
        ("{real}", "{real}", ""),  # TEST.NAME mal configurado igual que la real
        ("{real}", None, "gw0"),  # la base real, también en paralelo
        ("test_{real}", None, "gw0"),  # en paralelo, sin sufijo: la compartirían todos
        ("test_{real}_gw1", "test_{real}_gw1", "gw0"),  # la base de otro proceso
    ],
)
def test_guard_stops_the_session_unless_the_name_is_exactly_the_expected_one(
    name, test_name, worker
):
    from tests.conftest import check_test_database

    with pytest.raises(pytest.exit.Exception):
        check_test_database(_settings_dict(name, test_name), worker=worker)


@pytest.mark.parametrize(
    "name, test_name, worker",
    [("test_{real}", None, ""), ("test_{real}_gw0", "test_{real}_gw0", "gw0")],
)
def test_guard_accepts_the_expected_test_database(name, test_name, worker):
    from tests.conftest import check_test_database

    check_test_database(_settings_dict(name, test_name), worker=worker)


# ------------------------------- pruebas exclusivas en paralelo (compuerta, conftest)


def _gate_holders():
    """Sesiones con el cerrojo de la compuerta concedido: {(pid, modo)}."""
    from tests.conftest import _gate, gate_key

    rows = (
        _gate()
        .execute(
            "SELECT pid, mode FROM pg_locks WHERE locktype = 'advisory' AND granted "
            "AND ((classid::bigint << 32) | objid::bigint) = hashtext(%s)::bigint",
            [gate_key()],
        )
        .fetchall()
    )
    return set(rows)


def test_in_parallel_every_test_holds_the_shared_gate():
    from tests.conftest import _gate, _gate_connection, xdist_worker_id

    if not xdist_worker_id():  # en serie no hay compuerta ni conexión extra
        assert _gate_connection is None
        return
    own = _gate().info.backend_pid
    assert (own, "ShareLock") in _gate_holders()


@pytest.mark.exclusive
def test_in_parallel_an_exclusive_test_runs_with_no_other_test_in_progress():
    from tests.conftest import _gate, _gate_connection, xdist_worker_id

    if not xdist_worker_id():
        assert _gate_connection is None
        return
    assert _gate_holders() == {(_gate().info.backend_pid, "ExclusiveLock")}
