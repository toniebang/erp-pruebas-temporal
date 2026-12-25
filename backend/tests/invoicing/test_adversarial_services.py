"""Pruebas adversariales de los servicios de facturación (función 6a).

Complementan ``test_services.py`` sin repetirlo: redondeo en casos límite (mitades,
descuentos con decimales periódicos, importes enormes), Decimal no normalizado, máximo de
líneas, emisión con cambios posteriores al borrador (cliente, cuentas, diario), periodos
cerrados, frontera de ejercicio, rollback sin consumir número, emisor incompleto, copia
fija con datos opcionales vacíos, aislamiento en edición y borrado, auditoría de todos los
cambios y cuadre con el mayor por tercero y el balance de comprobación (función 3a/5).
"""

import datetime
from decimal import Decimal

import pytest

from apps.accounting import reports
from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod, JournalEntry, JournalEntryLine
from apps.core.exceptions import DomainError, NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Currency, Role
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import (
    INVOICE_NUMBER_REGEX,
    MAX_INVOICE_LINES,
    Invoice,
    InvoiceSequence,
    InvoiceStatus,
    format_invoice_number,
)
from apps.invoicing.services import InvoiceLineInput, InvoicingError
from apps.parties import services as party_services

from .helpers import DAY, D, draft, issue, ln

pytestmark = pytest.mark.django_db

MAX_XAF = Decimal("999999999999999999")  # MAX_AMOUNT de NUMERIC(20, 2) en francos enteros


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


def _audit(obj, action):
    return AuditLog.objects.filter(
        object_type=f"invoicing.{type(obj).__name__}", object_id=str(obj.pk), action=action
    )


# ------------------------------------------------------------------ redondeo e importes


@pytest.mark.parametrize(
    ("quantity", "price", "discount", "expected"),
    [
        ("0.5", "1", "0", "1"),  # mitad exacta en la cantidad -> arriba
        ("1", "2.5", "0", "3"),  # mitad par: ROUND_HALF_UP (no bancario, que daría 2)
        ("1", "3", "50", "2"),  # 1.5 por el descuento
        ("1", "1", "50", "1"),  # 0.5 por el descuento
        ("1", "0.4999", "0", "0"),
        ("3", "1", "33.33", "2"),  # 2.0001
        ("7", "1", "14.29", "6"),  # 5.9997 (descuento "periódico" 1/7)
        ("0.3333", "3", "0", "1"),  # 0.9999
        ("1.5", "1.5", "0", "2"),  # 2.25
        ("1", "1", "99.99", "0"),  # 0.0001
        ("1", "0.0001", "0", "0"),
        ("100", "9999999999999999.99", "0", "999999999999999999"),  # máximo exacto
        ("99999999999999.9999", "0", "0", "0"),
    ],
)
def test_line_amount_rounds_half_up_exactly_in_limit_cases(quantity, price, discount, expected):
    amount = services.line_amount(D(quantity), D(price), D(discount), Currency.XAF)
    assert amount == D(expected)
    assert isinstance(amount, Decimal) and amount.as_tuple().exponent == 0


def test_line_amounts_are_rounded_line_by_line_not_on_the_total(ctx):
    # Tres líneas de 0.5: cada una redondea a 1 -> total 3 (no round(1.5) = 2).
    invoice = draft(ctx, [ln(price="0.5"), ln(price="0.5"), ln(price="0.5")])
    assert invoice.total == D("3")
    entry = issue(ctx, invoice).invoice.journal_entry
    assert entry.lines.get(debit__gt=0).debit == D("3")


def test_line_at_the_maximum_amount_is_accepted_and_issued(ctx):
    invoice = draft(ctx, [ln(quantity="100", price="9999999999999999.99")])
    assert invoice.total == MAX_XAF
    issued = issue(ctx, invoice).invoice
    debit = JournalEntryLine.objects.get(entry=issued.journal_entry, debit__gt=0).debit
    assert debit == MAX_XAF


def test_line_one_franc_over_the_maximum_is_rejected(ctx):
    # 999 999 999 999 999 999.5 -> redondea a 10^18, por encima del máximo.
    with pytest.raises(InvoicingError, match="supera el máximo"):
        draft(ctx, [ln(quantity="100", price="9999999999999999.995")])


