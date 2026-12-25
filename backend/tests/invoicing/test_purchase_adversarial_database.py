"""Pruebas adversariales de las garantías de la base para las facturas de compra
(invoicing 0004 y accounting 0020), por SQL directo con el rol de la aplicación
(``erp_app``, el de las pruebas): inmutabilidad de la factura registrada, de su asiento y
de la serie; justificante con forma de factura de venta; reutilización de asientos;
reglas de cuentas y prefijos; número normalizado; aislamiento entre empresas.

Complementan ``test_purchase_database.py``. El defecto encontrado (normalizado no ASCII
sin comprobar) se marcaba ``xfail(strict=True)``; está corregido (invoicing 0005) y su
prueba es normal, con la misma aserción.
"""

import datetime

import pytest
from django.db import connection

from apps.accounting import services as accounting
from apps.core.tenancy import company_context
from apps.invoicing.models import PurchaseInvoice, PurchaseInvoiceStatus
from apps.parties import services as party_services

from ..accounting.helpers import (
    CHECK_VIOLATION,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    UNIQUE_VIOLATION,
    db_accepts,
    db_rejects,
    raw_entry,
    sql,
)
from .purchase_helpers import DAY, SUPPLIER_DAY, D, pdraft, pln, register
from .test_purchase_database import INSERT_INVOICE, LINE, sql_register

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


@pytest.fixture
def registered(ctx):
    return register(ctx, pdraft(ctx, [pln(price="1000"), pln(price="500")])).invoice


def _manual_entry_sql(ctx, reference, *, journal=None):
    cid = ctx.supplier.company_id
    entry = raw_entry(
        cid,
        ctx.admin.pk,
        date=DAY.isoformat(),
        journal_id=(journal or ctx.journal).pk,
        document_reference=reference,
    )
    sql(
        "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, account_id, "
        "debit, credit, description) VALUES (%s, %s, 1, %s, 5, 0, ''), "
        "(%s, %s, 2, %s, 0, 5, '')",
        [cid, entry, ctx.accounts["601"].pk, cid, entry, ctx.accounts["571"].pk],
    )
    return entry


# ============================================== inmutabilidad de la registrada


@pytest.mark.parametrize(
    "assignment",
    [
        "supplier_invoice_number_normalized = 'OTRO'",
        "supplier_invoice_date = supplier_invoice_date - 1",
        "registration_date = registration_date + 1",
        "due_date = due_date + 1",
        "supplier_name = 'Otro nombre'",
        "supplier_tax_id = ''",
        "journal_entry_id = NULL",
        "fiscal_year_id = NULL",
        "sequence_number = sequence_number + 1",
        "number = 'FC-2026-000099'",
        "registered_by_id = created_by_id",
        "registered_at = now() - interval '1 day'",
        "updated_at = now()",
        "status = status",
    ],
)
def test_no_column_of_a_registered_invoice_can_change(registered, assignment):
    statement = f"UPDATE invoicing_purchaseinvoice SET {assignment} WHERE id = %s"  # noqa: S608
    assert db_rejects(lambda: sql(statement, [registered.pk])) == CHECK_VIOLATION


def test_company_and_creation_columns_are_not_updatable_by_the_app_role(ctx):
    invoice = pdraft(ctx)
    for assignment in ("company_id = company_id", "created_at = now()", "id = id"):
        statement = f"UPDATE invoicing_purchaseinvoice SET {assignment} WHERE id = %s"  # noqa: S608
        assert db_rejects(lambda s=statement: sql(s, [invoice.pk])) == INSUFFICIENT_PRIVILEGE


def test_registered_invoice_entry_and_lines_are_immutable(registered):
    entry = registered.journal_entry_id
    for statement in (
        "UPDATE accounting_journalentry SET description = 'x' WHERE id = %s",
        "UPDATE accounting_journalentry SET document_reference = 'OTRA' WHERE id = %s",
        "DELETE FROM accounting_journalentry WHERE id = %s",
        "DELETE FROM accounting_journalentryline WHERE entry_id = %s",
    ):
        state = db_rejects(lambda s=statement: sql(s, [entry]))
        assert state in (CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE), (statement, state)


