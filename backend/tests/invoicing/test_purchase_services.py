"""Servicios de facturas de compra (función 6b): normalización del número del proveedor,
borradores, registro, numeración FC, fechas, asiento generado, duplicados, cuentas de
gasto, configuración, permisos, auditoría, reversión y moneda base."""

import datetime

import pytest

from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod, JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Company, Role
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services as services
from apps.invoicing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseInvoiceStatus
from apps.invoicing.purchase_models import (
    expense_account_allowed,
    expense_prefix_problem,
    normalize_supplier_invoice_number,
)
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services

from .purchase_helpers import DAY, SUPPLIER_DAY, D, pdraft, pln, register

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


def _audit(obj, action):
    return AuditLog.objects.filter(
        object_type=obj._meta.label, object_id=str(obj.pk), action=action
    )


# ------------------------------------------------------------- normalización (puro)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("F-001", "F001"),
        ("f 001", "F001"),
        ("FV-2026/001", "FV2026001"),
        ("fv.2026_001", "FV2026001"),
        ("  A–12  ", "A12"),  # guion largo U+2013
        ("ＦＶ２０２６", "FV2026"),  # ancho completo (NFKC)
        ("a b", "AB"),  # espacio de no separación
        ("straße-1", "STRASSE1"),  # mayúsculas Unicode
        ("Nº 15", "NO15"),  # º -> o (NFKC) -> O
        ("001", "001"),  # los ceros a la izquierda cuentan
        ("1", "1"),
        ("é-1", "É1"),
        ("---", ""),
    ],
)
def test_normalize_supplier_invoice_number(raw, expected):
    assert normalize_supplier_invoice_number(raw) == expected


def test_normalized_forms_compare_equal_and_leading_zeros_differ():
    assert normalize_supplier_invoice_number("fv-001") == normalize_supplier_invoice_number(
        "FV 001"
    )
    assert normalize_supplier_invoice_number("001") != normalize_supplier_invoice_number("1")


# ---------------------------------------------------------------- regla de gastos


@pytest.mark.parametrize(
    ("code", "extra", "allowed"),
    [
        ("601", [], True),
        ("6011", [], True),
        ("605", [], True),
        ("612", [], True),
        ("622", [], True),
        ("632", [], True),
        ("603", [], False),  # variación de existencias
        ("6031", ["60"], False),  # excluida aunque un prefijo la cubra
        ("609", [], False),
        ("641", [], False),  # fuera de la regla por defecto
        ("641", ["64"], True),  # admitida con prefijo adicional
        ("661", ["66"], True),
        ("681", ["68"], False),  # nunca
        ("691", [], False),
        ("701", [], False),
        ("241", [], False),
        ("401", [], False),
    ],
)
def test_expense_account_rule(code, extra, allowed):
    assert expense_account_allowed(code, extra) is allowed


@pytest.mark.parametrize("prefix", ["6", "68", "681", "69", "603", "6031", "609", "70", "6a", ""])
def test_invalid_extra_expense_prefixes(prefix):
    assert expense_prefix_problem(prefix) is not None


@pytest.mark.parametrize("prefix", ["64", "65", "66", "67", "6011", "6052"])
def test_valid_extra_expense_prefixes(prefix):
    assert expense_prefix_problem(prefix) is None


# --------------------------------------------------------------------- borradores


def test_create_draft_without_number_and_audit(ctx):
    invoice = pdraft(ctx, [pln(price="1500.5", quantity="2"), pln(price="999", discount="50")])
    assert invoice.status == PurchaseInvoiceStatus.DRAFT
    assert invoice.number is None and invoice.journal_entry_id is None
    assert invoice.total == D("3501")
    assert invoice.supplier_invoice_number_normalized == "F001"
    log = _audit(invoice, AuditAction.CREATE).get()
    assert log.changes["supplier_invoice_number"] == "F-001"
    assert len(log.changes["lines"]) == 2


def test_supplier_number_is_required_and_visible(ctx):
    for bad in ("", "   ", "​", "--//--", "a\x00b", "x" * 61):
        with pytest.raises(InvoicingError):
            pdraft(ctx, number=bad)


def test_supplier_number_is_trimmed(ctx):
    invoice = pdraft(ctx, number="  A-1  ")
    assert invoice.supplier_invoice_number == "A-1"