def test_total_over_the_maximum_is_rejected_even_if_each_line_fits(ctx):
    half = ln(quantity="100", price="6000000000000000")  # 6 * 10^17 cada una
    with pytest.raises(InvoicingError, match="total de la factura supera"):
        draft(ctx, [half, half])
    assert not Invoice.objects.exists()


def test_quantity_and_price_over_their_column_limits_are_rejected(ctx):
    with pytest.raises(InvoicingError, match="cantidad supera"):
        draft(ctx, [ln(quantity="100000000000000")])  # 10^14 > NUMERIC(18, 4)
    with pytest.raises(InvoicingError, match="precio unitario supera"):
        draft(ctx, [ln(price="10000000000000000")])  # 10^16 > NUMERIC(20, 4)


@pytest.mark.parametrize(
    "bad",
    [1.5, 2, True, Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), "10"],
    ids=["float", "int", "bool", "nan", "inf", "-inf", "str"],
)
def test_line_numbers_must_be_finite_decimals_never_float(ctx, bad):
    for field in ("quantity", "unit_price", "discount_percent"):
        values = {"quantity": D("1"), "unit_price": D("1"), "discount_percent": D("0")}
        values[field] = bad
        with pytest.raises(InvoicingError, match="número decimal"):
            services.create_draft(
                user=ctx.admin,
                customer=ctx.customer,
                lines=[InvoiceLineInput(description="x", **values)],
            )


@pytest.mark.parametrize("quantity", ["-0", "-0.0001", "-5"])
def test_zero_or_negative_quantity_is_rejected(ctx, quantity):
    with pytest.raises(InvoicingError, match="mayor que cero"):
        draft(ctx, [ln(quantity=quantity)])


def test_non_normalized_decimals_with_many_trailing_zeros_give_a_clear_error(ctx):
    """Un Decimal con muchos ceros finales (``1.000…0``) tiene 0 decimales significativos y
    pasa ``_check_decimal``, pero su coeficiente es enorme: el producto exacto supera los
    60 dígitos del contexto de ``line_amount`` y salta la trampa ``Rounded`` (excepción de
    ``decimal``, no ``InvoicingError``). Desde la API no ocurre (la expresión regular
    limita a 4 decimales), pero el servicio debe fallar con un error de negocio."""
    zeros = D("1." + "0" * 40)
    line = InvoiceLineInput(description="x", quantity=zeros, unit_price=zeros)
    with pytest.raises(InvoicingError):
        services.create_draft(user=ctx.admin, customer=ctx.customer, lines=[line])


def test_exponent_notation_is_accepted_when_value_is_valid(ctx):
    invoice = draft(ctx, [InvoiceLineInput("x", D("2E+1"), D("1E+2"))])
    assert invoice.total == D("2000")


# --------------------------------------------------------------------------- líneas


def test_exactly_the_maximum_number_of_lines_is_issued(ctx):
    lines = [
        ln(description=f"L{n}", price=str(n), account=ctx.accounts["706" if n % 2 else "701"])
        for n in range(1, MAX_INVOICE_LINES + 1)
    ]
    invoice = issue(ctx, draft(ctx, lines)).invoice
    assert invoice.lines.count() == MAX_INVOICE_LINES
    assert invoice.total == D(sum(range(1, MAX_INVOICE_LINES + 1)))
    credits = dict(
        invoice.journal_entry.lines.filter(credit__gt=0).values_list("account__code", "credit")
    )
    assert credits == {
        "701": D(sum(n for n in range(1, 201) if n % 2 == 0)),
        "706": D(sum(n for n in range(1, 201) if n % 2)),
    }


def test_one_line_over_the_maximum_is_rejected_in_create_and_edit(ctx):
    too_many = [ln() for _ in range(MAX_INVOICE_LINES + 1)]
    with pytest.raises(InvoicingError, match="como máximo 200 líneas"):
        draft(ctx, too_many)
    invoice = draft(ctx)
    with pytest.raises(InvoicingError, match="como máximo 200 líneas"):
        services.edit_draft(invoice, user=ctx.admin, lines=too_many)
    assert invoice.lines.count() == 1


