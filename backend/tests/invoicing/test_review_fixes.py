"""Correcciones de las revisiones de la función 6a (servicios y base de datos).

- Auditoría de la edición: solo las líneas que cambian, con importes normalizados.
- Decimales de entrada con demasiadas cifras: error de negocio, nunca de ``decimal``.
- Regla de cuentas de ingresos (70 salvo 709, más prefijos de la clase 7 configurados)
  y cuenta de clientes 41, en el servicio y en la base.
- Capital social y moneda base; libro con el rol de la facturación y control de cuadre.
- Trigger de emisión: diario y cuenta de clientes configurados y copia fija del emisor.
- Tope de 200 líneas en la base.
"""

import dataclasses
import datetime
from types import SimpleNamespace

import pytest
from django.db import DatabaseError

from apps.accounting import services as accounting
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Currency, Role
from apps.core.tenancy import company_context
from apps.invoicing import permissions, reports, services
from apps.invoicing.models import CompanyFiscalProfile, InvoiceLine, InvoicingSettings
from apps.invoicing.services import InvoiceLineInput, InvoicingError

from ..accounting.helpers import CHECK_VIOLATION, db_accepts, db_rejects, sql
from .helpers import DAY, D, draft, issue, ln

pytestmark = pytest.mark.django_db

MARCH = {"date_from": datetime.date(2026, 3, 1), "date_to": datetime.date(2026, 3, 31)}


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


def _audit(obj, action):
    return AuditLog.objects.filter(
        object_type=f"invoicing.{type(obj).__name__}", object_id=str(obj.pk), action=action
    )


def _account(code, admin, **extra):
    return accounting.create_account(code=code, name=f"Cuenta {code}", user=admin, **extra)


def _issue_error(ctx, invoice) -> str | None:
    with pytest.raises(DatabaseError) as excinfo:
        issue(ctx, invoice)
    return getattr(excinfo.value.__cause__, "sqlstate", None)


# ------------------------------------------------------------- auditoría de la edición


def test_edit_audits_only_the_lines_that_change(ctx):
    invoice = draft(ctx, [ln(description="A"), ln(description="B"), ln(description="C")])
    services.edit_draft(
        invoice, user=ctx.admin, lines=[ln(description="A"), ln(description="B2", price="2000")]
    )
    log = _audit(invoice, AuditAction.UPDATE).get()
    before, after = log.changes["lines"]
    assert [line["line_no"] for line in before] == [2, 3]
    assert [line["line_no"] for line in after] == [2]
    assert after[0]["description"] == "B2" and after[0]["amount"] == "2000"
    # Formatos normalizados: lo leído de la base ("1.0000", "1000.00") igual que lo nuevo.
    assert before[0]["quantity"] == "1" and before[0]["amount"] == "1000"
    assert "total" not in log.changes  # 3000 antes y después


def test_edit_with_same_lines_in_another_format_is_a_no_op(ctx):
    invoice = draft(ctx, [ln(quantity="2", price="1000.5")])
    same = InvoiceLineInput("Servicio", D("2.000"), D("1000.50"), D("0.00"))
    services.edit_draft(invoice, user=ctx.admin, lines=[same])
    assert not _audit(invoice, AuditAction.UPDATE).exists()


# ---------------------------------------------------------------- decimales de entrada


def test_values_with_too_many_digits_give_a_business_error(ctx):
    with pytest.raises(InvoicingError, match="demasiadas cifras"):
        draft(ctx, [InvoiceLineInput("x", D("1." + "0" * 40), D("1"))])


def test_trailing_zeros_within_the_limit_are_accepted(ctx):
    invoice = draft(ctx, [InvoiceLineInput("x", D("2.00000000"), D("1000.000000"))])
    assert invoice.total == D("2000")


def test_line_amount_never_raises_decimal_exceptions():
    with pytest.raises(InvoicingError):
        services.line_amount(D("9" * 70), D("9" * 70), D("0"), Currency.XAF)


# ------------------------------------------------------------------ cuentas admitidas


def test_revenue_rule_by_default_is_70_except_709(ctx):
    for code in ("709", "758"):
        account = _account(code, ctx.admin)
        with pytest.raises(InvoicingError, match="no está admitida"):
            draft(ctx, [ln(account=account)])


