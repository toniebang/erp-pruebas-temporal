"""Migraciones de la función 6a (parties 0002, invoicing 0001-0002), adelante y atrás.

Base desechable (``<base de pruebas>_inv``) creada y migrada con el rol dueño, como las
demás pruebas de migraciones; nunca toca la base de pruebas compartida ni la real.
- Sin datos de facturación: se revierten y se vuelven a aplicar limpiamente.
- Con datos (un tercero con plazo de pago, datos fiscales de una empresa): la reversión se
  niega sin tocar nada.
"""

import copy

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "invoicing_migration_check"


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_inv"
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


def _table_exists(conn, table):
    return _q(conn, "SELECT to_regclass(%s) IS NOT NULL", [table])[0][0]


def _column_exists(conn, table, column):
    return bool(
        _q(
            conn,
            "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            [table, column],
        )
    )


def _seed(conn):
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'inv@example.com', '', true, false, "
            "now()) RETURNING id",
        )[0][0]
        company = _q(
            conn,
            INSERT_COMPANY_SQL,
            ["A"],
        )[0][0]
    return user, company


def _as_company(conn, company):
    _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])


def test_round_trip_without_data_and_refusal_with_data(scratch):
    conn = scratch
    assert _table_exists(conn, "invoicing_invoice")
    assert _column_exists(conn, "parties_party", "payment_term_days")

    # Sin datos: atrás y adelante.
    _migrate(conn, [("invoicing", None), ("parties", "0001_initial")])
    assert not _table_exists(conn, "invoicing_invoice")
    assert not _column_exists(conn, "parties_party", "payment_term_days")
    _migrate(conn, MigrationExecutor(conn).loader.graph.leaf_nodes())
    assert _table_exists(conn, "invoicing_invoice")
    assert _column_exists(conn, "parties_party", "payment_term_days")

    user, company = _seed(conn)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        _q(
            conn,
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, is_customer, "
            "is_supplier, tax_id, country, legal_form, trade_register_number, address, city, "
            "email, phone, notes, is_active, created_at, created_by_id, payment_term_days) "
            "VALUES (%s, '', 'C', '', 'company', true, false, '', 'GQ', '', '', '', '', '', "
            "'', '', true, now(), %s, 30)",
            [company, user],
        )
        _q(
            conn,
            "INSERT INTO invoicing_companyfiscalprofile (company_id, legal_name, "
            "street_address, city, region, country, legal_form, trade_register_number, "
            "trade_register_place, updated_at, updated_by_id) "
            "VALUES (%s, 'Emisora SA', 'Calle 1', 'Malabo', '', 'GQ', '', '', '', now(), %s)",
            [company, user],
        )

    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(conn, [("invoicing", "0001_initial")])
    assert _q(conn, "SELECT max(name) FROM django_migrations WHERE app = 'invoicing'") == [
        ("0002_database_guarantees",)
    ]
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        assert _q(conn, "SELECT legal_name FROM invoicing_companyfiscalprofile") == [
            ("Emisora SA",)
        ]


def test_party_payment_term_revert_is_refused_when_used(scratch):
    """parties 0002: la reversión borraría el plazo de pago de los terceros; se niega."""
    conn = scratch
    user, company = _seed(conn)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        _q(
            conn,
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, is_customer, "
            "is_supplier, tax_id, country, legal_form, trade_register_number, address, city, "
            "email, phone, notes, is_active, created_at, created_by_id, payment_term_days) "
            "VALUES (%s, '', 'C', '', 'company', true, false, '', 'GQ', '', '', '', '', '', "
            "'', '', true, now(), %s, 30)",
            [company, user],
        )
    _migrate(conn, [("invoicing", None)])  # sin datos de facturación: se puede
    with pytest.raises(DatabaseError, match="plazo de pago"):
        _migrate(conn, [("parties", "0001_initial")])
    assert _column_exists(conn, "parties_party", "payment_term_days")
