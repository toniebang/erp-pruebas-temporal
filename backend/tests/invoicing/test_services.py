"""Servicios de facturación (función 6a): borradores, emisión, numeración, fechas,
redondeo, asiento generado, copia fija, datos fiscales, configuración y permisos."""

import datetime
from decimal import Decimal

import pytest

from apps.accounting import services as accounting
from apps.accounting.models import JournalEntry, JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Company, Currency, Role
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import Invoice, InvoiceLine, InvoiceStatus
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services

from .helpers import DAY, D, draft, issue, ln

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


# --------------------------------------------------------------------------- redondeo


@pytest.mark.parametrize(
    ("quantity", "price", "discount", "expected"),
    [
        ("1", "1000", "0", "1000"),
        ("3", "333.3333", "0", "1000"),  # 999.9999 -> 1000
        ("1", "0.5", "0", "1"),  # mitad hacia arriba
        ("1", "1.4999", "0", "1"),
        ("2", "1000", "12.5", "1750"),
        ("1", "999", "50", "500"),  # 499.5 -> 500
        ("0.0001", "1", "0", "0"),
        ("1", "1000", "100", "0"),
        ("99999999999999.9999", "1", "0", "100000000000000"),
    ],
)
def test_line_amount_rounds_half_up_to_xaf_units(quantity, price, discount, expected):
    amount = services.line_amount(D(quantity), D(price), D(discount), Currency.XAF)
    assert amount == D(expected)
    assert amount.as_tuple().exponent == 0


def test_line_amount_in_eur_keeps_two_decimals():
    assert services.line_amount(D("1"), D("0.125"), D("0"), Currency.EUR) == D("0.13")


def test_line_amount_never_uses_float():
    with pytest.raises(TypeError):
        services.line_amount(1.5, D("1"), D("0"), Currency.XAF)


# --------------------------------------------------------------------------- borradores


def test_create_draft_computes_lines_and_total_and_audits(ctx):
    invoice = draft(ctx, [ln(quantity="3", price="333.3333"), ln(price="10", discount="50")])
    assert invoice.status == InvoiceStatus.DRAFT
    assert invoice.number is None and invoice.sequence_number is None
    assert invoice.total == D("1005")
    assert invoice.currency == Currency.XAF
    amounts = list(invoice.lines.order_by("line_no").values_list("amount", flat=True))
    assert amounts == [D("1000"), D("5")]
    log = AuditLog.objects.get(object_type="invoicing.Invoice", object_id=str(invoice.pk))
    assert log.action == AuditAction.CREATE
    assert log.changes["total"] == "1005"
    assert len(log.changes["lines"]) == 2


def test_draft_without_account_uses_default_revenue_account(ctx):
    invoice = draft(ctx)
    assert invoice.lines.get().account == ctx.accounts["701"]


def test_draft_line_account_must_be_class_7(ctx):
    with pytest.raises(InvoicingError, match="clase 7"):
        draft(ctx, [ln(account=ctx.accounts["601"])])


def test_draft_line_account_cannot_require_party(ctx, admin_a):
    account = accounting.create_account(
        code="7071", name="Ventas raras", user=admin_a, requires_party=True
    )
    with pytest.raises(InvoicingError, match="exige tercero"):
        draft(ctx, [ln(account=account)])


def test_draft_line_account_must_be_active(ctx, admin_a):
    account = accounting.create_account(code="7072", name="Ventas viejas", user=admin_a)
    accounting.set_account_active(account, is_active=False, user=admin_a)
    with pytest.raises(InvoicingError, match="desactivada"):
        draft(ctx, [ln(account=account)])


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"quantity": "0"}, "mayor que cero"),
        ({"quantity": "1.00001"}, "4 decimales"),
        ({"price": "-1"}, "negativo"),
        ({"discount": "100.01"}, "máximo"),
        ({"discount": "-1"}, "negativo"),
        ({"description": "   "}, "obligatori"),
        ({"description": "a‮b"}, "control"),
    ],
)
def test_draft_line_validation(ctx, kwargs, message):
    with pytest.raises(InvoicingError, match=message):
        draft(ctx, [ln(**kwargs)])


def test_draft_rejects_due_date_before_issue_date(ctx):
    with pytest.raises(InvoicingError, match="vencimiento"):
        draft(ctx, issue_date=DAY, due_date=DAY - datetime.timedelta(days=1))


def test_draft_customer_must_be_active_customer(ctx, admin_a):
    supplier = party_services.create_party(
        user=admin_a, name="Proveedor", kind="company", is_supplier=True
    )
    with pytest.raises(InvoicingError, match="marcado como cliente"):
        services.create_draft(user=admin_a, customer=supplier, lines=[ln()])
    party_services.set_party_active(ctx.customer, is_active=False, user=admin_a)
    with pytest.raises(InvoicingError, match="desactivado"):
        draft(ctx)