def test_extra_prefixes_extend_the_rule_and_are_audited(ctx, accountant_a):
    other = _account("758", ctx.admin)
    services.update_invoicing_settings(user=accountant_a, extra_revenue_prefixes=["75", " 75 "])
    settings = InvoicingSettings.objects.get()
    assert settings.extra_revenue_prefixes == ["75"]
    log = _audit(settings, AuditAction.UPDATE).latest("id")
    assert log.user == accountant_a
    assert log.changes == {"extra_revenue_prefixes": [[], ["75"]]}
    invoice = draft(ctx, [ln(account=other)])
    # Si se quita el prefijo, el borrador ya no se emite (servicio).
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[])
    with pytest.raises(InvoicingError, match="no está admitida"):
        issue(ctx, invoice)


@pytest.mark.parametrize("prefixes", [["80"], ["7a"], ["7" * 11], [75], "75", [""]])
def test_invalid_prefixes_are_rejected(ctx, prefixes):
    with pytest.raises(InvoicingError, match="prefij"):
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=prefixes)


def test_too_many_prefixes_are_rejected(ctx):
    with pytest.raises(InvoicingError, match="como máximo 20"):
        services.update_invoicing_settings(
            user=ctx.admin, extra_revenue_prefixes=[f"75{n:02d}" for n in range(21)]
        )


def test_default_revenue_account_must_follow_the_rule(ctx):
    rebates = _account("709", ctx.admin)
    with pytest.raises(InvoicingError, match="no está admitida"):
        services.update_invoicing_settings(user=ctx.admin, default_revenue_account=rebates)
    other = _account("758", ctx.admin)
    services.update_invoicing_settings(
        user=ctx.admin, extra_revenue_prefixes=["75"], default_revenue_account=other
    )
    with pytest.raises(InvoicingError, match="cámbiala antes"):
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[])


def test_database_enforces_the_settings_rules(ctx):
    settings = InvoicingSettings.objects.get()
    rebates = _account("709", ctx.admin)
    update = "UPDATE invoicing_invoicingsettings SET {} WHERE id = %s"
    for assignment, value in [
        ("receivable_account_id = %s", ctx.accounts["571"].pk),
        ("default_revenue_account_id = %s", rebates.pk),
        ("extra_revenue_prefixes = %s::varchar[]", ["80"]),
        ("extra_revenue_prefixes = %s::varchar[]", ["75", "75"]),
        ("extra_revenue_prefixes = %s::varchar[]", ["7x"]),
        ("extra_revenue_prefixes = %s::varchar[]", [None]),
    ]:
        statement = update.format(assignment)
        assert (
            db_rejects(lambda s=statement, v=value: sql(s, [v, settings.pk])) == CHECK_VIOLATION
        ), assignment
    db_accepts(
        lambda: sql(update.format("extra_revenue_prefixes = %s::varchar[]"), [["75"], settings.pk])
    )


def test_database_rejects_lines_with_accounts_outside_the_rule(ctx):
    invoice = draft(ctx)
    rebates = _account("709", ctx.admin)

    def insert(account, line_no=2):
        InvoiceLine.objects.create(
            company_id=invoice.company_id,
            invoice=invoice,
            line_no=line_no,
            description="x",
            quantity=D("1"),
            unit_price=D("1"),
            discount_percent=D("0"),
            account=account,
            amount=D("1"),
        )

    assert db_rejects(lambda: insert(rebates)) == CHECK_VIOLATION
    # Tope de líneas en la base: número de línea de 1 a 200.
    assert db_rejects(lambda: insert(ctx.accounts["701"], line_no=201)) == CHECK_VIOLATION
    db_accepts(lambda: insert(ctx.accounts["701"], line_no=200))


# ------------------------------------------------------------ trigger de la emisión


def test_database_rejects_an_issue_posted_to_another_journal(ctx, monkeypatch):
    other = accounting.create_journal(code="OTR", name="Otro", user=ctx.admin)
    real = accounting.post_invoice_entry
    monkeypatch.setattr(
        accounting, "post_invoice_entry", lambda **kw: real(**{**kw, "journal": other})
    )
    assert _issue_error(ctx, draft(ctx)) == CHECK_VIOLATION


