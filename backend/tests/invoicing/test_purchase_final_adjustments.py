"""Últimos ajustes de la 6b tras la re-revisión:

- ``supplier_total`` es la base sin IVA de la factura del proveedor (textos);
- registrar con fecha anterior a la última FC registrada avisa (no bloquea) y el libro de
  facturas recibidas lo señala;
- el trigger de registro revalida la cuenta de proveedores (exige tercero);
- comprobación del sistema de la versión de la colación ICU ``und-x-icu`` y ningún índice
  de expresión sobre ``invoicing_supplier_number_key``.
"""

import datetime

import pytest
from django.core import checks as django_checks
from django.core.management import call_command
from django.db import DatabaseError, connection

from apps.core.tenancy import company_context
from apps.invoicing import checks as invoicing_checks
from apps.invoicing import purchase_services as services
from apps.invoicing.purchase_models import PurchaseInvoice
from apps.invoicing.purchase_reports import OUT_OF_DATE_ORDER_NOTICE, received_invoices_book
from tests.conftest import company_host

from ..accounting.helpers import _run_with_checks, db_accepts, sql
from .purchase_helpers import DAY, D, pdraft, register
from .test_purchase_database import sql_register

pytestmark = pytest.mark.django_db

BOOK = "/api/invoicing/reports/received-invoices/"
MARCH = {"date_from": "2026-03-01", "date_to": "2026-03-31"}


@pytest.fixture
def ctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


# ================================================= base sin IVA del proveedor


def test_supplier_total_is_described_as_the_base_without_vat(ctx):
    field = PurchaseInvoice._meta.get_field("supplier_total")
    assert str(field.verbose_name) == "base sin IVA de la factura del proveedor"
    assert "sin IVA" in str(field.help_text)
    with pytest.raises(services.InvoicingError, match="base sin IVA .* es obligatoria"):
        pdraft(ctx, supplier_total=None)
    invoice = pdraft(ctx, supplier_total=D("1200"))
    (warning,) = services.purchase_draft_warnings(invoice)
    assert warning.startswith("La base sin IVA de la factura del proveedor (1200)")
    with pytest.raises(services.InvoicingError, match="^La base sin IVA de la factura"):
        register(ctx, invoice)


def test_vat_warning_asks_for_the_base_without_vat(ctx):
    warning = services.VAT_NOT_REGISTERED_WARNING
    assert "base sin IVA de la factura del proveedor" in warning
    assert "No metas el IVA" not in warning  # ahora: "no metas el IVA como una línea"
    assert "no metas el IVA como una línea de gasto" in warning
    assert "producción hasta la función 7" in warning


def test_database_message_speaks_of_the_base(ctx):
    invoice = pdraft(ctx)
    sql("UPDATE invoicing_purchaseinvoice SET supplier_total = 999 WHERE id = %s", [invoice.pk])
    invoice.refresh_from_db()
    with pytest.raises(DatabaseError, match="base sin IVA de la factura del proveedor"):
        _run_with_checks(lambda: sql_register(ctx, invoice))


# ============================================ fecha anterior: aviso y libro


def _out_of_order_warnings(result):
    return [w for w in result.warnings if "fuera del orden de fechas" in w]


def test_earlier_registration_date_warns_but_registers(ctx):
    first = register(ctx, pdraft(ctx, number="A"))
    assert _out_of_order_warnings(first) == []
    same_day = register(ctx, pdraft(ctx, number="B"))
    assert _out_of_order_warnings(same_day) == []  # misma fecha: en orden

    earlier = register(
        ctx, pdraft(ctx, number="C", registration_date=DAY - datetime.timedelta(days=1))
    )
    assert earlier.invoice.number == "FC-2026-000003"
    (warning,) = _out_of_order_warnings(earlier)
    assert "2026-03-09" in warning and "FC-2026-000002 (2026-03-10)" in warning
    assert "FC-2026-000003" in warning and "libro" in warning
    assert "Cierra los periodos" in warning

    later = register(ctx, pdraft(ctx, number="D"))
    assert _out_of_order_warnings(later) == []


def test_out_of_order_warning_is_audited(ctx):
    from apps.core.models import AuditAction, AuditLog

    register(ctx, pdraft(ctx, number="A"))
    invoice = register(
        ctx, pdraft(ctx, number="B", registration_date=DAY - datetime.timedelta(days=2))
    ).invoice
    log = AuditLog.objects.get(
        object_type=invoice._meta.label, object_id=str(invoice.pk), action=AuditAction.REGISTER
    )
    assert any("fuera del orden de fechas" in w for w in log.changes["warnings"])


def test_received_book_flags_invoices_out_of_date_order(ctx):
    register(ctx, pdraft(ctx, number="A"))
    register(ctx, pdraft(ctx, number="B", registration_date=DAY - datetime.timedelta(days=3)))
    register(ctx, pdraft(ctx, number="C"))
    book = received_invoices_book(
        user=ctx.admin, date_from=datetime.date(2026, 3, 1), date_to=datetime.date(2026, 3, 31)
    )
    flags = {row.supplier_invoice_number: row.out_of_date_order for row in book.results}
    assert flags == {"A": False, "B": True, "C": False}
    assert book.out_of_date_order_count == 1