def test_discount_of_100_percent_gives_zero_total_that_cannot_be_issued(ctx):
    invoice = draft(ctx, [ln(price="5000", discount="100")])
    assert invoice.total == 0
    with pytest.raises(InvoicingError, match="mayor que cero"):
        issue(ctx, invoice)
    assert not InvoiceSequence.objects.exists()


def test_tiny_amounts_that_round_to_zero_cannot_be_issued(ctx):
    invoice = draft(ctx, [ln(quantity="0.0001", price="1"), ln(price="0.4")])
    assert invoice.total == 0
    with pytest.raises(InvoicingError, match="mayor que cero"):
        issue(ctx, invoice)


def test_zero_lines_mixed_with_positive_ones_do_not_post_zero_credits(ctx, admin_a):
    account = accounting.create_account(code="707", name="Otros", user=admin_a)
    invoice = draft(ctx, [ln(price="100"), ln(price="0", account=account)])
    entry = issue(ctx, invoice).invoice.journal_entry
    assert not entry.lines.filter(account=account).exists()


# ---------------------------------------------------- cambios entre borrador y emisión


def test_revenue_account_deactivated_after_draft_blocks_issue(ctx, admin_a):
    invoice = draft(ctx, [ln(account=ctx.accounts["706"])])
    accounting.set_account_active(ctx.accounts["706"], is_active=False, user=admin_a)
    with pytest.raises(InvoicingError, match="desactivada"):
        issue(ctx, invoice)
    assert Invoice.objects.get(pk=invoice.pk).status == InvoiceStatus.DRAFT


def test_revenue_account_with_new_subaccount_after_draft_blocks_issue(ctx, admin_a):
    invoice = draft(ctx, [ln(account=ctx.accounts["706"])])
    accounting.create_account(code="7061", name="Servicios A", user=admin_a)
    with pytest.raises(InvoicingError, match="subcuentas"):
        issue(ctx, invoice)


def test_customer_deactivated_after_draft_blocks_issue(ctx, admin_a):
    invoice = draft(ctx)
    party_services.set_party_active(ctx.customer, is_active=False, user=admin_a)
    with pytest.raises(InvoicingError, match="desactivado"):
        issue(ctx, invoice)


def test_customer_unmarked_as_customer_after_draft_blocks_issue(ctx, admin_a):
    invoice = draft(ctx)
    party_services.edit_party(ctx.customer, user=admin_a, is_customer=False, is_supplier=True)
    with pytest.raises(InvoicingError, match="marcado como cliente"):
        issue(ctx, invoice)


def test_sales_journal_deactivated_fails_and_does_not_consume_a_number(ctx, admin_a):
    invoice = draft(ctx)
    accounting.set_journal_active(ctx.journal, is_active=False, user=admin_a)
    with pytest.raises(DomainError):
        issue(ctx, invoice)
    assert not InvoiceSequence.objects.exists()
    assert not JournalEntry.objects.exists()
    assert not _audit(invoice, AuditAction.ISSUE).exists()
    accounting.set_journal_active(ctx.journal, is_active=True, user=admin_a)
    assert issue(ctx, invoice).invoice.number == "FV-2026-000001"


def test_failure_after_numbering_keeps_the_series_where_it_was(ctx, admin_a):
    issue(ctx, draft(ctx))
    second = draft(ctx)
    accounting.set_journal_active(ctx.journal, is_active=False, user=admin_a)
    with pytest.raises(DomainError):
        issue(ctx, second)
    assert InvoiceSequence.objects.get().last_value == 1
    accounting.set_journal_active(ctx.journal, is_active=True, user=admin_a)
    assert issue(ctx, second).invoice.number == "FV-2026-000002"


# ------------------------------------------------------------------------ fechas


def test_issue_date_in_a_closed_period_is_rejected(ctx, admin_a):
    first = AccountingPeriod.objects.order_by("start_date").first()
    assert first.start_date == datetime.date(2019, 1, 1)
    accounting.close_period(first, user=admin_a)
    invoice = draft(ctx, issue_date=datetime.date(2019, 1, 15))
    with pytest.raises(InvoicingError, match="cerrado"):
        issue(ctx, invoice)
    assert not InvoiceSequence.objects.exists()


