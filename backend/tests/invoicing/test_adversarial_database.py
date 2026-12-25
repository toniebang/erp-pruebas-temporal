"""Pruebas adversariales de las garantías de la base (migración invoicing 0002).

SQL directo con el rol de la aplicación (erp_app) y defensa en profundidad: se anulan
comprobaciones del servicio (monkeypatch) para ver que la base rechaza igualmente.
Complementan ``test_database.py`` sin repetirlo.
"""

import pytest
from django.db import DatabaseError, transaction

from apps.accounting import services as accounting_services
from apps.core.models import Role
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import Invoice, InvoiceSequence, InvoiceStatus
from apps.invoicing.services import InvoicingError

from ..accounting.helpers import (
    CHECK_VIOLATION,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    sql,
)
from .helpers import draft, issue

pytestmark = pytest.mark.django_db

LINE_INSERT = (
    "INSERT INTO invoicing_invoiceline (company_id, invoice_id, line_no, description, "
    "quantity, unit_price, discount_percent, account_id, amount) "
    "VALUES (%s, %s, %s, 'x', %s, %s, %s, %s, %s)"
)


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


@pytest.fixture
def issued(ctx):
    return issue(ctx, draft(ctx)).invoice


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


# -------------------------------------------------------------- emitidas inmutables


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE invoicing_invoice SET notes = notes WHERE id = %s",  # sin cambio real
        "UPDATE invoicing_invoice SET status = status WHERE id = %s",
        "UPDATE invoicing_invoice SET due_date = due_date + 1 WHERE id = %s",
        "UPDATE invoicing_invoice SET issuer_tax_id = 'OTRO' WHERE id = %s",
        "UPDATE invoicing_invoice SET customer_address = 'otra' WHERE id = %s",
        "UPDATE invoicing_invoice SET journal_entry_id = NULL, status = 'draft', "
        "fiscal_year_id = NULL, sequence_number = NULL, number = NULL, issued_at = NULL, "
        "issued_by_id = NULL WHERE id = %s",
    ],
)
def test_issued_invoice_rejects_any_update_even_without_real_change(issued, statement):
    assert db_rejects(lambda: sql(statement, [issued.pk])) == CHECK_VIOLATION


def test_lines_of_issued_invoice_cannot_be_updated_or_deleted_one_by_one(issued):
    line = issued.lines.get()
    assert (
        _sqlstate(
            lambda: sql("UPDATE invoicing_invoiceline SET amount = 1 WHERE id = %s", [line.pk])
        )
        == INSUFFICIENT_PRIVILEGE
    )
    assert (
        db_rejects(lambda: sql("DELETE FROM invoicing_invoiceline WHERE id = %s", [line.pk]))
        == CHECK_VIOLATION
    )


def test_issued_invoice_entry_lines_cannot_be_changed(issued):
    entry_line = issued.journal_entry.lines.order_by("line_no").first()
    state = _sqlstate(
        lambda: sql(
            "UPDATE accounting_journalentryline SET debit = debit + 1 WHERE id = %s",
            [entry_line.pk],
        )
    )
    assert state in (CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE)


# -------------------------------------------------------------------- borradores


def test_draft_currency_cannot_be_changed_or_created_in_eur(ctx):
    invoice = draft(ctx)
    assert (
        db_rejects(
            lambda: sql("UPDATE invoicing_invoice SET currency = 'EUR' WHERE id = %s", [invoice.pk])
        )
        == CHECK_VIOLATION
    )


def test_draft_company_and_creator_columns_are_not_writable(ctx, company_b):
    invoice = draft(ctx)
    for statement in (
        "UPDATE invoicing_invoice SET company_id = %s WHERE id = %s",
        "UPDATE invoicing_invoice SET created_at = now() WHERE id = %s AND %s > 0",
    ):
        args = [company_b.pk, invoice.pk] if "company_id" in statement else [invoice.pk, 1]
        assert _sqlstate(lambda s=statement, a=args: sql(s, a)) == INSUFFICIENT_PRIVILEGE


def test_draft_cannot_be_marked_issued_alone(ctx):
    invoice = draft(ctx)
    state = db_rejects(
        lambda: sql("UPDATE invoicing_invoice SET status = 'issued' WHERE id = %s", [invoice.pk])
    )
    assert state in (CHECK_VIOLATION, FK_VIOLATION)  # sin ejercicio: "no existe" (23503)


def test_draft_total_tampered_by_sql_makes_the_service_fail_closed(ctx):
    invoice = draft(ctx)
    db_accepts(lambda: sql("UPDATE invoicing_invoice SET total = 5 WHERE id = %s", [invoice.pk]))
    with pytest.raises(InvoicingError, match="no coincide"):
        issue(ctx, invoice)
    assert not InvoiceSequence.objects.exists()


# ------------------------------------------------------------------------ líneas