def test_supplier_invoice_date_required_and_not_future(ctx):
    with pytest.raises(InvoicingError, match="obligatoria"):
        pdraft(ctx, supplier_invoice_date=None)
    tomorrow = accounting.today() + datetime.timedelta(days=1)
    with pytest.raises(InvoicingError, match="posterior a hoy"):
        pdraft(ctx, supplier_invoice_date=tomorrow, registration_date=None)


def test_registration_and_due_date_not_before_supplier_date(ctx):
    with pytest.raises(InvoicingError, match="registro"):
        pdraft(ctx, registration_date=SUPPLIER_DAY - datetime.timedelta(days=1))
    with pytest.raises(InvoicingError, match="vencimiento"):
        pdraft(ctx, due_date=SUPPLIER_DAY - datetime.timedelta(days=1))


def test_supplier_must_be_active_supplier(ctx):
    customer = party_services.create_party(
        user=ctx.admin, name="Solo cliente", kind="company", is_customer=True
    )
    with pytest.raises(InvoicingError, match="proveedor"):
        pdraft(ctx, supplier=customer)
    party_services.set_party_active(ctx.supplier, is_active=False, user=ctx.admin)
    with pytest.raises(InvoicingError, match="desactivado"):
        pdraft(ctx)


def test_default_expense_account_is_used(ctx):
    invoice = pdraft(ctx, [pln()])
    assert invoice.lines.get().account == ctx.accounts["601"]


@pytest.mark.parametrize("code", ["603", "641", "681", "691", "701", "401", "411", "571"])
def test_line_account_outside_the_rule_is_rejected(ctx, code):
    with pytest.raises(InvoicingError):
        pdraft(ctx, [pln(account=ctx.accounts[code])])


def test_extra_prefix_admits_class_6_accounts(ctx):
    with pytest.raises(InvoicingError):
        pdraft(ctx, [pln(account=ctx.accounts["641"])])
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["64"])
    invoice = pdraft(ctx, [pln(account=ctx.accounts["641"])])
    assert invoice.lines.get().account.code == "641"


def test_edit_draft_audits_only_changes_and_renormalizes(ctx):
    invoice = pdraft(ctx, [pln(), pln(price="2000")])
    services.edit_purchase_draft(
        invoice,
        user=ctx.admin,
        supplier_invoice_number="g/77",
        lines=[pln(), pln(price="3000")],
    )
    invoice.refresh_from_db()
    assert invoice.supplier_invoice_number_normalized == "G77"
    assert invoice.total == D("4000")
    log = _audit(invoice, AuditAction.UPDATE).get()
    assert log.changes["supplier_invoice_number"] == ["F-001", "g/77"]
    before, after = log.changes["lines"]
    assert [line["line_no"] for line in before] == [2]
    assert [line["line_no"] for line in after] == [2]


def test_edit_without_changes_does_nothing(ctx):
    invoice = pdraft(ctx)
    services.edit_purchase_draft(invoice, user=ctx.admin, notes="")
    assert not _audit(invoice, AuditAction.UPDATE).exists()


def test_delete_draft_is_audited_with_content(ctx):
    invoice = pdraft(ctx, [pln(), pln()])
    pk = invoice.pk
    services.delete_purchase_draft(invoice, user=ctx.admin)
    assert not PurchaseInvoice.objects.filter(pk=pk).exists()
    log = AuditLog.objects.get(action=AuditAction.DELETE, object_id=str(pk))
    assert len(log.changes["lines"]) == 2


# ----------------------------------------------------------------------- registro


def test_register_creates_entry_number_and_snapshot(ctx):
    invoice = pdraft(ctx, [pln(price="1000"), pln(price="500", account=ctx.accounts["622"])])
    result = register(ctx, invoice)
    invoice = result.invoice
    assert result.warnings[0] == services.VAT_NOT_REGISTERED_WARNING
    assert invoice.status == PurchaseInvoiceStatus.REGISTERED
    assert invoice.number == "FC-2026-000001"
    assert invoice.registration_date == DAY
    assert invoice.due_date == SUPPLIER_DAY + datetime.timedelta(days=30)
    assert invoice.supplier_name == "Proveedor Uno SL" and invoice.supplier_tax_id == "P-001"
    entry = invoice.journal_entry
    assert entry.journal == ctx.journal
    assert entry.date == DAY
    assert entry.document_reference == "F-001"
    assert entry.document_date == SUPPLIER_DAY
    lines = {
        (line.account.code, line.debit, line.credit, line.party_id)
        for line in JournalEntryLine.objects.filter(entry=entry)
    }
    assert lines == {
        ("601", D("1000"), D("0"), None),
        ("622", D("500"), D("0"), None),
        ("401", D("0"), D("1500"), ctx.supplier.pk),
    }
    log = _audit(invoice, AuditAction.REGISTER).get()
    assert log.changes["number"] == "FC-2026-000001"
    assert log.changes["journal_entry"] == entry.number
    assert "address" not in str(log.changes["supplier"])


