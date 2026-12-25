"""Garantías de la base para la facturación (migración invoicing 0002), por SQL directo
con el rol de la aplicación: inmutabilidad de las emitidas, borradores, líneas,
numeración sin huecos, moneda base, reversión del asiento y aislamiento."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.tenancy import company_context
from apps.invoicing.models import Invoice

from ..accounting.helpers import (
    CHECK_VIOLATION,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    raw_entry,
    sql,
)
from .helpers import draft, issue, ln

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


@pytest.fixture
def issued(ctx):
    return issue(ctx, draft(ctx, [ln(price="1000"), ln(price="500")])).invoice


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


# ---------------------------------------------------------------- facturas emitidas


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE invoicing_invoice SET notes = 'cambiada' WHERE id = %s",
        "UPDATE invoicing_invoice SET total = total + 1 WHERE id = %s",
        "UPDATE invoicing_invoice SET customer_name = 'Otro' WHERE id = %s",
        "UPDATE invoicing_invoice SET status = 'draft', number = NULL WHERE id = %s",
        "DELETE FROM invoicing_invoice WHERE id = %s",
    ],
)
def test_issued_invoice_cannot_be_updated_or_deleted(issued, statement):
    assert db_rejects(lambda: sql(statement, [issued.pk])) == CHECK_VIOLATION


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM invoicing_invoiceline WHERE invoice_id = %s",
        "INSERT INTO invoicing_invoiceline (company_id, invoice_id, line_no, description, "
        "quantity, unit_price, discount_percent, account_id, amount) "
        "SELECT company_id, invoice_id, 9, 'extra', 1, 1, 0, account_id, 1 "
        "FROM invoicing_invoiceline WHERE invoice_id = %s LIMIT 1",
    ],
)
def test_issued_invoice_lines_cannot_change(issued, statement):
    assert db_rejects(lambda: sql(statement, [issued.pk])) == CHECK_VIOLATION


def test_app_role_cannot_update_lines_or_truncate(issued):
    assert (
        _sqlstate(lambda: sql("UPDATE invoicing_invoiceline SET description = 'x'"))
        == INSUFFICIENT_PRIVILEGE
    )
    for table in ("invoicing_invoice", "invoicing_invoiceline", "invoicing_invoicesequence"):
        assert _sqlstate(lambda t=table: sql(f"TRUNCATE {t}")) == INSUFFICIENT_PRIVILEGE
    assert _sqlstate(lambda: sql("DELETE FROM invoicing_invoicesequence")) == INSUFFICIENT_PRIVILEGE
    assert (
        _sqlstate(lambda: sql("UPDATE invoicing_invoice SET created_by_id = created_by_id"))
        == INSUFFICIENT_PRIVILEGE
    )


def test_draft_can_be_edited_and_deleted_by_sql(ctx):
    invoice = draft(ctx)
    db_accepts(lambda: sql("UPDATE invoicing_invoice SET notes = 'ok' WHERE id = %s", [invoice.pk]))
    db_accepts(lambda: sql("DELETE FROM invoicing_invoiceline WHERE invoice_id = %s", [invoice.pk]))
    db_accepts(lambda: sql("DELETE FROM invoicing_invoice WHERE id = %s", [invoice.pk]))


def test_invoice_cannot_be_inserted_already_issued(ctx):
    invoice = draft(ctx)
    statement = (
        "INSERT INTO invoicing_invoice (company_id, status, customer_id, currency, notes, total, "
        "created_at, created_by_id, updated_at, issuer_legal_name, issuer_tax_id, "
        "issuer_street_address, issuer_city, issuer_region, issuer_country, issuer_legal_form, "
        "issuer_trade_register_number, issuer_trade_register_place, customer_name, "
        "customer_tax_id, customer_address, customer_city, customer_country, customer_kind) "
        "SELECT company_id, %s, customer_id, currency, '', 0, now(), created_by_id, now(), "
        "'', '', '', '', '', '', '', '', '', '', '', '', '', '', '' "
        "FROM invoicing_invoice WHERE id = %s"
    )
    assert db_rejects(lambda: sql(statement, ["issued", invoice.pk])) in (
        CHECK_VIOLATION,
        "23514",
    )
    db_accepts(lambda: sql(statement, ["draft", invoice.pk]))


# ------------------------------------------------------------------------ líneas


def test_line_amount_must_match_rounded_computation(ctx):
    invoice = draft(ctx)
    base = (
        "INSERT INTO invoicing_invoiceline (company_id, invoice_id, line_no, description, "
        "quantity, unit_price, discount_percent, account_id, amount) "
        "VALUES (%s, %s, 5, 'x', 1, 0.5, 0, %s, %s)"
    )
    args = [invoice.company_id, invoice.pk, ctx.accounts["701"].pk]
    assert db_rejects(lambda: sql(base, [*args, 0])) == CHECK_VIOLATION  # 0.5 -> 1
    db_accepts(lambda: sql(base, [*args, 1]))


def test_line_account_must_be_class_7_in_database(ctx):
    invoice = draft(ctx)
    statement = (
        "INSERT INTO invoicing_invoiceline (company_id, invoice_id, line_no, description, "
        "quantity, unit_price, discount_percent, account_id, amount) "
        "VALUES (%s, %s, 5, 'x', 1, 1, 0, %s, 1)"
    )
    for code in ("601", "411"):
        account = ctx.accounts[code]
        assert (
            db_rejects(lambda a=account: sql(statement, [invoice.company_id, invoice.pk, a.pk]))
            == CHECK_VIOLATION
        )


def test_invoice_of_another_company_is_invisible_and_unreachable(
    company_a, company_b, scene, scene_b
):
    with company_context(company_b):
        foreign = draft(scene_b)
    with company_context(company_a):
        assert sql("SELECT count(*) FROM invoicing_invoice WHERE id = %s", [foreign.pk]) == [(0,)]
        assert not Invoice.objects.filter(pk=foreign.pk).exists()
        statement = (
            "INSERT INTO invoicing_invoiceline (company_id, invoice_id, line_no, description, "
            "quantity, unit_price, discount_percent, account_id, amount) "
            "VALUES (%s, %s, 9, 'x', 1, 1, 0, %s, 1)"
        )
        assert db_rejects(
            lambda: sql(statement, [company_a.pk, foreign.pk, scene.accounts["701"].pk])
        ) in (FK_VIOLATION, "23503")


# -------------------------------------------------------------------- numeración


def test_sequence_cannot_skip_or_go_back(issued):
    assert (
        db_rejects(lambda: sql("UPDATE invoicing_invoicesequence SET last_value = last_value + 2"))
        == CHECK_VIOLATION
    )
    assert (
        db_rejects(lambda: sql("UPDATE invoicing_invoicesequence SET last_value = 1"))
        == CHECK_VIOLATION
    )


def test_sequence_increment_without_invoice_is_a_gap(issued):
    # Avanzar la serie sin emitir la factura con ese número: el trigger diferido lo
    # rechaza al confirmar.
    assert (
        db_rejects(lambda: sql("UPDATE invoicing_invoicesequence SET last_value = last_value + 1"))
        == CHECK_VIOLATION
    )


def test_issue_by_sql_with_a_number_not_from_the_sequence_is_rejected(ctx, issued):
    other = draft(ctx)
    # Mismo número que la ya emitida (la serie no ha avanzado) -> único o regla del número.
    statement = (
        "UPDATE invoicing_invoice SET status = 'issued', fiscal_year_id = %s, "
        "sequence_number = 5, number = 'FV-2026-000005', journal_entry_id = %s, "
        "issued_at = now(), issued_by_id = %s, due_date = issue_date, "
        "issuer_legal_name = 'A', issuer_tax_id = 'B', issuer_street_address = 'C', "
        "issuer_city = 'D', issuer_country = 'GQ', customer_name = 'E' WHERE id = %s"
    )
    args = [issued.fiscal_year_id, issued.journal_entry_id, ctx.admin.pk, other.pk]
    assert db_rejects(lambda: sql(statement, args)) == CHECK_VIOLATION


def test_issue_by_sql_needs_a_matching_entry(ctx, issued):
    """Aunque la serie dé el número, el asiento debe ser de esta factura: uno cualquiera
    (otra fecha, otro justificante, sin cliente) se rechaza."""
    other = draft(ctx)
    fiscal_year = issued.fiscal_year_id

    def attempt():
        sql(
            "UPDATE invoicing_invoicesequence SET last_value = last_value + 1 "
            "WHERE fiscal_year_id = %s",
            [fiscal_year],
        )
        entry = raw_entry(ctx.customer.company_id, ctx.admin.pk, date="2026-03-10")
        sql(
            "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
            "account_id, debit, credit, description) VALUES "
            "(%s, %s, 1, %s, 1000, 0, ''), (%s, %s, 2, %s, 0, 1000, '')",
            [
                ctx.customer.company_id,
                entry,
                ctx.accounts["571"].pk,
                ctx.customer.company_id,
                entry,
                ctx.accounts["701"].pk,
            ],
        )
        sql(
            "UPDATE invoicing_invoice SET status = 'issued', fiscal_year_id = %s, "
            "sequence_number = 2, number = 'FV-2026-000002', journal_entry_id = %s, "
            "issued_at = now(), issued_by_id = %s, due_date = issue_date, "
            "issuer_legal_name = 'A', issuer_tax_id = 'B', issuer_street_address = 'C', "
            "issuer_city = 'D', issuer_country = 'GQ', customer_name = 'E' WHERE id = %s",
            [fiscal_year, entry, ctx.admin.pk, other.pk],
        )

    assert db_rejects(attempt) == CHECK_VIOLATION


# --------------------------------------------------- moneda base y reversión por SQL


def test_base_currency_change_by_sql_is_rejected_with_invoices(company_a, ctx):
    draft(ctx)
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE core_company SET base_currency = 'EUR' WHERE id = %s", [company_a.pk]
            )
        )
        == CHECK_VIOLATION
    )


def test_invoice_entry_reversal_by_sql_is_rejected(ctx, issued):
    def attempt():
        raw_entry(
            ctx.customer.company_id,
            ctx.admin.pk,
            date="2026-03-10",
            reversal_of_id=issued.journal_entry_id,
            line_count=3,
        )

    assert db_rejects(attempt) == CHECK_VIOLATION


def test_profile_and_settings_cannot_be_deleted(ctx):
    for table in ("invoicing_companyfiscalprofile", "invoicing_invoicingsettings"):
        assert _sqlstate(lambda t=table: sql(f"DELETE FROM {t}"))  # noqa: S608 == INSUFFICIENT_PRIVILEGE


def test_invoicing_functions_have_fixed_search_path():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT proname FROM pg_proc WHERE proname LIKE 'invoicing_%%' "
            "AND (proconfig IS NULL OR NOT EXISTS (SELECT 1 FROM unnest(proconfig) c "
            "WHERE c LIKE 'search_path=%%'))"
        )
        assert cursor.fetchall() == []
