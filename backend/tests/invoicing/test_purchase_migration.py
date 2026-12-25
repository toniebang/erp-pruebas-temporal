"""Migraciones de la función 6b (core 0012, invoicing 0003-0005, accounting 0020, parties
0003), adelante y atrás, en una base desechable (``<base de pruebas>_pinv``) migrada con el
rol dueño.

- Sin datos de compras: se revierten (las tablas desaparecen y la función del
  justificante reservado vuelve a la versión de la 0019) y se vuelven a aplicar.
- Con datos (configuración de compras o un borrador de factura de compra): la reversión
  se niega sin tocar nada.
- Correcciones de las revisiones (invoicing 0005, parties 0003): la reversión se niega si
  se perdería información (base sin IVA según el proveedor distinta del total, plazo de pago como
  proveedor); sin ella, se revierten y al volver a aplicarlas la base según el proveedor
  de las facturas existentes es su total.
"""

import copy

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "purchase_migration_check"
BEFORE_6B = [
    ("accounting", "0019_invoice_reference_reserved"),
    ("invoicing", "0002_database_guarantees"),
    ("core", "0011_subdomain_audit_and_reserved"),
]


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_pinv"
    assert name.startswith("test_") and name != _REAL_DB_NAME
    owner = {**copy.deepcopy(base), **settings.TEST_OWNER_DB_CREDENTIALS, "NAME": name}
    conn = DatabaseWrapper(owner, alias=ALIAS)
    with django_db_blocker.unblock():
        with conn._nodb_cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')
        connections[ALIAS] = conn
        try:
            _migrate(conn, _leaves(conn))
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


def _table_exists(conn, table):
    return _q(conn, "SELECT to_regclass(%s) IS NOT NULL", [table])[0][0]


def _reference_function_mentions_purchases(conn):
    body = _q(
        conn,
        "SELECT prosrc FROM pg_proc WHERE proname = 'accounting_invoice_reference_reserved'",
    )[0][0]
    return "invoicing_purchaseinvoice" in body


def _applied(conn, app):
    return _q(conn, "SELECT max(name) FROM django_migrations WHERE app = %s", [app])[0][0]


def _seed(conn):
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'pinv@example.com', '', true, false, "
            "now()) RETURNING id",
        )[0][0]
        company = _q(conn, INSERT_COMPANY_SQL, ["A"])[0][0]
        # Quien crea una factura de compra es administrador o contador (invoicing 0005).
        _q(
            conn,
            "INSERT INTO core_membership (user_id, company_id, role, is_active, created_at) "
            "VALUES (%s, %s, 'admin', true, now())",
            [user, company],
        )
    return user, company


def _as_company(conn, company):
    _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company)])


def test_round_trip_without_data(scratch):
    conn = scratch
    assert _table_exists(conn, "invoicing_purchaseinvoice")
    assert _reference_function_mentions_purchases(conn)

    _migrate(conn, BEFORE_6B)
    for table in (
        "invoicing_purchaseinvoice",
        "invoicing_purchaseinvoiceline",
        "invoicing_purchaseinvoicesequence",
        "invoicing_purchasingsettings",
    ):
        assert not _table_exists(conn, table)
    assert not _reference_function_mentions_purchases(conn)
    assert _q(conn, "SELECT count(*) FROM pg_proc WHERE proname LIKE 'invoicing_purchase%%'") == [
        (0,)
    ]
    assert _table_exists(conn, "invoicing_invoice")  # la 6a sigue intacta

    _migrate(conn, _leaves(conn))
    assert _table_exists(conn, "invoicing_purchaseinvoice")
    assert _reference_function_mentions_purchases(conn)


@pytest.mark.parametrize("data", ["settings", "draft"])
def test_revert_is_refused_with_purchase_data(scratch, data):
    conn = scratch
    user, company = _seed(conn)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        if data == "settings":
            _q(
                conn,
                "INSERT INTO invoicing_purchasingsettings (company_id, extra_expense_prefixes, "
                "updated_at, updated_by_id) VALUES (%s, '{}', now(), %s)",
                [company, user],
            )
        else:
            supplier = _q(
                conn,
                "INSERT INTO parties_party (company_id, code, name, trade_name, kind, "
                "is_customer, is_supplier, tax_id, country, legal_form, trade_register_number, "
                "address, city, email, phone, notes, is_active, created_at, created_by_id) "
                "VALUES (%s, '', 'P', '', 'company', false, true, '', 'GQ', '', '', '', '', "
                "'', '', '', true, now(), %s) RETURNING id",
                [company, user],
            )[0][0]
            _q(
                conn,
                "INSERT INTO invoicing_purchaseinvoice (company_id, status, supplier_id, "
                "currency, supplier_invoice_number, supplier_invoice_number_normalized, "
                "supplier_invoice_date, notes, total, supplier_total, created_at, created_by_id, "
                "updated_at, supplier_name, supplier_tax_id, supplier_address, supplier_city, "
                "supplier_country, supplier_kind) VALUES (%s, 'draft', %s, 'XAF', 'F-1', "
                "'F1', '2026-01-02', '', 0, 0, now(), %s, now(), '', '', '', '', '', '')",
                [company, supplier, user],
            )

    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(conn, BEFORE_6B)
    assert _applied(conn, "invoicing") == "0004_purchase_guarantees"
    assert _table_exists(conn, "invoicing_purchaseinvoice")
    # accounting 0020 depende de invoicing 0004: se deshizo antes (cada migración va en su
    # transacción) sin perder datos; volver a migrar la restaura.
    assert _applied(conn, "accounting") == "0019_invoice_reference_reserved"
    _migrate(conn, _leaves(conn))
    assert _reference_function_mentions_purchases(conn)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        table = (
            "invoicing_purchasingsettings" if data == "settings" else "invoicing_purchaseinvoice"
        )
        assert _q(conn, f"SELECT count(*) FROM {table}") == [(1,)]  # noqa: S608