def test_received_book_without_out_of_order_has_no_notice(ctx):
    register(ctx, pdraft(ctx, number="A"))
    book = received_invoices_book(
        user=ctx.admin, date_from=datetime.date(2026, 3, 1), date_to=datetime.date(2026, 3, 31)
    )
    assert book.out_of_date_order_count == 0
    assert [row.out_of_date_order for row in book.results] == [False]


def test_received_book_api_shows_the_out_of_order_notice(
    client_for, company_a, pscene, admin_a, viewer_a
):
    client = client_for(viewer_a)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    with company_context(company_a):
        register(pscene, pdraft(pscene, number="A"))
    data = client.get(BOOK, MARCH).data
    assert data["out_of_date_order"] == {"count": 0, "notice": None}
    assert data["results"][0]["out_of_date_order"] is False

    with company_context(company_a):
        register(
            pscene, pdraft(pscene, number="B", registration_date=DAY - datetime.timedelta(days=1))
        )
    data = client.get(BOOK, MARCH).data
    assert data["out_of_date_order"] == {"count": 1, "notice": OUT_OF_DATE_ORDER_NOTICE}
    assert "POR VERIFICAR" in data["out_of_date_order"]["notice"]
    flags = {row["supplier_invoice_number"]: row["out_of_date_order"] for row in data["results"]}
    assert flags == {"A": False, "B": True}


# ========================================= trigger: revalidar cuenta de proveedores


def test_payable_account_cannot_stop_requiring_party_under_a_purchase_entry(ctx, monkeypatch):
    """El trigger de la factura revalida la cuenta de proveedores al registrar (regla del
    código y que exija tercero). Es defensa en profundidad: la contabilidad ya impide
    llegar a ese estado (una cuenta con movimientos con tercero no deja de exigirlo, y
    una que no lo exige no admite tercero), como comprueba esta prueba: entre las líneas
    del asiento y el registro, quitar "exige tercero" a la 401 falla."""
    from tests.invoicing import test_purchase_database as helpers

    payable = ctx.accounts["401"].pk
    original_sql = helpers.sql

    def sql_with_change(statement, params=None):
        if statement.startswith("UPDATE invoicing_purchaseinvoice p SET status"):
            original_sql(
                "UPDATE accounting_account SET requires_party = false WHERE id = %s", [payable]
            )
        return original_sql(statement, params)

    monkeypatch.setattr(helpers, "sql", sql_with_change)
    invoice = pdraft(ctx)
    with pytest.raises(DatabaseError, match="debe seguir exigi"):
        _run_with_checks(lambda: sql_register(ctx, invoice))
    monkeypatch.setattr(helpers, "sql", original_sql)
    db_accepts(lambda: sql_register(ctx, invoice))


def test_registration_trigger_revalidates_the_payable_account():
    query = "SELECT prosrc FROM pg_proc WHERE proname = 'invoicing_purchase_invoice_guard'"
    (source,) = sql(query)[0]
    assert "invoicing_payable_code_allowed(v_payable_code)" in source
    assert "NOT v_payable_requires_party" in source


# ======================================================= colación ICU


def test_icu_collation_version_matches_in_the_test_database():
    assert invoicing_checks.icu_collation_errors(connection) == []
    messages = django_checks.run_checks(tags=[django_checks.Tags.database], databases=["default"])
    assert [m for m in messages if m.id == invoicing_checks.ERROR_ID] == []
    call_command("check", "--database", "default")


def test_collation_version_problem_messages():
    assert invoicing_checks.collation_version_problem("153.14", "153.14") is None
    message = invoicing_checks.collation_version_problem("153.14", "154.1")
    assert "153.14 -> 154.1" in message and "REFRESH VERSION" in message
    assert "recalcular" in message and "duplicados" in message
    assert "No se conoce" in invoicing_checks.collation_version_problem(None, "153.14")


def test_icu_check_fails_with_a_clear_message_when_versions_differ(monkeypatch):
    monkeypatch.setattr(
        invoicing_checks,
        "VERSION_QUERY",
        "SELECT '153.14'::text, '154.1'::text WHERE %s IS NOT NULL",
    )
    (error,) = invoicing_checks.icu_collation_errors(connection)
    assert error.id == "invoicing.E001" and error.is_serious()
    assert "cambió de versión (153.14 -> 154.1)" in error.msg


def test_icu_check_fails_when_the_collation_is_missing(monkeypatch):
    monkeypatch.setattr(invoicing_checks, "VERSION_QUERY", "SELECT 'a', 'b' WHERE %s IS NULL")
    (error,) = invoicing_checks.icu_collation_errors(connection)
    assert "no tiene la colación ICU" in error.msg


def test_no_expression_index_uses_the_supplier_number_key():
    rows = sql(
        "SELECT indexrelid::regclass::text FROM pg_index "
        "WHERE pg_get_expr(indexprs, indrelid) LIKE '%%invoicing_supplier_number_key%%' "
        "OR pg_get_expr(indpred, indrelid) LIKE '%%invoicing_supplier_number_key%%'"
    )
    assert rows == []