def test_edit_draft_replaces_lines_and_audits_diff(ctx):
    invoice = draft(ctx)
    services.edit_draft(invoice, user=ctx.admin, lines=[ln(price="2500")], notes="Pedido 7")
    invoice.refresh_from_db()
    assert invoice.total == D("2500") and invoice.notes == "Pedido 7"
    assert list(invoice.lines.values_list("line_no", "amount")) == [(1, D("2500"))]
    log = AuditLog.objects.filter(object_id=str(invoice.pk), action=AuditAction.UPDATE).get()
    assert log.changes["notes"] == ["", "Pedido 7"]
    assert "lines" in log.changes


def test_edit_draft_without_changes_does_nothing(ctx):
    invoice = draft(ctx)
    services.edit_draft(invoice, user=ctx.admin, notes="")
    assert not AuditLog.objects.filter(object_id=str(invoice.pk), action="update").exists()


def test_delete_draft_removes_it_and_audits_content(ctx):
    invoice = draft(ctx)
    pk = invoice.pk
    services.delete_draft(invoice, user=ctx.admin)
    assert not Invoice.objects.filter(pk=pk).exists()
    assert not InvoiceLine.objects.filter(invoice_id=pk).exists()
    log = AuditLog.objects.get(object_id=str(pk), action=AuditAction.DELETE)
    assert log.changes["lines"][0]["amount"] == "1000"  # normalizado, no "1000.00"


# --------------------------------------------------------------------------- emisión


def test_issue_numbers_posts_entry_and_snapshots(ctx):
    invoice = draft(ctx, [ln(price="1000"), ln(price="500", account=ctx.accounts["706"])])
    result = issue(ctx, invoice)
    invoice = result.invoice
    assert result.warnings == [
        services.VAT_NOT_INCLUDED_WARNING,
        services.DELIVERY_DATE_MISSING_WARNING,
    ]
    assert invoice.status == InvoiceStatus.ISSUED
    assert invoice.number == "FV-2026-000001"
    assert invoice.sequence_number == 1
    assert invoice.issue_date == DAY
    assert invoice.due_date == DAY + datetime.timedelta(days=30)  # plazo del cliente
    assert invoice.issued_by == ctx.admin and invoice.issued_at is not None
    # Copia fija del emisor y del cliente.
    assert invoice.issuer_legal_name == "Empresa Emisora SA"
    assert invoice.issuer_tax_id == "NIF123"
    assert invoice.issuer_street_address == "Calle Independencia 1"
    assert invoice.issuer_share_capital == D("10000000")
    assert invoice.issuer_trade_register_number == "GQ-MAL-2020-B-1"
    assert invoice.customer_name == "Cliente Uno SL"
    assert invoice.customer_tax_id == "C-001"
    assert invoice.customer_address == "Avenida 3"
    # Asiento: cuadra, diario de ventas, justificante = número, cliente como tercero.
    entry = JournalEntry.objects.get(pk=invoice.journal_entry_id)
    assert entry.journal == ctx.journal
    assert entry.document_reference == "FV-2026-000001"
    assert entry.date == DAY
    lines = list(entry.lines.order_by("line_no"))
    assert [(x.account.code, x.debit, x.credit, x.party_id) for x in lines] == [
        ("411", D("1500"), D("0"), ctx.customer.pk),
        ("701", D("0"), D("1000"), None),
        ("706", D("0"), D("500"), None),
    ]
    assert sum(x.debit for x in lines) == sum(x.credit for x in lines)
    log = AuditLog.objects.get(object_id=str(invoice.pk), action=AuditAction.ISSUE)
    assert log.changes["number"] == "FV-2026-000001"
    assert log.user == ctx.admin


def test_issue_groups_lines_by_revenue_account(ctx):
    invoice = draft(ctx, [ln(price="100"), ln(price="200"), ln(price="0")])
    entry = issue(ctx, invoice).invoice.journal_entry
    assert list(entry.lines.order_by("line_no").values_list("account__code", "credit")) == [
        ("411", D("0")),
        ("701", D("300")),
    ]


def test_snapshot_does_not_change_when_party_or_profile_change(ctx, admin_a):
    invoice = issue(ctx, draft(ctx)).invoice
    party_services.edit_party(ctx.customer, user=admin_a, name="Otro nombre", address="X")
    services.update_fiscal_profile(user=admin_a, legal_name="Nueva razón", tax_id="NUEVO")
    invoice.refresh_from_db()
    assert invoice.customer_name == "Cliente Uno SL"
    assert invoice.customer_address == "Avenida 3"
    assert invoice.issuer_legal_name == "Empresa Emisora SA"
    assert invoice.issuer_tax_id == "NIF123"