def test_database_rejects_an_issue_charged_to_another_receivable_account(ctx, monkeypatch):
    other = _account("416", ctx.admin, requires_party=True)
    real = accounting.post_invoice_entry

    def fake(**kw):
        lines = [dataclasses.replace(kw["lines"][0], account=other), *kw["lines"][1:]]
        return real(**{**kw, "lines": lines})

    monkeypatch.setattr(accounting, "post_invoice_entry", fake)
    assert _issue_error(ctx, draft(ctx)) == CHECK_VIOLATION


def test_database_rejects_an_issuer_snapshot_that_differs_from_the_profile(ctx, monkeypatch):
    class _Manager:
        def first(self):
            return CompanyFiscalProfile.objects.first()

        def get(self, **kwargs):
            profile = CompanyFiscalProfile.objects.get(**kwargs)
            profile.legal_name = "Otra razón social"
            return profile

    monkeypatch.setattr(services, "CompanyFiscalProfile", SimpleNamespace(objects=_Manager()))
    assert _issue_error(ctx, draft(ctx)) == CHECK_VIOLATION


# ---------------------------------------------------------- capital y moneda base


def test_base_currency_change_rejected_if_the_capital_does_not_fit(ctx, company_a):
    accounting.change_base_currency(currency=Currency.EUR, user=ctx.admin)
    services.update_fiscal_profile(user=ctx.admin, share_capital=D("1000.50"))
    with pytest.raises(AccountingError, match="capital social"):
        accounting.change_base_currency(currency=Currency.XAF, user=ctx.admin)
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE core_company SET base_currency = 'XAF' WHERE id = %s", [company_a.pk]
            )
        )
        == CHECK_VIOLATION
    )
    services.update_fiscal_profile(user=ctx.admin, share_capital=D("1000"))
    accounting.change_base_currency(currency=Currency.XAF, user=ctx.admin)


def test_issue_rejects_a_capital_with_more_decimals_than_the_currency(ctx):
    sql("UPDATE invoicing_companyfiscalprofile SET share_capital = 1.5")
    with pytest.raises(InvoicingError, match="capital social"):
        issue(ctx, draft(ctx))


# ------------------------------------------------------------------------- libro


def test_book_checks_the_invoicing_report_roles(ctx, viewer_a, monkeypatch):
    monkeypatch.setattr(permissions, "REPORT_ROLES", (Role.ADMIN,))
    with pytest.raises(NotAuthorizedError):
        reports.issued_invoices_book(user=viewer_a, **MARCH)
    reports.issued_invoices_book(user=ctx.admin, **MARCH)


def _manual_charge(ctx, reference="MAN-1", amount="300"):
    return accounting.create_entry(
        journal=ctx.journal,
        date=DAY,
        description="Manual",
        document_reference=reference,
        document_date=DAY,
        lines=[
            accounting.LineInput(account=ctx.accounts["411"], debit=D(amount), party=ctx.customer),
            accounting.LineInput(account=ctx.accounts["701"], credit=D(amount)),
        ],
        user=ctx.admin,
    )


def test_book_ledger_check_balances_and_lists_manual_charges_apart(ctx):
    """U1 y U3: el cuadre va por la clave factura -> asiento (siempre 0) y los cargos
    manuales a la 41 en el diario de ventas se listan aparte."""
    issue(ctx, draft(ctx))
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert check.journal_code == "VEN"
    assert check.book_total == check.invoice_entries_debit == D("1000")
    assert check.difference == 0 and check.manual_movements_count == 0
    entry = _manual_charge(ctx)
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert check.difference == 0  # el asiento manual no descuadra
    assert check.manual_movements_count == 1 and check.manual_debit_total == D("300")
    (charge,) = check.manual_movements
    assert (charge.entry_id, charge.document_reference, charge.account_code) == (
        entry.pk,
        "MAN-1",
        "411",
    )
    assert charge.party_name == ctx.customer.name and charge.debit == D("300")


