"""Migración invoicing 0011 (versión de los borradores, hallazgo menor 5 de la F6),
adelante y atrás, en una base desechable (``<base de pruebas>_iver``) migrada con el rol
dueño.

- Las facturas existentes (venta y compra) quedan con la versión 1.
- El rol de la aplicación puede actualizar la columna; el trigger de versión existe.
- La reversión quita columnas, permisos, CHECK, triggers y función sin tocar el resto de
  datos; se puede volver a aplicar.
"""

import copy

import pytest
from django.conf import settings
from django.db import connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = [pytest.mark.django_db, pytest.mark.slow]

ALIAS = "invoice_version_migration_check"
BEFORE = [("invoicing", "0010_invoice_delivery_date")]
TABLES = ("invoicing_invoice", "invoicing_purchaseinvoice")


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_iver"
    assert name.startswith("test_") and name != _REAL_DB_NAME
    owner = {**copy.deepcopy(base), **settings.TEST_OWNER_DB_CREDENTIALS, "NAME": name}
    conn = DatabaseWrapper(owner, alias=ALIAS)
    with django_db_blocker.unblock():
        with conn._nodb_cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')
        connections[ALIAS] = conn
        try:
            MigrationExecutor(conn).migrate(BEFORE)
            yield conn
        finally:
            conn.close()
            del connections[ALIAS]
            with conn._nodb_cursor() as cursor:
                cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')


def _leaves(conn):
    return MigrationExecutor(conn).loader.graph.leaf_nodes()


def _migrate(conn, targets):
    MigrationExecutor(conn).migrate(targets)


def _q(conn, statement, params=None):
    with conn.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def _columns(conn):
    return {
        table
        for (table,) in _q(
            conn,
            "SELECT table_name FROM information_schema.columns "
            "WHERE column_name = 'version' AND table_name = ANY(%s)",
            [list(TABLES)],
        )
    }


def _app_can_update(conn):
    return all(
        _q(
            conn,
            "SELECT has_column_privilege(%s, %s, 'version', 'UPDATE')",
            [settings.DB_APP_ROLE, table],
        )[0][0]
        for table in TABLES
    )


def _triggers(conn):
    return {
        name
        for (name,) in _q(
            conn,
            "SELECT tgname FROM pg_trigger WHERE tgname IN "
            "('invoicing_invoice_version_guard', 'invoicing_purchase_invoice_version_guard')",
        )
    }


def _seed(conn):
    """Empresa, usuario, tercero, un borrador de venta y uno de compra (SQL del dueño)."""
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'iver@example.com', '', true, false, "
            "now()) RETURNING id",
        )[0][0]
        company = _q(conn, INSERT_COMPANY_SQL, ["A"])[0][0]
        _q(
            conn,
            "INSERT INTO core_membership (user_id, company_id, role, is_active, created_at) "
            "VALUES (%s, %s, 'admin', true, now())",
            [user, company],
        )
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        party = _q(
            conn,
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, "
            "is_customer, is_supplier, tax_id, country, legal_form, trade_register_number, "
            "address, city, email, phone, notes, is_active, created_at, created_by_id) "
            "VALUES (%s, '', 'C', '', 'company', true, true, '', 'GQ', '', '', '', '', "
            "'', '', '', true, now(), %s) RETURNING id",
            [company, user],
        )[0][0]
        invoice = _q(
            conn,
            "INSERT INTO invoicing_invoice (company_id, status, customer_id, currency, notes, "
            "total, issuer_legal_name, issuer_tax_id, issuer_street_address, issuer_city, "
            "issuer_region, issuer_country, issuer_legal_form, issuer_trade_register_number, "
            "issuer_trade_register_place, customer_name, customer_tax_id, customer_address, "
            "customer_city, customer_country, customer_kind, created_at, created_by_id, "
            "updated_at) VALUES (%s, 'draft', %s, 'XAF', '', 0, '', '', '', '', '', '', '', "
            "'', '', '', '', '', '', '', '', now(), %s, now()) RETURNING id",
            [company, party, user],
        )[0][0]
        purchase = _q(
            conn,
            "INSERT INTO invoicing_purchaseinvoice (company_id, status, supplier_id, currency, "
            "supplier_invoice_number, supplier_invoice_number_normalized, "
            "supplier_invoice_date, notes, total, supplier_total, supplier_name, "
            "supplier_tax_id, supplier_address, supplier_city, supplier_country, "
            "supplier_kind, created_at, created_by_id, updated_at) VALUES (%s, 'draft', %s, "
            "'XAF', 'F-1', 'F1', '2026-03-01', '', 0, 1, '', '', '', '', '', '', now(), %s, "
            "now()) RETURNING id",
            [company, party, user],
        )[0][0]
    return company, invoice, purchase


def _versions(conn, company, invoice, purchase):
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        return (
            _q(conn, "SELECT version FROM invoicing_invoice WHERE id = %s", [invoice])[0][0],
            _q(conn, "SELECT version FROM invoicing_purchaseinvoice WHERE id = %s", [purchase])[0][
                0
            ],
        )


def test_forward_fills_version_1_and_reverts_cleanly(scratch):
    conn = scratch
    assert _columns(conn) == set()
    company, invoice, purchase = _seed(conn)

    _migrate(conn, _leaves(conn))
    assert _columns(conn) == set(TABLES)
    assert _app_can_update(conn)
    assert _triggers(conn) == {
        "invoicing_invoice_version_guard",
        "invoicing_purchase_invoice_version_guard",
    }
    assert _versions(conn, company, invoice, purchase) == (1, 1)

    _migrate(conn, BEFORE)
    assert _columns(conn) == set()
    assert _triggers(conn) == set()
    assert _q(
        conn, "SELECT count(*) FROM pg_proc WHERE proname = 'invoicing_document_version_guard'"
    ) == [(0,)]
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        assert _q(conn, "SELECT count(*) FROM invoicing_invoice WHERE id = %s", [invoice]) == [(1,)]
        assert _q(
            conn, "SELECT count(*) FROM invoicing_purchaseinvoice WHERE id = %s", [purchase]
        ) == [(1,)]

    _migrate(conn, _leaves(conn))
    assert _columns(conn) == set(TABLES) and _app_can_update(conn)
    assert _versions(conn, company, invoice, purchase) == (1, 1)