def test_numbering_is_consecutive_per_fiscal_year(ctx):
    numbers = [issue(ctx, draft(ctx)).invoice.number for _ in range(3)]
    assert numbers == ["FV-2026-000001", "FV-2026-000002", "FV-2026-000003"]
    previous = issue(ctx, draft(ctx, issue_date=datetime.date(2025, 6, 1))).invoice
    assert previous.number == "FV-2025-000001"  # serie propia del ejercicio 2025


def test_failed_issue_leaves_no_gap(ctx):
    ok = draft(ctx)
    bad = draft(ctx, issue_date=DAY + datetime.timedelta(days=1))
    issue(ctx, bad)
    with pytest.raises(InvoicingError, match="anterior a la de la última"):
        issue(ctx, ok)  # 2026-03-10 después de una del 11: rechazada, sin consumir número
    ok.refresh_from_db()
    assert ok.status == InvoiceStatus.DRAFT
    services.edit_draft(ok, user=ctx.admin, issue_date=DAY + datetime.timedelta(days=2))
    assert issue(ctx, ok).invoice.number == "FV-2026-000002"


def test_issue_date_defaults_to_today(ctx):
    invoice = issue(ctx, draft(ctx, issue_date=None)).invoice
    assert invoice.issue_date == accounting.today()


def test_issue_date_cannot_be_future(ctx):
    invoice = draft(ctx, issue_date=accounting.today() + datetime.timedelta(days=1))
    with pytest.raises(InvoicingError, match="posterior a hoy"):
        issue(ctx, invoice)
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.DRAFT


def test_issue_date_must_be_in_open_period(ctx, admin_a):
    period = accounting.AccountingPeriod.objects.get(start_date=datetime.date(2026, 3, 1))
    accounting.lock_period(period, user=admin_a)
    with pytest.raises(InvoicingError, match="bloqueado"):
        issue(ctx, draft(ctx))


@pytest.mark.test_fiscal_years(first_year=2026)
def test_issue_date_without_fiscal_year_is_rejected(ctx):
    with pytest.raises(InvoicingError, match="ningún ejercicio"):
        issue(ctx, draft(ctx, issue_date=datetime.date(2025, 5, 5)))


def test_due_date_explicit_and_without_term(ctx, admin_a):
    invoice = issue(ctx, draft(ctx, due_date=DAY + datetime.timedelta(days=5))).invoice
    assert invoice.due_date == DAY + datetime.timedelta(days=5)
    party_services.edit_party(ctx.customer, user=admin_a, payment_term_days=None)
    invoice = issue(ctx, draft(ctx)).invoice
    assert invoice.due_date == DAY  # sin plazo: la fecha de emisión


def test_cannot_issue_without_lines_or_with_zero_total(ctx):
    with pytest.raises(InvoicingError, match="no tiene líneas"):
        issue(ctx, draft(ctx, lines=[]))
    with pytest.raises(InvoicingError, match="mayor que cero"):
        issue(ctx, draft(ctx, lines=[ln(price="0")]))