AFTER_REVIEW_FIXES_REVERTED = [("invoicing", "0004_purchase_guarantees")]
BEFORE_SUPPLIER_TERM = [("parties", "0002_party_payment_term")]


def _column_exists(conn, table, column):
    return _q(
        conn,
        "SELECT count(*) FROM information_schema.columns WHERE table_name = %s "
        "AND column_name = %s",
        [table, column],
    ) == [(1,)]


def _function_exists(conn, name):
    return _q(conn, "SELECT count(*) FROM pg_proc WHERE proname = %s", [name])[0][0] > 0


def test_review_fixes_revert_only_without_losing_information(scratch):
    conn = scratch
    user, company = _seed(conn)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        supplier = _q(
            conn,
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, "
            "is_customer, is_supplier, tax_id, country, legal_form, trade_register_number, "
            "address, city, email, phone, notes, is_active, created_at, created_by_id, "
            "supplier_payment_term_days) VALUES (%s, '', 'P', '', 'company', false, true, '', "
            "'GQ', '', '', '', '', '', '', '', true, now(), %s, 30) RETURNING id",
            [company, user],
        )[0][0]
        invoice = _q(
            conn,
            "INSERT INTO invoicing_purchaseinvoice (company_id, status, supplier_id, "
            "currency, supplier_invoice_number, supplier_invoice_number_normalized, "
            "supplier_invoice_date, notes, total, supplier_total, created_at, created_by_id, "
            "updated_at, supplier_name, supplier_tax_id, supplier_address, supplier_city, "
            "supplier_country, supplier_kind) VALUES (%s, 'draft', %s, 'XAF', 'F-1', "
            "'F1', '2026-01-02', '', 0, 500, now(), %s, now(), '', '', '', '', '', '') "
            "RETURNING id",
            [company, supplier, user],
        )[0][0]

    # Base según el proveedor distinta del total: no se revierte la 0005.
    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(conn, AFTER_REVIEW_FIXES_REVERTED)
    assert _applied(conn, "invoicing") == "0005_purchase_review_fixes"
    assert _column_exists(conn, "invoicing_purchaseinvoice", "supplier_total")

    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        _q(conn, "UPDATE invoicing_purchaseinvoice SET supplier_total = 0 WHERE id = %s", [invoice])
    _migrate(conn, AFTER_REVIEW_FIXES_REVERTED)
    assert _applied(conn, "invoicing") == "0004_purchase_guarantees"
    assert not _column_exists(conn, "invoicing_purchaseinvoice", "supplier_total")
    assert not _function_exists(conn, "invoicing_supplier_number_key")
    assert not _function_exists(conn, "invoicing_payable_code_allowed")

    # Plazo de pago como proveedor: no se revierte la parties 0003.
    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(conn, BEFORE_SUPPLIER_TERM)
    assert _applied(conn, "parties") == "0003_party_supplier_payment_term"
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        _q(
            conn,
            "UPDATE parties_party SET supplier_payment_term_days = NULL WHERE id = %s",
            [supplier],
        )
    _migrate(conn, BEFORE_SUPPLIER_TERM)
    assert _applied(conn, "parties") == "0002_party_payment_term"
    assert not _column_exists(conn, "parties_party", "supplier_payment_term_days")

    # Otra vez adelante: el borrador conserva sus datos y su total según el proveedor es
    # su total; el normalizado lo calcula la base.
    _migrate(conn, _leaves(conn))
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)
        assert _q(
            conn,
            "SELECT total, supplier_total, supplier_invoice_number_normalized "
            "FROM invoicing_purchaseinvoice WHERE id = %s",
            [invoice],
        ) == [(0, 0, "F1")]
        assert _q(
            conn, "SELECT supplier_payment_term_days FROM parties_party WHERE id = %s", [supplier]
        ) == [(None,)]