@pytest.mark.parametrize(
    ("quantity", "price", "discount", "amount", "accepted"),
    [
        ("99999999999999.9999", "1", "0", "100000000000000", True),
        ("99999999999999.9999", "1", "0", "99999999999999", False),
        ("1", "2.5", "0", "3", True),
        ("1", "2.5", "0", "2", False),  # redondeo bancario: rechazado
        ("3", "1", "33.33", "2", True),
        ("1", "1", "100.01", "0", False),  # descuento fuera de rango
        ("0", "1", "0", "0", False),  # cantidad cero
        ("1", "-1", "0", "0", False),  # precio negativo
    ],
)
def test_line_guard_checks_amount_and_ranges(ctx, quantity, price, discount, amount, accepted):
    invoice = draft(ctx)
    args = [
        invoice.company_id,
        invoice.pk,
        9,
        quantity,
        price,
        discount,
        ctx.accounts["701"].pk,
        amount,
    ]
    if accepted:
        db_accepts(lambda: sql(LINE_INSERT, args))
    else:
        assert db_rejects(lambda: sql(LINE_INSERT, args)) == CHECK_VIOLATION


def test_line_cannot_use_a_deactivated_or_grouping_revenue_account(ctx, admin_a):
    invoice = draft(ctx)
    inactive = accounting_services.create_account(code="708", name="Vieja", user=admin_a)
    accounting_services.set_account_active(inactive, is_active=False, user=admin_a)
    accounting_services.create_account(code="7061", name="Sub", user=admin_a)  # 706 agrupa
    for account in (inactive, ctx.accounts["706"]):
        args = [invoice.company_id, invoice.pk, 9, "1", "1", "0", account.pk, "1"]
        assert db_rejects(lambda a=args: sql(LINE_INSERT, a)) == CHECK_VIOLATION


# -------------------------------------------------------------------- numeración


def test_new_series_cannot_start_above_one(ctx):
    from apps.accounting.models import FiscalYear

    fy = FiscalYear.objects.get(start_date__year=2024)
    statement = (
        "INSERT INTO invoicing_invoicesequence (company_id, fiscal_year_id, last_value) "
        "VALUES (%s, %s, %s)"
    )
    assert db_rejects(lambda: sql(statement, [fy.company_id, fy.pk, 2])) == CHECK_VIOLATION
    # Empezar en 1 sin emitir la factura número 1: hueco, rechazado al confirmar.
    assert db_rejects(lambda: sql(statement, [fy.company_id, fy.pk, 1])) == CHECK_VIOLATION


def test_series_cannot_move_to_another_fiscal_year(issued):
    from apps.accounting.models import FiscalYear

    other = FiscalYear.objects.get(start_date__year=2024)
    state = _sqlstate(
        lambda: sql("UPDATE invoicing_invoicesequence SET fiscal_year_id = %s", [other.pk])
    )
    assert state == INSUFFICIENT_PRIVILEGE


# ------------------------------------- defensa en profundidad (servicio anulado)


def test_database_rejects_issue_by_a_viewer_even_if_the_service_allowed_it(
    ctx, member, monkeypatch
):
    viewer = member(Role.VIEWER)
    invoice = draft(ctx)
    monkeypatch.setattr(services, "require_company_role", lambda *a, **k: None)
    monkeypatch.setattr(accounting_services, "require_company_role", lambda *a, **k: None)
    with pytest.raises(DatabaseError):
        services.issue_invoice(invoice, user=viewer)
    assert Invoice.objects.get(pk=invoice.pk).status == InvoiceStatus.DRAFT
    assert not InvoiceSequence.objects.exists()


def test_database_rejects_issue_without_issuer_data_even_if_the_service_allowed_it(
    ctx, admin_a, monkeypatch
):
    services.update_fiscal_profile(user=admin_a, legal_name="")
    invoice = draft(ctx)
    monkeypatch.setattr(services, "_missing_issuer_data", lambda *a: [])
    with pytest.raises(DatabaseError):
        services.issue_invoice(invoice, user=admin_a)
    assert Invoice.objects.get(pk=invoice.pk).status == InvoiceStatus.DRAFT


def test_database_rejects_issue_date_out_of_order_even_if_the_service_allowed_it(ctx, monkeypatch):
    """Se anula la comprobación del servicio haciendo que el agregado de la última fecha
    devuelva None: el trigger ``invoicing_invoice_guard`` debe rechazarla igualmente."""
    import datetime

    issue(ctx, draft(ctx, issue_date=datetime.date(2026, 3, 20)))
    late = draft(ctx, issue_date=datetime.date(2026, 3, 10))
    real_filter = Invoice.objects.filter

    class _NoLast:
        def exclude(self, *a, **k):
            return self

        def aggregate(self, *a, **k):
            return {"last_date": None}

    def fake_filter(*args, **kwargs):
        if kwargs.get("status") == InvoiceStatus.ISSUED and "fiscal_year" in kwargs:
            return _NoLast()
        return real_filter(*args, **kwargs)

    monkeypatch.setattr(Invoice.objects, "filter", fake_filter)
    with pytest.raises(DatabaseError):
        issue(ctx, late)
    monkeypatch.undo()
    assert Invoice.objects.get(pk=late.pk).status == InvoiceStatus.DRAFT
    assert InvoiceSequence.objects.get().last_value == 1


def test_database_rejects_issue_to_an_inactive_customer_even_if_the_service_allowed_it(
    ctx, admin_a, monkeypatch
):
    from apps.parties import services as party_services

    invoice = draft(ctx)
    party_services.edit_party(ctx.customer, user=admin_a, is_customer=False, is_supplier=True)
    monkeypatch.setattr(services, "_check_customer", lambda customer: customer)
    with pytest.raises(DatabaseError):
        services.issue_invoice(invoice, user=admin_a)
    assert Invoice.objects.get(pk=invoice.pk).status == InvoiceStatus.DRAFT
