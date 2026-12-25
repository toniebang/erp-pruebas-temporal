"""Garantías de la base para las facturas de compra (migraciones invoicing 0004 y
accounting 0020), por SQL directo con el rol de la aplicación (``erp_app``):
inmutabilidad, borradores, líneas, número normalizado, número del proveedor único entre
registradas, registro completo por SQL (control positivo y variantes rechazadas),
numeración sin huecos, moneda base, reversión, justificante FV y aislamiento."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounting.models import FiscalYear
from apps.core.models import Role
from apps.core.tenancy import company_context
from apps.invoicing.models import PurchaseInvoice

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
from .purchase_helpers import DAY, SUPPLIER_DAY, pdraft, pln, register

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


@pytest.fixture
def registered(ctx):
    return register(ctx, pdraft(ctx, [pln(price="1000"), pln(price="500")])).invoice


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def _next_sequence(company_id, fiscal_year_id):
    return sql(
        "INSERT INTO invoicing_purchaseinvoicesequence (company_id, fiscal_year_id, last_value) "
        "VALUES (%s, %s, 1) ON CONFLICT (company_id, fiscal_year_id) DO UPDATE SET "
        "last_value = invoicing_purchaseinvoicesequence.last_value + 1 RETURNING last_value",
        [company_id, fiscal_year_id],
    )[0][0]


def sql_register(ctx, invoice, *, user=None, **override):
    """Registra ``invoice`` (borrador de 1000 en la 601) solo con SQL, como lo haría el
    servicio. ``override`` cambia una pieza para comprobar que la base la rechaza:
    ``number``, ``reference``, ``credit_account``, ``credit_party``, ``debit_account``,
    ``journal``, ``entry_date``, ``document_date``, ``skip_sequence``."""
    cid = invoice.company_id
    user = user or ctx.admin
    fiscal_year = FiscalYear.objects.get(start_date__lte=DAY, end_date__gte=DAY)
    seq = override["sequence"] if "sequence" in override else _next_sequence(cid, fiscal_year.pk)
    entry = raw_entry(
        cid,
        user.pk,
        date=override.get("entry_date", DAY.isoformat()),
        journal_id=override.get("journal", ctx.journal.pk),
        document_reference=override.get("reference", invoice.supplier_invoice_number),
        document_date=override.get("document_date", SUPPLIER_DAY.isoformat()),
    )
    total = invoice.total
    sql(
        "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, account_id, "
        "debit, credit, description, party_id) VALUES "
        "(%s, %s, 1, %s, %s, 0, '', NULL), (%s, %s, 2, %s, 0, %s, '', %s)",
        [
            cid,
            entry,
            override.get("debit_account", ctx.accounts["601"].pk),
            total,
            cid,
            entry,
            override.get("credit_account", ctx.accounts["401"].pk),
            total,
            override.get("credit_party", ctx.supplier.pk),
        ],
    )
    number = override.get("number", f"FC-2026-{seq:06d}")
    sql(
        "UPDATE invoicing_purchaseinvoice p SET status = 'registered', fiscal_year_id = %s, "
        "sequence_number = %s, number = %s, journal_entry_id = %s, registered_at = now(), "
        "registered_by_id = %s, registration_date = %s, due_date = supplier_invoice_date, "
        "supplier_name = t.name, supplier_tax_id = t.tax_id, supplier_address = t.address, "
        "supplier_city = t.city, supplier_country = t.country, supplier_kind = t.kind "
        "FROM parties_party t WHERE t.id = p.supplier_id AND p.id = %s",
        [fiscal_year.pk, seq, number, entry, user.pk, DAY, invoice.pk],
    )


# ------------------------------------------------------- registro completo por SQL


def test_full_sql_registration_is_accepted(ctx):
    invoice = pdraft(ctx)
    db_accepts(lambda: sql_register(ctx, invoice))
    assert PurchaseInvoice.objects.get(pk=invoice.pk).number == "FC-2026-000001"


@pytest.mark.parametrize(
    "override",
    [
        {"number": "FC-2026-000009"},
        {"number": "FC-2025-000001"},
        {"reference": "OTRO"},
        {"document_date": "2026-03-06"},
        {"entry_date": "2026-03-09"},
        {"credit_party": None},
        {"debit_account": "605"},
    ],
    ids=lambda o: next(iter(o)),
)
def test_sql_registration_with_inconsistent_piece_is_rejected(ctx, override):
    invoice = pdraft(ctx)
    if override.get("debit_account") == "605":
        override = {"debit_account": ctx.accounts["605"].pk}
    assert db_rejects(lambda: sql_register(ctx, invoice, **override)) in (
        CHECK_VIOLATION,
        UNIQUE_VIOLATION,
    )


def test_sql_registration_credit_to_another_account_is_rejected(ctx):
    invoice = pdraft(ctx)
    # 411 exige tercero; con el proveedor como tercero la línea es válida para la
    # contabilidad, pero no es la cuenta de proveedores configurada.
    assert (
        db_rejects(lambda: sql_register(ctx, invoice, credit_account=ctx.accounts["411"].pk))
        == CHECK_VIOLATION
    )


def test_sql_registration_in_another_journal_is_rejected(ctx):
    invoice = pdraft(ctx)
    od = sql("SELECT id FROM accounting_journal WHERE code = 'OD'")[0][0]
    assert db_rejects(lambda: sql_register(ctx, invoice, journal=od)) == CHECK_VIOLATION


def test_sql_registration_by_viewer_is_rejected(ctx, member):
    viewer = member(Role.VIEWER)
    invoice = pdraft(ctx)
    assert db_rejects(lambda: sql_register(ctx, invoice, user=viewer)) == CHECK_VIOLATION


def test_sql_registration_skipping_the_sequence_is_rejected(ctx):
    invoice = pdraft(ctx)
    assert db_rejects(lambda: sql_register(ctx, invoice, sequence=1)) == CHECK_VIOLATION


def test_duplicate_supplier_number_is_rejected_by_the_unique_index(ctx):
    register(ctx, pdraft(ctx, number="DUP-1"))
    twin = pdraft(ctx, number="dup 1")
    assert db_rejects(lambda: sql_register(ctx, twin)) == UNIQUE_VIOLATION


def test_supplier_number_with_sales_form_needs_the_purchase_link(ctx):
    """accounting 0020: un justificante FV-AAAA-NNNNNN se acepta si una factura de compra
    registrada con ese número apunta al asiento; un asiento manual con él, no."""
    invoice = pdraft(ctx, number="FV-2026-000555")
    db_accepts(lambda: sql_register(ctx, invoice))

    def manual():
        entry = raw_entry(
            ctx.supplier.company_id,
            ctx.admin.pk,
            date=DAY.isoformat(),
            journal_id=ctx.journal.pk,
            document_reference="FV-2026-000556",
        )
        sql(
            "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
            "account_id, debit, credit, description) VALUES "
            "(%s, %s, 1, %s, 5, 0, ''), (%s, %s, 2, %s, 0, 5, '')",
            [
                ctx.supplier.company_id,
                entry,
                ctx.accounts["601"].pk,
                ctx.supplier.company_id,
                entry,
                ctx.accounts["571"].pk,
            ],
        )

    assert db_rejects(manual) == CHECK_VIOLATION


# ------------------------------------------------------------ inmutabilidad


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE invoicing_purchaseinvoice SET notes = 'cambiada' WHERE id = %s",
        "UPDATE invoicing_purchaseinvoice SET total = total + 1 WHERE id = %s",
        "UPDATE invoicing_purchaseinvoice SET supplier_invoice_number = 'X' WHERE id = %s",
        "UPDATE invoicing_purchaseinvoice SET status = 'draft', number = NULL WHERE id = %s",
        "DELETE FROM invoicing_purchaseinvoice WHERE id = %s",
    ],
)
def test_registered_invoice_cannot_be_updated_or_deleted(registered, statement):
    assert db_rejects(lambda: sql(statement, [registered.pk])) == CHECK_VIOLATION


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM invoicing_purchaseinvoiceline WHERE invoice_id = %s",
        "INSERT INTO invoicing_purchaseinvoiceline (company_id, invoice_id, line_no, "
        "description, quantity, unit_price, discount_percent, account_id, amount) "
        "SELECT company_id, invoice_id, 9, 'extra', 1, 1, 0, account_id, 1 "
        "FROM invoicing_purchaseinvoiceline WHERE invoice_id = %s LIMIT 1",
    ],
)
def test_registered_invoice_lines_cannot_change(registered, statement):
    assert db_rejects(lambda: sql(statement, [registered.pk])) == CHECK_VIOLATION


def test_app_role_privileges(registered):
    assert (
        _sqlstate(lambda: sql("UPDATE invoicing_purchaseinvoiceline SET description = 'x'"))
        == INSUFFICIENT_PRIVILEGE
    )
    for table in (
        "invoicing_purchaseinvoice",
        "invoicing_purchaseinvoiceline",
        "invoicing_purchaseinvoicesequence",
        "invoicing_purchasingsettings",
    ):
        assert _sqlstate(lambda t=table: sql(f"TRUNCATE {t}")) == INSUFFICIENT_PRIVILEGE
    for table in ("invoicing_purchaseinvoicesequence", "invoicing_purchasingsettings"):
        assert (
            _sqlstate(lambda t=table: sql(f"DELETE FROM {t}"))  # noqa: S608
            == INSUFFICIENT_PRIVILEGE
        )
    assert (
        _sqlstate(lambda: sql("UPDATE invoicing_purchaseinvoice SET created_by_id = created_by_id"))
        == INSUFFICIENT_PRIVILEGE
    )
    assert (
        _sqlstate(lambda: sql("UPDATE invoicing_purchasingsettings SET company_id = company_id"))
        == INSUFFICIENT_PRIVILEGE
    )


def test_draft_can_be_edited_and_deleted_by_sql(ctx):
    invoice = pdraft(ctx)
    db_accepts(
        lambda: sql("UPDATE invoicing_purchaseinvoice SET notes = 'ok' WHERE id = %s", [invoice.pk])
    )
    db_accepts(
        lambda: sql("DELETE FROM invoicing_purchaseinvoiceline WHERE invoice_id = %s", [invoice.pk])
    )
    db_accepts(lambda: sql("DELETE FROM invoicing_purchaseinvoice WHERE id = %s", [invoice.pk]))


INSERT_INVOICE = (
    "INSERT INTO invoicing_purchaseinvoice (company_id, status, supplier_id, currency, "
    "supplier_invoice_number, supplier_invoice_number_normalized, supplier_invoice_date, "
    "notes, total, supplier_total, created_at, created_by_id, updated_at, supplier_name, "
    "supplier_tax_id, supplier_address, supplier_city, supplier_country, supplier_kind) "
    "SELECT company_id, %s, supplier_id, currency, %s, %s, %s, '', 0, 0, now(), created_by_id, "
    "now(), '', '', '', '', '', '' FROM invoicing_purchaseinvoice WHERE id = %s"
)


def test_invoice_cannot_be_inserted_already_registered(ctx):
    invoice = pdraft(ctx)
    args = ["A-1", "A1", SUPPLIER_DAY, invoice.pk]
    assert db_rejects(lambda: sql(INSERT_INVOICE, ["registered", *args])) == CHECK_VIOLATION
    db_accepts(lambda: sql(INSERT_INVOICE, ["draft", *args]))


@pytest.mark.parametrize(
    ("number", "normalized", "ok"),
    [
        ("a-1", "A1", True),
        ("a-1", "a1", False),  # minúsculas
        ("a-1", "A-1", False),  # separador
        ("a-1", "A2", False),  # no corresponde (ASCII: cálculo exacto)
        ("é-1", "É1", True),  # no ASCII: también calculado por la base (invoicing 0005)
        ("é-1", "Z1", False),
        ("x", "", False),  # vacío
        ("   ", "X", False),  # número en blanco
    ],
)
def test_normalized_number_is_checked_by_the_database(ctx, number, normalized, ok):
    invoice = pdraft(ctx)
    args = ["draft", number, normalized, SUPPLIER_DAY, invoice.pk]
    if ok:
        db_accepts(lambda: sql(INSERT_INVOICE, args))
    else:
        assert db_rejects(lambda: sql(INSERT_INVOICE, args)) == CHECK_VIOLATION


def test_future_supplier_date_is_rejected_by_the_database(ctx):
    invoice = pdraft(ctx)
    statement = (
        "UPDATE invoicing_purchaseinvoice SET supplier_invoice_date = "
        "(now() AT TIME ZONE 'Africa/Malabo')::date + 1, registration_date = NULL, "
        "due_date = NULL WHERE id = %s"
    )
    assert db_rejects(lambda: sql(statement, [invoice.pk])) == CHECK_VIOLATION


def test_dates_order_checks(ctx):
    invoice = pdraft(ctx)
    for column in ("registration_date", "due_date"):
        statement = (
            f"UPDATE invoicing_purchaseinvoice SET {column} = supplier_invoice_date - 1 "  # noqa: S608
            "WHERE id = %s"
        )
        assert db_rejects(lambda s=statement: sql(s, [invoice.pk])) == CHECK_VIOLATION


# ------------------------------------------------------------------------ líneas


LINE = (
    "INSERT INTO invoicing_purchaseinvoiceline (company_id, invoice_id, line_no, description, "
    "quantity, unit_price, discount_percent, account_id, amount) "
    "VALUES (%s, %s, 5, 'x', 1, %s, 0, %s, %s)"
)


def test_line_amount_must_match_rounded_computation(ctx):
    invoice = pdraft(ctx)
    args = [invoice.company_id, invoice.pk, "0.5", ctx.accounts["601"].pk]
    assert db_rejects(lambda: sql(LINE, [*args, 0])) == CHECK_VIOLATION
    db_accepts(lambda: sql(LINE, [*args, 1]))


@pytest.mark.parametrize("code", ["603", "641", "681", "691", "701", "401", "571"])
def test_line_account_rule_in_database(ctx, code):
    invoice = pdraft(ctx)
    account = ctx.accounts[code]
    assert (
        db_rejects(lambda: sql(LINE, [invoice.company_id, invoice.pk, "1", account.pk, 1]))
        == CHECK_VIOLATION
    )


def test_extra_prefix_set_by_sql_admits_the_account(ctx):
    invoice = pdraft(ctx)
    args = [invoice.company_id, invoice.pk, "1", ctx.accounts["641"].pk, 1]

    def with_prefix():
        sql("UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = '{64}'")
        sql(LINE, args)

    db_accepts(with_prefix)


@pytest.mark.parametrize(
    "prefixes", ["{6}", "{68}", "{691}", "{603}", "{6091}", "{70}", "{64,64}", "{6x}"]
)
def test_invalid_prefixes_rejected_by_database(ctx, prefixes):
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = %s", [prefixes]
            )
        )
        == CHECK_VIOLATION
    )


def test_settings_accounts_rules_in_database(ctx):
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_purchasingsettings SET payable_account_id = %s",
                [ctx.accounts["411"].pk],
            )
        )
        == CHECK_VIOLATION
    )
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_purchasingsettings SET default_expense_account_id = %s",
                [ctx.accounts["681"].pk],
            )
        )
        == CHECK_VIOLATION
    )


# --------------------------------------------------------------------- numeración


def test_sequence_cannot_skip_or_go_back(registered):
    statement = "UPDATE invoicing_purchaseinvoicesequence SET last_value = last_value + 2"
    assert db_rejects(lambda: sql(statement)) == CHECK_VIOLATION
    statement = "UPDATE invoicing_purchaseinvoicesequence SET last_value = 1"
    assert db_rejects(lambda: sql(statement)) == CHECK_VIOLATION


def test_sequence_increment_without_invoice_is_a_gap(registered):
    statement = "UPDATE invoicing_purchaseinvoicesequence SET last_value = last_value + 1"
    assert db_rejects(lambda: sql(statement)) == CHECK_VIOLATION


# ---------------------------------------------- moneda base, reversión, aislamiento


def test_base_currency_change_by_sql_is_rejected_with_purchase_drafts(company_a, ctx):
    pdraft(ctx)
    statement = "UPDATE core_company SET base_currency = 'EUR' WHERE id = %s"
    assert db_rejects(lambda: sql(statement, [company_a.pk])) == CHECK_VIOLATION


def test_purchase_entry_reversal_by_sql_is_rejected(ctx, registered):
    def attempt():
        raw_entry(
            ctx.supplier.company_id,
            ctx.admin.pk,
            date=DAY.isoformat(),
            reversal_of_id=registered.journal_entry_id,
        )

    assert db_rejects(attempt) == CHECK_VIOLATION


def test_purchase_invoice_of_another_company_is_invisible_and_unreachable(
    company_a, company_b, pscene, pscene_b
):
    with company_context(company_b):
        foreign = pdraft(pscene_b)
    with company_context(company_a):
        assert sql(
            "SELECT count(*) FROM invoicing_purchaseinvoice WHERE id = %s", [foreign.pk]
        ) == [(0,)]
        assert not PurchaseInvoice.objects.filter(pk=foreign.pk).exists()
        args = [company_a.pk, foreign.pk, "1", pscene.accounts["601"].pk, 1]
        assert db_rejects(lambda: sql(LINE, args)) in (FK_VIOLATION, "23503")
        # Una factura de A que apunte a un proveedor de B: clave foránea compuesta.
        mine = pdraft(pscene)
        statement = "UPDATE invoicing_purchaseinvoice SET supplier_id = %s WHERE id = %s"
        assert db_rejects(lambda: sql(statement, [pscene_b.supplier.pk, mine.pk])) == FK_VIOLATION


def test_purchase_functions_have_fixed_search_path():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT proname FROM pg_proc WHERE (proname LIKE 'invoicing_purchase%%' "
            "OR proname LIKE 'invoicing_expense%%' OR proname = "
            "'accounting_invoice_reference_reserved') "
            "AND (proconfig IS NULL OR NOT EXISTS (SELECT 1 FROM unnest(proconfig) c "
            "WHERE c LIKE 'search_path=%%'))"
        )
        assert cursor.fetchall() == []