def test_lines_of_a_registered_invoice_cannot_be_moved_to_a_draft(ctx, registered):
    draft = pdraft(ctx, number="OTRA")
    statement = "UPDATE invoicing_purchaseinvoiceline SET invoice_id = %s WHERE invoice_id = %s"
    assert db_rejects(lambda: sql(statement, [draft.pk, registered.pk])) == INSUFFICIENT_PRIVILEGE


def test_registered_status_cannot_be_reached_by_insert_nor_left_by_delete(ctx, registered):
    args = ["registered", "N-1", "N1", SUPPLIER_DAY, registered.pk]
    assert db_rejects(lambda: sql(INSERT_INVOICE, args)) == CHECK_VIOLATION
    statement = "DELETE FROM invoicing_purchaseinvoice WHERE status = 'registered'"
    assert db_rejects(lambda: sql(statement)) == CHECK_VIOLATION


def test_status_value_outside_the_choices_is_rejected(ctx):
    invoice = pdraft(ctx)
    statement = "UPDATE invoicing_purchaseinvoice SET status = 'cancelled' WHERE id = %s"
    assert db_rejects(lambda: sql(statement, [invoice.pk])) in (CHECK_VIOLATION, FK_VIOLATION)
    assert PurchaseInvoice.objects.get(pk=invoice.pk).status == PurchaseInvoiceStatus.DRAFT


# ======================================================================= serie


def test_sequence_cannot_be_created_for_another_year_without_invoice(ctx, registered):
    other_year = sql("SELECT id FROM accounting_fiscalyear WHERE start_date = '2025-01-01'")[0][0]
    statement = (
        "INSERT INTO invoicing_purchaseinvoicesequence (company_id, fiscal_year_id, last_value) "
        "VALUES (%s, %s, 1)"
    )
    assert (
        db_rejects(lambda: sql(statement, [registered.company_id, other_year])) == CHECK_VIOLATION
    )
    statement_2 = statement.replace("VALUES (%s, %s, 1)", "VALUES (%s, %s, 2)")
    assert (
        db_rejects(lambda: sql(statement_2, [registered.company_id, other_year])) == CHECK_VIOLATION
    )


def test_sequence_cannot_change_fiscal_year_or_company(ctx, registered):
    for assignment in ("fiscal_year_id = fiscal_year_id", "company_id = company_id"):
        statement = f"UPDATE invoicing_purchaseinvoicesequence SET {assignment}"  # noqa: S608
        assert db_rejects(lambda s=statement: sql(s)) == INSUFFICIENT_PRIVILEGE


def test_sql_registration_reusing_the_entry_of_another_invoice_is_rejected(ctx, registered):
    twin = pdraft(ctx, number=registered.supplier_invoice_number + "-B")

    def reuse():
        seq = sql(
            "UPDATE invoicing_purchaseinvoicesequence SET last_value = last_value + 1 "
            "RETURNING last_value"
        )[0][0]
        sql(
            "UPDATE invoicing_purchaseinvoice p SET status = 'registered', fiscal_year_id = "
            "%s, sequence_number = %s, number = %s, journal_entry_id = %s, registered_at = "
            "now(), registered_by_id = %s, registration_date = %s, due_date = "
            "supplier_invoice_date, supplier_name = t.name, supplier_tax_id = t.tax_id, "
            "supplier_address = t.address, supplier_city = t.city, supplier_country = "
            "t.country, supplier_kind = t.kind FROM parties_party t "
            "WHERE t.id = p.supplier_id AND p.id = %s",
            [
                registered.fiscal_year_id,
                seq,
                f"FC-2026-{seq:06d}",
                registered.journal_entry_id,
                ctx.admin.pk,
                DAY,
                twin.pk,
            ],
        )

    assert db_rejects(reuse) in (CHECK_VIOLATION, UNIQUE_VIOLATION)


def test_sql_registration_of_an_inactive_supplier_is_rejected(ctx):
    invoice = pdraft(ctx)
    party_services.set_party_active(ctx.supplier, is_active=False, user=ctx.admin)
    assert db_rejects(lambda: sql_register(ctx, invoice)) == CHECK_VIOLATION