def test_issue_date_today_is_accepted(ctx):
    today = accounting.today()
    invoice = issue(ctx, draft(ctx, issue_date=today)).invoice
    assert invoice.issue_date == today


def test_same_issue_date_as_the_last_invoice_is_accepted(ctx):
    numbers = [issue(ctx, draft(ctx)).invoice.number for _ in range(3)]
    assert numbers == [format_invoice_number(2026, n) for n in (1, 2, 3)]


def test_date_order_is_per_series_and_the_series_restarts_each_fiscal_year(ctx):
    jan = issue(ctx, draft(ctx, issue_date=datetime.date(2026, 1, 2))).invoice
    # Una factura de diciembre de 2025 después de una de enero de 2026: otra serie.
    dec = issue(ctx, draft(ctx, issue_date=datetime.date(2025, 12, 31))).invoice
    assert jan.number == "FV-2026-000001"
    assert dec.number == "FV-2025-000001"
    assert jan.fiscal_year_id != dec.fiscal_year_id
    with pytest.raises(InvoicingError, match="anterior a la de la última"):
        issue(ctx, draft(ctx, issue_date=datetime.date(2025, 12, 30)))


def test_draft_without_issue_date_and_with_past_due_date_cannot_be_issued_today(ctx):
    invoice = draft(ctx, issue_date=None, due_date=datetime.date(2026, 1, 1))
    with pytest.raises(InvoicingError, match="vencimiento"):
        issue(ctx, invoice)


@pytest.mark.parametrize("term", [0, 1, 999])
def test_due_date_is_issue_date_plus_customer_payment_term(ctx, admin_a, term):
    party_services.edit_party(ctx.customer, user=admin_a, payment_term_days=term)
    invoice = issue(ctx, draft(ctx)).invoice
    assert invoice.due_date == DAY + datetime.timedelta(days=term)


def test_explicit_due_date_equal_to_issue_date_wins_over_payment_term(ctx):
    invoice = issue(ctx, draft(ctx, due_date=DAY)).invoice
    assert invoice.due_date == DAY


def test_datetime_instead_of_date_is_rejected(ctx):
    with pytest.raises(InvoicingError, match="no es válida"):
        draft(ctx, issue_date=datetime.datetime(2026, 3, 10, 12, 0))


def test_number_format_grows_beyond_six_digits():
    import re

    assert format_invoice_number(2026, 1_000_000) == "FV-2026-1000000"
    assert re.fullmatch(INVOICE_NUMBER_REGEX, format_invoice_number(2026, 1_000_000))
    assert format_invoice_number(2026, 7) == "FV-2026-000007"


# -------------------------------------------------------------------------- emisor


@pytest.mark.parametrize(
    ("change", "missing"),
    [
        ({"street_address": ""}, "domicilio"),
        ({"city": "   "}, "ciudad"),
        ({"tax_id": "   "}, "NIF"),
        ({"legal_name": "  "}, "razón social"),
    ],
)
def test_issue_requires_each_mandatory_issuer_field(ctx, admin_a, change, missing):
    services.update_fiscal_profile(user=admin_a, **change)
    invoice = draft(ctx)
    with pytest.raises(InvoicingError, match=missing):
        issue(ctx, invoice)
    assert not InvoiceSequence.objects.exists()


def test_company_without_fiscal_profile_cannot_issue(company_b, admin_b):
    with company_context(company_b):
        receivable = accounting.create_account(
            code="411", name="Clientes", user=admin_b, requires_party=True
        )
        revenue = accounting.create_account(code="701", name="Ventas", user=admin_b)
        journal = accounting.create_journal(code="VEN", name="Ventas", user=admin_b)
        services.update_invoicing_settings(
            user=admin_b, sales_journal=journal, receivable_account=receivable
        )
        customer = party_services.create_party(
            user=admin_b, name="C", kind="individual", is_customer=True
        )
        invoice = services.create_draft(
            user=admin_b, customer=customer, lines=[ln(account=revenue)], issue_date=DAY
        )
        with pytest.raises(InvoicingError) as excinfo:
            services.issue_invoice(invoice, user=admin_b)
        for word in ("razón social", "NIF", "domicilio", "ciudad"):
            assert word in str(excinfo.value)


