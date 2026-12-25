"""Migraciones accounting 0015 y 0016 (índices de los informes), adelante y atrás, y
uso del índice por prefijo de código en la consulta real del mayor (EXPLAIN).

Usa una base desechable (``<base de pruebas>_idx``), creada y migrada con el rol dueño,
como ``test_migration_journals.py``; nunca toca la base de pruebas compartida ni la real.
Solo crea y borra índices: no cambia filas.
"""

import copy

import pytest
from django.conf import settings
from django.db import connections
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

pytestmark = pytest.mark.django_db

ALIAS = "report_index_check"
BEFORE = [("accounting", "0014_account_hierarchy_activation")]
MIDDLE = [("accounting", "0015_report_indexes")]
AFTER = [("accounting", "0016_account_code_prefix_index")]
INDEXES = {
    "entry_company_date_reg": (
        "accounting_journalentry",
        "(company_id, date, registration_number)",
    ),
    "line_company_account_entry": (
        "accounting_journalentryline",
        "(company_id, account_id, entry_id)",
    ),
    "account_code_prefix": (
        "accounting_account",
        "(company_id, code varchar_pattern_ops)",
    ),
}


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_idx"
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


def _indexes(conn) -> dict[str, str]:
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT indexname, indexdef FROM pg_indexes WHERE indexname = ANY(%s)",
            [list(INDEXES)],
        )
        return dict(cursor.fetchall())


def test_report_indexes_forwards_and_backwards(scratch):
    found = _indexes(scratch)
    assert set(found) == set(INDEXES)
    for name, (table, columns) in INDEXES.items():
        assert f"ON public.{table} USING btree {columns}" in found[name]

    _migrate(scratch, MIDDLE)
    assert set(_indexes(scratch)) == set(INDEXES) - {"account_code_prefix"}

    _migrate(scratch, BEFORE)
    assert _indexes(scratch) == {}

    _migrate(scratch, AFTER)
    assert set(_indexes(scratch)) == set(INDEXES)


def test_prefix_lookup_of_the_ledger_uses_the_pattern_index(company_a, admin_a):
    """La consulta del subárbol del mayor (``reports._subtree_ids``) usa el índice
    ``account_code_prefix`` como condición de índice (no solo como filtro), con RLS, y
    devuelve exactamente el subárbol."""
    from apps.accounting import reports
    from apps.core.tenancy import company_context

    from .helpers import raw_account
    from .report_data import make_chart

    with company_context(company_a):
        make_chart(admin_a, [("6", "G"), ("60", "C"), ("601", "M"), ("6011", "A"), ("61", "T")])
        for code in range(1000, 3000):  # filas suficientes para que el plan sea realista
            raw_account(company_a.pk, str(code))
        ctx = reports._start(admin_a)
        subtree = reports._subtree_ids(ctx, "60")
        with connections["default"].cursor() as cursor:
            cursor.execute("SET LOCAL enable_seqscan = off")
            cursor.execute("EXPLAIN " + subtree.sql, subtree.params)
            plan = "\n".join(row[0] for row in cursor.fetchall())
            cursor.execute(subtree.sql, subtree.params)
            ids = {row[0] for row in cursor.fetchall()}
    assert "account_code_prefix" in plan, plan
    assert "~>=~" in plan.split("Index Cond")[1], plan
    with company_context(company_a):
        from apps.accounting.models import Account

        codes = sorted(Account.objects.filter(pk__in=ids).values_list("code", flat=True))
    assert codes == ["60", "601", "6011"]