def test_register_groups_lines_by_account(ctx):
    invoice = register(ctx, pdraft(ctx, [pln(price="100"), pln(price="200")])).invoice
    debits = JournalEntryLine.objects.filter(entry=invoice.journal_entry, debit__gt=0)
    assert [(line.account.code, line.debit) for line in debits] == [("601", D("300"))]


def test_numbering_is_correlative_per_fiscal_year(ctx):
    numbers = [register(ctx, pdraft(ctx, number=f"N{n}")).invoice.number for n in range(3)]
    assert numbers == ["FC-2026-000001", "FC-2026-000002", "FC-2026-000003"]


def test_series_restarts_in_another_fiscal_year(ctx):
    first = register(
        ctx,
        pdraft(
            ctx,
            number="OLD",
            supplier_invoice_date=datetime.date(2025, 12, 1),
            registration_date=datetime.date(2025, 12, 2),
        ),
    ).invoice
    second = register(ctx, pdraft(ctx, number="NEW")).invoice
    assert first.number == "FC-2025-000001"
    assert second.number == "FC-2026-000001"


def test_registration_date_defaults_to_today(ctx):
    today = accounting.today()
    invoice = pdraft(ctx, registration_date=None, supplier_invoice_date=today)
    invoice = register(ctx, invoice).invoice
    assert invoice.registration_date == today == invoice.journal_entry.date


def test_due_date_without_supplier_term_is_supplier_date(ctx):
    """Sin plazo como proveedor: contado, aunque tenga plazo como cliente (decisión del
    usuario: plazos separados)."""
    party_services.edit_party(
        ctx.supplier, user=ctx.admin, supplier_payment_term_days=None, payment_term_days=60
    )
    invoice = register(ctx, pdraft(ctx)).invoice
    assert invoice.due_date == SUPPLIER_DAY


def test_due_date_uses_the_supplier_term_not_the_customer_term(ctx):
    party_services.edit_party(
        ctx.supplier, user=ctx.admin, supplier_payment_term_days=10, payment_term_days=60
    )
    invoice = register(ctx, pdraft(ctx)).invoice
    assert invoice.due_date == SUPPLIER_DAY + datetime.timedelta(days=10)


def test_registration_date_may_be_earlier_than_the_last_registered(ctx):
    """Decisión del usuario (revisión de la 6b): cualquier periodo abierto; el número FC
    sigue el orden de registro. (Antes esta prueba exigía el error "mismo orden".)"""
    first = register(ctx, pdraft(ctx, number="A")).invoice
    earlier = pdraft(ctx, number="B", registration_date=DAY - datetime.timedelta(days=1))
    earlier = register(ctx, earlier).invoice
    assert (first.number, earlier.number) == ("FC-2026-000001", "FC-2026-000002")
    assert earlier.registration_date < first.registration_date
    assert earlier.journal_entry.date == earlier.registration_date


def test_register_needs_lines_and_positive_total(ctx):
    with pytest.raises(InvoicingError, match="líneas"):
        register(ctx, pdraft(ctx, []))
    with pytest.raises(InvoicingError, match="mayor que cero"):
        register(ctx, pdraft(ctx, [pln(price="0")], number="Z"))


def test_register_needs_settings(company_a, admin_a):
    with company_context(company_a):
        from .purchase_helpers import build_purchase_scene

        scene = build_purchase_scene(company_a, admin_a)
        invoice = pdraft(scene)
        services.update_purchasing_settings(user=admin_a, purchase_journal=None)
        with pytest.raises(InvoicingError, match="diario de compras"):
            register(scene, invoice)


def test_register_rejects_period_locked(ctx, company_a):
    invoice = pdraft(ctx)
    period = AccountingPeriod.objects.get(start_date=datetime.date(2026, 3, 1))
    accounting.change_period_status(period, status="locked", user=ctx.admin)
    with pytest.raises(InvoicingError, match="registrar la factura de compra"):
        register(ctx, invoice)