def test_optional_issuer_fields_absent_are_copied_empty(ctx, admin_a):
    services.update_fiscal_profile(
        user=admin_a, legal_form="", share_capital=None, trade_register_number=""
    )
    invoice = issue(ctx, draft(ctx)).invoice
    assert invoice.issuer_legal_form == ""
    assert invoice.issuer_share_capital is None
    assert invoice.issuer_trade_register_number == ""
    assert invoice.issuer_legal_name == "Empresa Emisora SA"


def test_snapshot_is_taken_at_issue_not_at_draft_creation(ctx, admin_a):
    invoice = draft(ctx)
    party_services.edit_party(ctx.customer, user=admin_a, name="Nombre al emitir", tax_id="Z9")
    services.update_fiscal_profile(user=admin_a, legal_name="Razón al emitir")
    issued = issue(ctx, invoice).invoice
    assert issued.customer_name == "Nombre al emitir"
    assert issued.customer_tax_id == "Z9"
    assert issued.issuer_legal_name == "Razón al emitir"
    # Y después ya no cambia, tampoco el vencimiento si cambia el plazo de pago.
    party_services.edit_party(ctx.customer, user=admin_a, name="Otro", payment_term_days=5)
    issued.refresh_from_db()
    assert issued.customer_name == "Nombre al emitir"
    assert issued.due_date == DAY + datetime.timedelta(days=30)


def test_individual_customer_without_tax_id_gives_no_warning_and_company_one_does(ctx, admin_a):
    company_customer = party_services.create_party(
        user=admin_a, name="SA sin NIF", kind="company", is_customer=True
    )
    result = services.issue_invoice(
        services.create_draft(
            user=admin_a, customer=company_customer, lines=[ln()], issue_date=DAY
        ),
        user=admin_a,
    )
    assert result.invoice.status == InvoiceStatus.ISSUED
    # Decisión del usuario (revisión contable A1): el aviso fijo del IVA va siempre primero.
    assert result.warnings[0] == services.VAT_NOT_INCLUDED_WARNING
    assert len(result.warnings) == 3 and "POR VERIFICAR" in result.warnings[1]
    # Sin fecha de entrega (P30): aviso al final, no bloquea.
    assert result.warnings[2] == services.DELIVERY_DATE_MISSING_WARNING
    log = _audit(result.invoice, AuditAction.ISSUE).get()
    assert log.changes["warnings"] == result.warnings


# ---------------------------------------------------------------- multiempresa


def test_edit_and_delete_reject_invoices_and_customers_of_another_company(
    company_a, scene, scene_b, admin_a
):
    with company_context(scene_b.customer.company_id):
        foreign = draft(scene_b)
    with company_context(company_a):
        own = draft(scene)
        with pytest.raises(InvoicingError, match="no existe"):
            services.edit_draft(foreign, user=admin_a, notes="x")
        with pytest.raises(InvoicingError, match="no existe"):
            services.delete_draft(foreign, user=admin_a)
        with pytest.raises(InvoicingError, match="no existe"):
            services.edit_draft(own, user=admin_a, customer=scene_b.customer)
        with pytest.raises(InvoicingError, match="no existe"):
            services.edit_draft(own, user=admin_a, lines=[ln(account=scene_b.accounts["706"])])
    with company_context(scene_b.customer.company_id):
        assert Invoice.objects.get(pk=foreign.pk).notes == ""


def test_settings_reject_journal_and_accounts_of_another_company(
    company_a, scene, scene_b, admin_a
):
    with company_context(company_a):
        for change in (
            {"sales_journal": scene_b.journal},
            {"receivable_account": scene_b.accounts["411"]},
            {"default_revenue_account": scene_b.accounts["701"]},
        ):
            with pytest.raises(InvoicingError, match="no existe"):
                services.update_invoicing_settings(user=admin_a, **change)


def test_admin_of_company_b_cannot_act_on_company_a(company_a, scene, admin_b):
    with company_context(company_a):
        invoice = draft(scene)
        for call in (
            lambda: services.create_draft(user=admin_b, customer=scene.customer),
            lambda: services.issue_invoice(invoice, user=admin_b),
            lambda: services.delete_draft(invoice, user=admin_b),
            lambda: services.update_fiscal_profile(user=admin_b, city="X"),
            lambda: services.update_invoicing_settings(user=admin_b, sales_journal=None),
        ):
            with pytest.raises(NotAuthorizedError):
                call()