def test_sql_registration_of_a_party_not_marked_as_supplier_is_rejected(ctx):
    invoice = pdraft(ctx)
    party_services.edit_party(ctx.supplier, user=ctx.admin, is_supplier=False)
    assert db_rejects(lambda: sql_register(ctx, invoice)) == CHECK_VIOLATION


def test_sql_registration_after_the_prefix_was_removed_is_rejected(ctx):
    from apps.invoicing import purchase_services as services

    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["64"])
    invoice = pdraft(ctx, [pln(account=ctx.accounts["641"])])
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=[])
    assert (
        db_rejects(lambda: sql_register(ctx, invoice, debit_account=ctx.accounts["641"].pk))
        == CHECK_VIOLATION
    )


def test_sql_registration_in_a_locked_period_is_rejected(ctx):
    from apps.accounting.models import AccountingPeriod

    invoice = pdraft(ctx)
    period = AccountingPeriod.objects.get(start_date=datetime.date(2026, 3, 1))
    accounting.change_period_status(period, status="locked", user=ctx.admin)
    assert db_rejects(lambda: sql_register(ctx, invoice)) == CHECK_VIOLATION


def test_sql_registration_with_a_partial_credit_is_rejected(ctx):
    """Abono al proveedor por menos del total (y el resto a otra cuenta)."""
    invoice = pdraft(ctx)

    def partial():
        seq = sql(
            "INSERT INTO invoicing_purchaseinvoicesequence (company_id, fiscal_year_id, "
            "last_value) SELECT %s, id, 1 FROM accounting_fiscalyear WHERE start_date = "
            "'2026-01-01' RETURNING last_value",
            [invoice.company_id],
        )[0][0]
        cid = invoice.company_id
        entry = raw_entry(
            cid,
            ctx.admin.pk,
            date=DAY.isoformat(),
            journal_id=ctx.journal.pk,
            document_reference=invoice.supplier_invoice_number,
            document_date=SUPPLIER_DAY.isoformat(),
        )
        sql(
            "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
            "account_id, debit, credit, description, party_id) VALUES "
            "(%s, %s, 1, %s, 1000, 0, '', NULL), (%s, %s, 2, %s, 0, 600, '', %s), "
            "(%s, %s, 3, %s, 0, 400, '', NULL)",
            [
                cid, entry, ctx.accounts["601"].pk,
                cid, entry, ctx.accounts["401"].pk, ctx.supplier.pk,
                cid, entry, ctx.accounts["571"].pk,
            ],
        )  # fmt: skip
        sql(
            "UPDATE invoicing_purchaseinvoice p SET status = 'registered', fiscal_year_id = "
            "(SELECT id FROM accounting_fiscalyear WHERE start_date = '2026-01-01'), "
            "sequence_number = %s, number = %s, journal_entry_id = %s, registered_at = now(), "
            "registered_by_id = %s, registration_date = %s, due_date = supplier_invoice_date, "
            "supplier_name = t.name, supplier_tax_id = t.tax_id, supplier_address = t.address, "
            "supplier_city = t.city, supplier_country = t.country, supplier_kind = t.kind "
            "FROM parties_party t WHERE t.id = p.supplier_id AND p.id = %s",
            [seq, f"FC-2026-{seq:06d}", entry, ctx.admin.pk, DAY, invoice.pk],
        )

    assert db_rejects(partial) == CHECK_VIOLATION


# ============================== justificante con forma de factura de venta (0020)


def test_manual_entry_with_the_sales_form_of_a_registered_supplier_number_is_rejected(ctx):
    register(ctx, pdraft(ctx, number="FV-2026-000777"))
    assert db_rejects(lambda: _manual_entry_sql(ctx, "FV-2026-000777")) == CHECK_VIOLATION