def test_register_rejects_future_and_out_of_fiscal_year(ctx):
    invoice = pdraft(
        ctx,
        supplier_invoice_date=datetime.date(2018, 1, 1),
        registration_date=datetime.date(2018, 1, 2),
    )
    with pytest.raises(InvoicingError, match="ejercicio"):
        register(ctx, invoice)


def test_register_revalidates_accounts_with_current_settings(ctx):
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["64"])
    invoice = pdraft(ctx, [pln(account=ctx.accounts["641"])])
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=[])
    with pytest.raises(InvoicingError, match="no está admitida"):
        register(ctx, invoice)


def test_registered_invoice_is_immutable_in_services(ctx):
    invoice = register(ctx, pdraft(ctx)).invoice
    with pytest.raises(InvoicingError, match="registrada"):
        services.edit_purchase_draft(invoice, user=ctx.admin, notes="x")
    with pytest.raises(InvoicingError, match="registrada"):
        services.delete_purchase_draft(invoice, user=ctx.admin)
    with pytest.raises(InvoicingError, match="registrada"):
        register(ctx, invoice)


def test_supplier_number_with_sales_invoice_form_is_accepted_as_justificante(ctx):
    """Un proveedor que numera como nuestras facturas de venta (FV-AAAA-NNNNNN): su
    asiento lleva ese justificante (la base lo acepta por el vínculo con la factura de
    compra); un asiento manual con ese justificante se sigue rechazando."""
    invoice = register(ctx, pdraft(ctx, number="FV-2026-000123")).invoice
    assert invoice.journal_entry.document_reference == "FV-2026-000123"
    with pytest.raises(AccountingError, match="factura de venta"):
        accounting.create_entry(
            journal=ctx.journal,
            date=DAY,
            description="manual",
            document_reference="FV-2026-000124",
            lines=[
                accounting.LineInput(account=ctx.accounts["601"], debit=D("1")),
                accounting.LineInput(account=ctx.accounts["571"], credit=D("1")),
            ],
            user=ctx.admin,
        )


def test_missing_supplier_tax_id_warns(ctx):
    supplier = party_services.create_party(
        user=ctx.admin, name="Sin NIF SA", kind="company", is_supplier=True
    )
    result = register(ctx, pdraft(ctx, supplier=supplier))
    assert result.warnings[0] == services.VAT_NOT_REGISTERED_WARNING
    assert "sin NIF" in result.warnings[1]


# ------------------------------------------------------------------ duplicados


def test_duplicate_draft_warns_and_registration_is_rejected(ctx):
    first = pdraft(ctx, number="FV-2026/001")
    second = pdraft(ctx, number="fv 2026 001")
    assert services.purchase_draft_warnings(second) == [
        services.DUPLICATE_DRAFT_WARNING.format(pk=first.pk, supplier_number="FV-2026/001")
    ]
    register(ctx, first)
    warnings = services.purchase_draft_warnings(second)
    assert len(warnings) == 1 and "FC-2026-000001" in warnings[0]
    with pytest.raises(InvoicingError, match="ya tiene registrada"):
        register(ctx, second)
    # Nada a medias: sigue en borrador y la serie no avanzó.
    assert PurchaseInvoice.objects.get(pk=second.pk).status == PurchaseInvoiceStatus.DRAFT
    third = register(ctx, pdraft(ctx, number="OTRA")).invoice
    assert third.number == "FC-2026-000002"


def test_same_number_for_another_supplier_is_allowed(ctx):
    other = party_services.create_party(
        user=ctx.admin, name="Proveedor Dos", kind="company", is_supplier=True, tax_id="P-2"
    )
    register(ctx, pdraft(ctx, number="F-001"))
    invoice = pdraft(ctx, supplier=other, number="F-001")
    assert services.purchase_draft_warnings(invoice) == []
    assert register(ctx, invoice).invoice.number == "FC-2026-000002"


def test_leading_zeros_make_a_different_number(ctx):
    register(ctx, pdraft(ctx, number="001"))
    assert register(ctx, pdraft(ctx, number="1")).invoice.status == "registered"


def test_duplicate_detected_across_fiscal_years(ctx):
    register(
        ctx,
        pdraft(
            ctx,
            number="X-1",
            supplier_invoice_date=datetime.date(2025, 6, 1),
            registration_date=datetime.date(2025, 6, 1),
        ),
    )
    with pytest.raises(InvoicingError, match="ya tiene registrada"):
        register(ctx, pdraft(ctx, number="x1"))


