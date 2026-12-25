"""Migración invoicing 0006 (idioma de la factura de venta), adelante y atrás, en una base
desechable (``<base de pruebas>_ilang``) migrada con el rol dueño.

- Las facturas existentes reciben ``es`` al aplicarla.
- La reversión se niega si alguna factura está en francés (se perdería el idioma); sin
  ellas, quita la columna y el permiso de columna.
"""

import copy

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "invoice_language_migration_check"
BEFORE = [("invoicing", "0005_purchase_review_fixes")]


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_ilang"
    assert name.startswith("test_") and name != _REAL_DB_NAME
    owner = {**copy.deepcopy(base), **settings.TEST_OWNER_DB_CREDENTIALS, "NAME": name}
    conn = DatabaseWrapper(owner, alias=ALIAS)
    with django_db_blocker.unblock():
        with conn._nodb_cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')
        connections[ALIAS] = conn
        try:
            _migrate(conn, BEFORE)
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


def _has_column(conn):
    return _q(
        conn,
        "SELECT count(*) FROM information_schema.columns WHERE table_name = "
        "'invoicing_invoice' AND column_name = 'language'",
    ) == [(1,)]


def _app_can_update_column(conn):
    return _q(
        conn,
        "SELECT has_column_privilege(%s, 'invoicing_invoice', 'language', 'UPDATE')",
        [settings.DB_APP_ROLE],
    )[0][0]


def _seed_draft(conn):
    """Empresa, usuario, cliente y un borrador de factura de venta (SQL del dueño)."""
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'ilang@example.com', '', true, false, "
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
        customer = _q(
            conn,
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, "
            "is_customer, is_supplier, tax_id, country, legal_form, trade_register_number, "
            "address, city, email, phone, notes, is_active, created_at, created_by_id) "
            "VALUES (%s, '', 'C', '', 'company', true, false, '', 'GQ', '', '', '', '', "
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
            [company, customer, user],
        )[0][0]
    return company, invoice


def _language(conn, company, invoice):
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        return _q(conn, "SELECT language FROM invoicing_invoice WHERE id = %s", [invoice])[0][0]


def test_forward_fills_and_revert_without_losing_data(scratch):
    conn = scratch
    assert not _has_column(conn)
    company, invoice = _seed_draft(conn)

    _migrate(conn, _leaves(conn))
    assert _has_column(conn)
    assert _app_can_update_column(conn)
    assert _language(conn, company, invoice) == "es"  # relleno de las existentes
    # DEFAULT 'es' en la base y CHECK de idiomas.
    assert _q(
        conn,
        "SELECT column_default FROM information_schema.columns WHERE table_name = "
        "'invoicing_invoice' AND column_name = 'language'",
    )[0][0].startswith("'es'")
    assert _q(
        conn,
        "SELECT count(*) FROM pg_constraint WHERE conname = 'invoice_language_valid'",
    ) == [(1,)]

    # En francés: la reversión se niega y no cambia nada.
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        _q(conn, "UPDATE invoicing_invoice SET language = 'fr' WHERE id = %s", [invoice])
    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(conn, BEFORE)
    assert _has_column(conn)
    assert _language(conn, company, invoice) == "fr"

    # En español: se revierte (columna y permiso fuera) y se vuelve a aplicar.
    with transaction.atomic(using=ALIAS):
        _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])
        _q(conn, "UPDATE invoicing_invoice SET language = 'es' WHERE id = %s", [invoice])
    _migrate(conn, BEFORE)
    assert not _has_column(conn)
    _migrate(conn, _leaves(conn))
    assert _has_column(conn) and _app_can_update_column(conn)
    assert _language(conn, company, invoice) == "es"