@pytest.mark.parametrize("reference", ["FV-2026-000777", "fv 2026 000777", "FV\u20132026-000777"])
def test_purchase_entry_function_outside_registration_cannot_use_the_sales_form(ctx, reference):
    """``post_purchase_invoice_entry`` salta la regla de "se parece" en el servicio; si se
    llama fuera del registro, la base lo para al confirmar."""

    def post():
        accounting.post_purchase_invoice_entry(
            journal=ctx.journal,
            date=DAY,
            description="fuera del registro",
            document_reference=reference,
            lines=[
                accounting.LineInput(account=ctx.accounts["601"], debit=D("5")),
                accounting.LineInput(account=ctx.accounts["571"], credit=D("5")),
            ],
            user=ctx.admin,
        )

    assert db_rejects(post) == CHECK_VIOLATION


def test_sales_form_reference_needs_the_exact_supplier_number(ctx):
    """La factura de compra registrada dice "FV-2026-000123"; un asiento con
    "fv-2026-000123" (otra forma) no se acepta aunque se parezca."""
    register(ctx, pdraft(ctx, number="FV-2026-000123"))
    assert db_rejects(lambda: _manual_entry_sql(ctx, "fv-2026-000123")) == CHECK_VIOLATION


# ================================================== cuentas, prefijos y número


@pytest.mark.parametrize(
    "prefixes",
    [
        ["６４"],  # ancho completo
        ["\u0666\u0664"],  # arábigo-índicas
        ["64 "],
        [" 64"],
        ["64\n"],
        ["6" + "1" * 10],
        [None],
        ["6031"],
        ["64"] * 21,
        [f"64{n:02d}" for n in range(21)],
    ],
    ids=lambda p: repr(p)[:30],
)
def test_malformed_prefixes_are_rejected_by_the_database(ctx, prefixes):
    statement = "UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = %s"
    # 22001: un prefijo de más de 10 caracteres no cabe en la columna.
    assert db_rejects(lambda: sql(statement, [prefixes])) in (CHECK_VIOLATION, "22001")


def test_two_dimensional_prefix_array_is_rejected(ctx):
    statement = "UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = '{{64},{65}}'"
    assert db_rejects(lambda: sql(statement)) == CHECK_VIOLATION


def test_null_prefix_array_is_rejected(ctx):
    statement = "UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = NULL"
    assert db_rejects(lambda: sql(statement)) in (CHECK_VIOLATION, "23502")


@pytest.mark.parametrize("change", ["deactivate", "group", "party", "child"])
def test_line_with_an_unusable_account_is_rejected_by_the_database(ctx, change):
    invoice = pdraft(ctx)
    account = ctx.accounts["605"]
    if change == "deactivate":
        accounting.set_account_active(account, is_active=False, user=ctx.admin)
    elif change == "group":
        accounting.set_account_allows_posting(account, allows_posting=False, user=ctx.admin)
    elif change == "party":
        accounting.set_account_requires_party(account, requires_party=True, user=ctx.admin)
    else:
        accounting.create_account(code="6051", name="Hija", user=ctx.admin)
    args = [invoice.company_id, invoice.pk, "1", account.pk, 1]
    assert db_rejects(lambda: sql(LINE, args)) == CHECK_VIOLATION


def test_payable_account_of_another_company_is_rejected_by_the_database(
    company_a, pscene, pscene_b
):
    with company_context(company_a):
        statement = "UPDATE invoicing_purchasingsettings SET payable_account_id = %s"
        state = db_rejects(lambda: sql(statement, [pscene_b.accounts["401"].pk]))
        assert state == FK_VIOLATION


@pytest.mark.parametrize(
    ("number", "normalized"),
    [
        ("f\x01-1", "F1"),  # ASCII: cálculo exacto (sin control, también "F1")
        ("A b", "AB"),
        ("0001", "0001"),
    ],
)
def test_ascii_normalized_number_computed_like_python(ctx, number, normalized):
    invoice = pdraft(ctx)
    db_accepts(lambda: sql(INSERT_INVOICE, ["draft", number, normalized, SUPPLIER_DAY, invoice.pk]))