def test_cannot_issue_twice_edit_or_delete_issued(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    with pytest.raises(InvoicingError, match="emitida"):
        issue(ctx, invoice)
    with pytest.raises(InvoicingError, match="emitida"):
        services.edit_draft(invoice, user=ctx.admin, notes="x")
    with pytest.raises(InvoicingError, match="emitida"):
        services.delete_draft(invoice, user=ctx.admin)


def test_issue_requires_issuer_data(company_a, admin_a, ctx):
    services.update_fiscal_profile(user=admin_a, legal_name="", tax_id="")
    with pytest.raises(InvoicingError, match="razón social, NIF"):
        issue(ctx, draft(ctx))


def test_issue_requires_settings(ctx, admin_a):
    services.update_invoicing_settings(user=admin_a, sales_journal=None)
    with pytest.raises(InvoicingError, match="diario de ventas"):
        issue(ctx, draft(ctx))


def test_receivable_account_must_require_party(ctx, admin_a):
    plain = accounting.create_account(code="4112", name="Clientes sin tercero", user=admin_a)
    with pytest.raises(InvoicingError, match="exigir tercero"):
        services.update_invoicing_settings(user=admin_a, receivable_account=plain)


def test_receivable_account_must_start_with_41(ctx, admin_a):
    with pytest.raises(InvoicingError, match="empezar por 41"):
        services.update_invoicing_settings(user=admin_a, receivable_account=ctx.accounts["571"])


def test_company_without_tax_id_customer_gets_warning(ctx, admin_a):
    party_services.edit_party(ctx.customer, user=admin_a, tax_id="")
    result = issue(ctx, draft(ctx))
    assert result.warnings[0] == services.VAT_NOT_INCLUDED_WARNING
    assert len(result.warnings) == 3 and "sin NIF" in result.warnings[1]
    individual = party_services.create_party(
        user=admin_a, name="Persona", kind="individual", is_customer=True
    )
    result = services.issue_invoice(
        services.create_draft(user=admin_a, customer=individual, lines=[ln()], issue_date=DAY),
        user=admin_a,
    )
    assert result.warnings == [
        services.VAT_NOT_INCLUDED_WARNING,
        services.DELIVERY_DATE_MISSING_WARNING,
    ]


def test_invoice_entry_cannot_be_reversed(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    with pytest.raises(AccountingError, match="es el de la factura"):
        accounting.reverse_entry(
            invoice.journal_entry, date=DAY, user=ctx.admin, document_reference="X"
        )


def test_base_currency_cannot_change_with_invoices(company_a, admin_a, ctx):
    # Empresa con facturas (un borrador basta) pero sin asientos de por medio: la regla
    # nueva es la que lo rechaza.
    with company_context(company_a):
        draft(ctx)
    assert not JournalEntry.objects.exists()
    with pytest.raises(AccountingError, match="facturas"):
        accounting.change_base_currency(currency=Currency.EUR, user=admin_a)


def test_non_xaf_company_cannot_invoice(make_user):
    company = Company.all_objects.create(name="Euros", base_currency=Currency.EUR)
    user = make_user("eur@example.com")
    from apps.core.models import Membership

    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    with company_context(company):
        customer = party_services.create_party(
            user=user, name="C", kind="company", is_customer=True
        )
        with pytest.raises(InvoicingError, match="XAF"):
            services.create_draft(user=user, customer=customer, lines=[])


# --------------------------------------------------------------- datos y configuración


def test_fiscal_profile_audit_records_old_and_new(ctx, admin_a):
    services.update_fiscal_profile(user=admin_a, city="Bata", share_capital=D("5000"))
    log = AuditLog.objects.filter(object_type="invoicing.CompanyFiscalProfile").latest("id")
    assert log.changes == {"city": ["Malabo", "Bata"], "share_capital": ["10000000", "5000"]}


def test_fiscal_profile_validation(ctx, admin_a):
    with pytest.raises(InvoicingError, match="ISO"):
        services.update_fiscal_profile(user=admin_a, country="XX")
    with pytest.raises(InvoicingError, match="decimales"):
        services.update_fiscal_profile(user=admin_a, share_capital=D("1.5"))  # XAF: 0


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_only_admin_edits_fiscal_profile(ctx, member, role):
    with pytest.raises(NotAuthorizedError):
        services.update_fiscal_profile(user=member(role), city="Bata")


def test_viewer_cannot_edit_settings(ctx, viewer_a):
    with pytest.raises(NotAuthorizedError):
        services.update_invoicing_settings(user=viewer_a, sales_journal=None)


def test_accountant_edits_settings_with_audit(ctx, accountant_a):
    """Decisión del usuario: la configuración de facturación la editan admin y contador."""
    services.update_invoicing_settings(
        user=accountant_a, default_revenue_account=ctx.accounts["706"]
    )
    log = AuditLog.objects.filter(object_type="invoicing.InvoicingSettings").latest("id")
    assert log.user == accountant_a
    assert log.changes == {"default_revenue_account": ["701", "706"]}


def test_accountant_manages_and_issues_viewer_cannot(ctx, accountant_a, viewer_a):
    invoice = services.create_draft(user=accountant_a, customer=ctx.customer, lines=[ln()])
    services.edit_draft(invoice, user=accountant_a, issue_date=DAY)
    assert services.issue_invoice(invoice, user=accountant_a).invoice.number
    other = draft(ctx)
    for call in (
        lambda: services.create_draft(user=viewer_a, customer=ctx.customer),
        lambda: services.edit_draft(other, user=viewer_a, notes="x"),
        lambda: services.delete_draft(other, user=viewer_a),
        lambda: services.issue_invoice(other, user=viewer_a),
    ):
        with pytest.raises(NotAuthorizedError):
            call()


def test_services_reject_objects_of_another_company(company_a, scene, scene_b, admin_a):
    with company_context(scene_b.customer.company_id):
        foreign = draft(scene_b)
    with company_context(company_a):
        with pytest.raises(InvoicingError, match="no existe"):
            services.create_draft(user=admin_a, customer=scene_b.customer)
        with pytest.raises(InvoicingError, match="no existe"):
            services.issue_invoice(foreign, user=admin_a)
        with pytest.raises(InvoicingError, match="no existe"):
            draft(scene, [ln(account=scene_b.accounts["701"])])
        assert not Invoice.objects.filter(pk=foreign.pk).exists()


def test_amounts_are_decimal_never_float(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    assert isinstance(invoice.total, Decimal)
    debits = JournalEntryLine.objects.values_list("debit", flat=True)
    assert all(isinstance(x, Decimal) for x in debits)