def test_each_company_has_its_own_series(company_a, company_b, scene, scene_b):
    with company_context(company_a):
        a = issue(scene, draft(scene)).invoice.number
    with company_context(company_b):
        b = issue(scene_b, draft(scene_b)).invoice.number
    assert a == b == "FV-2026-000001"


# ---------------------------------------------------------------------- permisos


def test_accountant_can_change_invoicing_settings(ctx, member):
    """Regla vigente (cambio del usuario): la configuración la editan admin y contador."""
    accountant = member(Role.ACCOUNTANT)
    settings = services.update_invoicing_settings(
        user=accountant, default_revenue_account=ctx.accounts["706"]
    )
    assert settings.default_revenue_account == ctx.accounts["706"]
    log = AuditLog.objects.filter(object_type="invoicing.InvoicingSettings").latest("id")
    assert log.user == accountant
    assert log.changes == {"default_revenue_account": ["701", "706"]}


def test_accountant_cannot_change_fiscal_profile_and_viewer_cannot_change_settings(ctx, member):
    with pytest.raises(NotAuthorizedError):
        services.update_fiscal_profile(user=member(Role.ACCOUNTANT), city="Bata")
    with pytest.raises(NotAuthorizedError):
        services.update_invoicing_settings(
            user=member(Role.VIEWER), default_revenue_account=ctx.accounts["706"]
        )


def test_inactive_membership_cannot_issue(ctx, member):
    from apps.core.models import Membership

    accountant = member(Role.ACCOUNTANT)
    invoice = draft(ctx)
    Membership.objects.filter(user=accountant).update(is_active=False)
    with pytest.raises(NotAuthorizedError):
        services.issue_invoice(invoice, user=accountant)


# ---------------------------------------------------------------------- auditoría


def test_every_change_leaves_audit_with_user(ctx, admin_a, member):
    accountant = member(Role.ACCOUNTANT)
    invoice = services.create_draft(
        user=accountant, customer=ctx.customer, lines=[ln()], issue_date=DAY
    )
    services.edit_draft(invoice, user=accountant, due_date=DAY, lines=[ln(price="7")])
    services.issue_invoice(invoice, user=accountant)
    doomed = draft(ctx)
    services.delete_draft(doomed, user=admin_a)

    create = _audit(invoice, AuditAction.CREATE).get()
    edit = _audit(invoice, AuditAction.UPDATE).get()
    issued = _audit(invoice, AuditAction.ISSUE).get()
    deleted = _audit(doomed, AuditAction.DELETE).get()
    assert create.user == edit.user == issued.user == accountant
    assert deleted.user == admin_a
    assert edit.changes["due_date"] == [None, DAY.isoformat()]
    assert [D(x) for x in edit.changes["total"]] == [D("1000"), D("7")]
    assert D(edit.changes["lines"][1][0]["amount"]) == D("7")
    assert D(issued.changes["total"]) == D("7")
    assert issued.changes["status"] == ["draft", "issued"]
    # D-064: la dirección del cliente no va a la auditoría.
    assert "Avenida 3" not in str(issued.changes)
    assert "Avenida 3" not in str(create.changes)


def test_edit_with_identical_lines_is_a_no_op(ctx):
    invoice = draft(ctx, [ln(quantity="2", price="1000.5", discount="10")])
    line_ids = list(invoice.lines.values_list("id", flat=True))
    services.edit_draft(
        invoice, user=ctx.admin, lines=[ln(quantity="2", price="1000.5", discount="10")]
    )
    assert not _audit(invoice, AuditAction.UPDATE).exists()
    assert list(invoice.lines.values_list("id", flat=True)) == line_ids


def test_customer_change_in_draft_is_audited(ctx, admin_a):
    other = party_services.create_party(
        user=admin_a, name="Cliente Dos", kind="individual", is_customer=True
    )
    invoice = draft(ctx)
    services.edit_draft(invoice, user=admin_a, customer=other)
    log = _audit(invoice, AuditAction.UPDATE).get()
    assert log.changes["customer"] == [ctx.customer.pk, other.pk]