@pytest.mark.parametrize(
    ("number", "normalized"),
    [
        ("0001", "1"),  # ceros a la izquierda
        ("A b", "A B"),
        ("A-1", "A1 "),
    ],
)
def test_ascii_normalized_number_mismatch_is_rejected(ctx, number, normalized):
    invoice = pdraft(ctx)
    args = ["draft", number, normalized, SUPPLIER_DAY, invoice.pk]
    assert db_rejects(lambda: sql(INSERT_INVOICE, args)) == CHECK_VIOLATION


def test_non_ascii_number_with_forged_normalized_form_is_rejected(ctx):
    register(ctx, pdraft(ctx, number="FV-1"))
    invoice = pdraft(ctx, number="OTRA")
    args = ["draft", "ＦＶ-1", "ZZZ", SUPPLIER_DAY, invoice.pk]
    assert db_rejects(lambda: sql(INSERT_INVOICE, args)) == CHECK_VIOLATION


def test_draft_currency_cannot_be_changed_by_sql(ctx):
    invoice = pdraft(ctx)
    statement = "UPDATE invoicing_purchaseinvoice SET currency = 'EUR' WHERE id = %s"
    assert db_rejects(lambda: sql(statement, [invoice.pk])) == CHECK_VIOLATION


def test_negative_total_or_amounts_are_rejected_by_the_database(ctx):
    invoice = pdraft(ctx)
    statement = "UPDATE invoicing_purchaseinvoice SET total = -1 WHERE id = %s"
    assert db_rejects(lambda: sql(statement, [invoice.pk])) == CHECK_VIOLATION
    args = [invoice.company_id, invoice.pk, "-1", ctx.accounts["601"].pk, -1]
    assert db_rejects(lambda: sql(LINE, args)) == CHECK_VIOLATION


# ======================================================= aislamiento por SQL


def test_company_b_rows_are_invisible_and_untouchable_from_company_a(
    company_a, company_b, pscene, pscene_b
):
    with company_context(company_b):
        foreign = register(pscene_b, pdraft(pscene_b)).invoice
        draft_b = pdraft(pscene_b, number="B-2")
    with company_context(company_a):
        for table in (
            "invoicing_purchaseinvoice",
            "invoicing_purchaseinvoiceline",
            "invoicing_purchaseinvoicesequence",
            "invoicing_purchasingsettings",
        ):
            rows = sql(f"SELECT count(*) FROM {table} WHERE company_id = %s", [company_b.pk])  # noqa: S608
            assert rows == [(0,)], table
        # UPDATE/DELETE de filas de B: no las ve (0 filas), no hay error ni cambio.
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE invoicing_purchaseinvoice SET notes = 'hackeada' WHERE id = %s",
                [draft_b.pk],
            )
            assert cursor.rowcount == 0
            cursor.execute("DELETE FROM invoicing_purchaseinvoice WHERE id = %s", [draft_b.pk])
            assert cursor.rowcount == 0
        # Insertar una factura con la empresa B estando en A: la RLS lo impide.
        insert = (
            "INSERT INTO invoicing_purchaseinvoice (company_id, status, supplier_id, currency, "
            "supplier_invoice_number, supplier_invoice_number_normalized, "
            "supplier_invoice_date, notes, total, supplier_total, created_at, created_by_id, "
            "updated_at, supplier_name, supplier_tax_id, supplier_address, supplier_city, "
            "supplier_country, supplier_kind) VALUES (%s, 'draft', %s, 'XAF', 'X', 'X', %s, "
            "'', 0, 0, now(), %s, now(), '', '', '', '', '', '')"
        )
        state = db_rejects(
            lambda: sql(insert, [company_b.pk, pscene_b.supplier.pk, SUPPLIER_DAY, pscene.admin.pk])
        )
        # Lo rechaza la RLS (42501) o, antes, el trigger, que lee la empresa con la RLS de
        # A y no la encuentra (23514): en ningún caso se inserta.
        assert state in (INSUFFICIENT_PRIVILEGE, FK_VIOLATION, CHECK_VIOLATION)
    with company_context(company_b):
        assert PurchaseInvoice.objects.get(pk=draft_b.pk).notes == ""
        assert PurchaseInvoice.objects.get(pk=foreign.pk).status == PurchaseInvoiceStatus.REGISTERED