def test_book_manual_charges_are_capped_but_count_and_total_are_complete(ctx, monkeypatch):
    monkeypatch.setattr(reports, "MANUAL_MOVEMENTS_LIMIT", 2)
    for n in range(3):
        _manual_charge(ctx, reference=f"MAN-{n}", amount="100")
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert len(check.manual_movements) == 2
    assert check.manual_movements_count == 3 and check.manual_debit_total == D("300")


def test_book_ledger_check_without_settings_still_balances_by_invoice(ctx):
    issue(ctx, draft(ctx))
    services.update_invoicing_settings(user=ctx.admin, sales_journal=None)
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert check.journal_code is None
    assert check.invoice_entries_debit == D("1000") and check.difference == 0
    assert check.manual_journal_codes == ["VEN"]  # el diario de los asientos de factura


# --------------------------------------------------------------------- aviso del IVA


def test_every_issue_warns_that_the_invoice_has_no_vat(ctx):
    result = issue(ctx, draft(ctx))
    assert result.warnings == [
        services.VAT_NOT_INCLUDED_WARNING,
        services.DELIVERY_DATE_MISSING_WARNING,
    ]
    assert "IVA" in result.warnings[0] and "función 7" in result.warnings[0]
    log = _audit(result.invoice, AuditAction.ISSUE).get()
    assert log.changes["warnings"] == result.warnings


# --------------------------------------------- tercera vuelta: movimientos manuales (D1)


def test_book_manual_movements_include_credits_and_reversal_links(ctx):
    """D1: todos los movimientos manuales a la 41 del diario de ventas (Debe y Haber),
    con totales y neto; las reversiones se ven enlazadas, sin ocultarse."""
    issue(ctx, draft(ctx))
    original = _manual_charge(ctx, reference="MAN-1", amount="300")
    accounting.create_entry(
        journal=ctx.journal,
        date=DAY,
        description="Cobro manual",
        document_reference="MAN-COBRO",
        document_date=DAY,
        lines=[
            accounting.LineInput(account=ctx.accounts["571"], debit=D("100")),
            accounting.LineInput(account=ctx.accounts["411"], credit=D("100"), party=ctx.customer),
        ],
        user=ctx.admin,
    )
    reversal = accounting.reverse_entry(
        original, date=DAY, user=ctx.admin, document_reference="CORR-1"
    )
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert check.difference == 0  # el cuadre sigue solo con los asientos de factura
    assert check.manual_movements_count == 3
    # El storno (0021) resta en la misma columna: Debe 300 − 300, Haber 100; neto igual.
    assert check.manual_debit_total == 0 and check.manual_credit_total == D("100")
    assert check.manual_net == D("-100")
    rows = {m.document_reference: m for m in check.manual_movements}
    assert rows["MAN-1"].debit == D("300") and rows["MAN-1"].credit == 0
    assert rows["MAN-1"].reversed_by_number == reversal.number
    assert rows["MAN-1"].reversal_of_number is None
    assert (
        rows["CORR-1"].debit == D("-300")
        and rows["CORR-1"].credit == 0
        and rows["CORR-1"].reversal_of_number == original.number
    )
    assert rows["MAN-COBRO"].credit == D("100") and rows["MAN-COBRO"].reversed_by_number is None


def test_book_reversal_link_only_if_the_reversal_is_in_the_snapshot(ctx, monkeypatch):
    from apps.accounting import reports as accounting_reports

    original = _manual_charge(ctx, reference="MAN-1")
    frozen = accounting_reports._start(ctx.admin, None)
    accounting.reverse_entry(original, date=DAY, user=ctx.admin, document_reference="CORR-1")
    monkeypatch.setattr(accounting_reports, "_start", lambda *a, **k: frozen)
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    (row,) = check.manual_movements
    assert row.document_reference == "MAN-1" and row.reversed_by_number is None


def test_book_ledger_check_only_reads_the_active_company(ctx, scene_b, company_b, admin_b):
    """S1: configuración y diarios filtrados por la empresa (además de la RLS)."""
    with company_context(company_b):
        other = accounting.create_journal(code="VB2", name="Ventas B", user=admin_b)
        services.update_invoicing_settings(user=admin_b, sales_journal=other)
    issue(ctx, draft(ctx))
    check = reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert check.journal_code == "VEN" and check.manual_journal_codes == ["VEN"]