# -------------------------------------------------------------------- permisos


@pytest.mark.parametrize("role", [Role.VIEWER])
def test_viewer_cannot_write(ctx, member, role):
    user = member(role)
    invoice = pdraft(ctx)
    with pytest.raises(NotAuthorizedError):
        services.create_purchase_draft(
            user=user,
            supplier=ctx.supplier,
            supplier_invoice_number="Z",
            supplier_invoice_date=SUPPLIER_DAY,
            supplier_total=D(1),
        )
    with pytest.raises(NotAuthorizedError):
        services.edit_purchase_draft(invoice, user=user, notes="x")
    with pytest.raises(NotAuthorizedError):
        services.delete_purchase_draft(invoice, user=user)
    with pytest.raises(NotAuthorizedError):
        services.register_purchase_invoice(invoice, user=user)
    with pytest.raises(NotAuthorizedError):
        services.update_purchasing_settings(user=user, extra_expense_prefixes=[])


def test_accountant_can_register_and_configure(ctx, accountant_a):
    invoice = pdraft(ctx)
    result = services.register_purchase_invoice(invoice, user=accountant_a)
    assert result.invoice.registered_by == accountant_a
    services.update_purchasing_settings(user=accountant_a, extra_expense_prefixes=["65"])


def test_user_none_is_rejected(ctx):
    with pytest.raises(NotAuthorizedError):
        services.register_purchase_invoice(pdraft(ctx), user=None)


# -------------------------------------------------------------- configuración


def test_settings_rules(ctx):
    admin = ctx.admin
    with pytest.raises(InvoicingError, match="40"):
        services.update_purchasing_settings(user=admin, payable_account=ctx.accounts["411"])
    plain = accounting.create_account(code="4011", name="Proveedores sin tercero", user=admin)
    with pytest.raises(InvoicingError, match="exigir tercero"):
        services.update_purchasing_settings(user=admin, payable_account=plain)
    with pytest.raises(InvoicingError):
        services.update_purchasing_settings(user=admin, default_expense_account=ctx.accounts["681"])
    for bad in (["6"], ["68"], ["69"], ["603"], ["70"], [64]):
        with pytest.raises(InvoicingError):
            services.update_purchasing_settings(user=admin, extra_expense_prefixes=bad)
    settings = services.update_purchasing_settings(
        user=admin, extra_expense_prefixes=[" 65", "64", "64"]
    )
    assert settings.extra_expense_prefixes == ["64", "65"]
    log = _audit(settings, AuditAction.UPDATE).filter(changes__has_key="extra_expense_prefixes")
    assert log.get().changes["extra_expense_prefixes"] == [[], ["64", "65"]]


def test_cannot_remove_prefix_of_default_account(ctx):
    services.update_purchasing_settings(
        user=ctx.admin,
        extra_expense_prefixes=["64"],
        default_expense_account=ctx.accounts["641"],
    )
    with pytest.raises(InvoicingError, match="quitar su prefijo"):
        services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=[])


# ------------------------------------------------- reversión y moneda base (servicio)


def test_purchase_entry_cannot_be_reversed(ctx):
    invoice = register(ctx, pdraft(ctx)).invoice
    with pytest.raises(AccountingError, match="factura de compra"):
        accounting.reverse_entry(
            invoice.journal_entry, date=DAY, user=ctx.admin, document_reference="CORR-1"
        )


def test_base_currency_cannot_change_with_purchase_drafts(ctx, company_a):
    pdraft(ctx)
    with pytest.raises(AccountingError, match="facturas de compra"):
        accounting.change_base_currency(currency="EUR", user=ctx.admin)
    assert Company.all_objects.get(pk=company_a.pk).base_currency == "XAF"


def test_draft_rejected_when_base_currency_is_not_xaf(company_b, admin_b):
    from .purchase_helpers import build_purchase_scene

    with company_context(company_b):
        scene = build_purchase_scene(company_b, admin_b)
        accounting.change_base_currency(currency="EUR", user=admin_b)
        with pytest.raises(InvoicingError, match="moneda base"):
            pdraft(scene)


def test_lines_are_replaced_not_updated(ctx):
    invoice = pdraft(ctx, [pln(), pln()])
    services.edit_purchase_draft(invoice, user=ctx.admin, lines=[pln(price="7")])
    assert list(PurchaseInvoiceLine.objects.filter(invoice=invoice).values_list("amount")) == [
        (D("7"),)
    ]