def test_failed_issue_leaves_no_audit_and_no_entry(ctx):
    invoice = draft(ctx, issue_date=accounting.today() + datetime.timedelta(days=1))
    with pytest.raises(InvoicingError):
        issue(ctx, invoice)
    assert not _audit(invoice, AuditAction.ISSUE).exists()
    assert not JournalEntry.objects.exists()


def test_payment_term_change_is_audited_with_old_and_new(ctx, admin_a):
    party_services.edit_party(ctx.customer, user=admin_a, payment_term_days=60)
    log = AuditLog.objects.filter(
        object_type="parties.Party", object_id=str(ctx.customer.pk), action=AuditAction.UPDATE
    ).latest("id")
    assert log.changes["payment_term_days"] == [30, 60]


def test_settings_change_to_none_is_audited(ctx, admin_a):
    services.update_invoicing_settings(user=admin_a, default_revenue_account=None)
    log = AuditLog.objects.filter(object_type="invoicing.InvoicingSettings").latest("id")
    assert log.changes == {"default_revenue_account": ["701", None]}
    with pytest.raises(InvoicingError, match="cuenta de ingresos"):
        draft(ctx)  # sin cuenta en la línea ni por defecto


def test_fiscal_profile_tax_id_change_is_audited_on_the_profile(ctx, admin_a):
    services.update_fiscal_profile(user=admin_a, tax_id="gq 999")
    log = AuditLog.objects.filter(object_type="invoicing.CompanyFiscalProfile").latest("id")
    assert log.changes == {"tax_id": ["NIF123", "GQ999"]}
    assert log.user == admin_a


# ------------------------------------------- cuadre con el mayor y el balance (3a/5)


def test_invoices_reconcile_with_party_ledger_and_trial_balance(ctx, admin_a):
    second = party_services.create_party(
        user=admin_a, name="Cliente Dos", kind="individual", is_customer=True
    )
    a706 = ctx.accounts["706"]
    plan = [
        (ctx.customer, [ln(quantity="3", price="333.3333"), ln(price="10", discount="50")]),
        (ctx.customer, [ln(price="2500", account=a706)]),
        (second, [ln(quantity="7", price="1", discount="14.29"), ln(price="0.5", account=a706)]),
        (second, [ln(quantity="1.5", price="1.5")]),
    ]
    invoices = []
    for customer, lines in plan:
        inv = services.create_draft(user=admin_a, customer=customer, lines=lines, issue_date=DAY)
        invoices.append(services.issue_invoice(inv, user=admin_a).invoice)
    # Un asiento ajeno a la facturación no debe afectar al cuadre de clientes.
    accounting.create_entry(
        journal=accounting.Journal.objects.get(code="OD"),
        date=DAY,
        description="Compra",
        document_reference="X-1",
        lines=[
            accounting.LineInput(account=ctx.accounts["601"], debit=D("400")),
            accounting.LineInput(account=ctx.accounts["571"], credit=D("400")),
        ],
        user=admin_a,
    )
    period = {"date_from": datetime.date(2026, 3, 1), "date_to": datetime.date(2026, 3, 31)}

    for customer in (ctx.customer, second):
        expected = sum(i.total for i in invoices if i.customer_id == customer.pk)
        ledger = reports.party_ledger(
            user=admin_a, party_id=customer.pk, account_code="411", **period
        )
        assert ledger.totals.debit == expected
        assert ledger.totals.credit == 0
        assert ledger.closing_balance == expected
        assert sorted(line.document_reference for line in ledger.lines) == sorted(
            i.number for i in invoices if i.customer_id == customer.pk
        )

    balance = reports.trial_balance(user=admin_a, **period)
    assert balance.totals.period_debit == balance.totals.period_credit
    rows = {row.code: row.amounts for row in balance.rows}
    grand_total = sum(i.total for i in invoices)
    assert rows["411"].period_debit == grand_total
    assert rows["411"].closing_debit == grand_total
    by_account = {"701": D(0), "706": D(0)}
    for inv in invoices:
        for line in inv.lines.all():
            by_account[line.account.code] += line.amount
    assert rows["701"].period_credit == by_account["701"]
    assert rows["706"].period_credit == by_account["706"]
    assert by_account["701"] + by_account["706"] == grand_total
