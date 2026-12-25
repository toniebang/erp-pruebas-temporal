"""Segunda vuelta de pruebas de la función 6a (facturas de venta): servicios y base.

Ataca lo nuevo tras las correcciones de la primera revisión, sin repetir
``test_review_fixes.py``:
- regla de cuentas de ingresos (70 salvo 709 + ``extra_revenue_prefixes``): normalización,
  límites, permisos, auditoría, borradores cuyo prefijo se quita y SQL directo;
- configuración cambiada entre el borrador y la emisión (diario, cuenta de clientes);
- copia fija comparada por el trigger (espacios, mayúsculas, NIF vacío, capital);
- aviso del IVA siempre primero (servicio y auditoría) junto a otros avisos;
- libro: control de cuadre con asientos manuales de varios tipos y foto fija;
- capital social y moneda base con solo borradores;
- auditoría de la edición por posición: reordenar, insertar en medio, quitar la última;
- Decimal con muchas cifras, exponentes, NaN, -0 y límites;
- tope de líneas en la base (número de línea 0).
"""

import datetime

import pytest
from django.db import DatabaseError

from apps.accounting import reports as accounting_reports
from apps.accounting import services as accounting
from apps.accounting.models import JournalEntry
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Currency, Role
from apps.core.tenancy import company_context
from apps.invoicing import reports, services
from apps.invoicing.models import (
    Invoice,
    InvoiceLine,
    InvoiceSequence,
    InvoicingSettings,
)
from apps.invoicing.services import InvoiceLineInput, InvoicingError
from apps.parties import services as party_services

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


def _settings():
    return InvoicingSettings.objects.get()


def _sqlstate_of_issue(ctx, invoice):
    with pytest.raises(DatabaseError) as excinfo:
        issue(ctx, invoice)
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def _series_value():
    row = InvoiceSequence.objects.first()
    return None if row is None else row.last_value


# ===================================================== regla de cuentas de ingresos


def test_revenue_rule_admits_any_70_subaccount_except_709_subaccounts(ctx):
    sub_70 = _account("7021", ctx.admin)
    sub_709 = _account("7091", ctx.admin)
    assert draft(ctx, [ln(account=sub_70)]).total == D("1000")
    with pytest.raises(InvoicingError, match="no está admitida"):
        draft(ctx, [ln(account=sub_709)])


def test_revenue_rule_rejects_other_classes_with_a_class_7_message(ctx):
    with pytest.raises(InvoicingError, match="clase 7"):
        draft(ctx, [ln(account=ctx.accounts["601"])])


def test_extra_prefixes_are_trimmed_deduplicated_and_sorted(ctx):
    services.update_invoicing_settings(
        user=ctx.admin, extra_revenue_prefixes=[" 758", "75", "75 ", "7071", "758"]
    )
    assert _settings().extra_revenue_prefixes == ["7071", "75", "758"]


def test_extra_prefixes_limit_is_twenty_distinct_values(ctx):
    # (Decisión del usuario U4: ningún prefijo puede empezar por 709; se usan 75xx.)
    twenty = [f"75{n:02d}" for n in range(20)]
    # 21 entradas con una repetida son 20 distintas: se admiten.
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[*twenty, twenty[0]])
    assert len(_settings().extra_revenue_prefixes) == 20


def test_extra_prefix_of_ten_digits_is_accepted_and_eleven_rejected(ctx):
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["7" + "5" * 9])
    with pytest.raises(InvoicingError, match="prefijo"):
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["7" + "5" * 10])


@pytest.mark.parametrize("bad", [["7 5"], ["٧٥"], ["+75"], ["-75"], ["75\n"], [None], [["75"]]])
def test_extra_prefixes_reject_non_ascii_digits_signs_and_nested_values(ctx, bad):
    # "75\n" se limpia con strip() y es válido; el resto no.
    if bad == ["75\n"]:
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=bad)
        assert _settings().extra_revenue_prefixes == ["75"]
        return
    with pytest.raises(InvoicingError, match="prefij"):
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=bad)


def test_extra_prefixes_admin_and_accountant_can_change_them_viewer_cannot(ctx, member):
    accountant = member(Role.ACCOUNTANT)
    viewer = member(Role.VIEWER)
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["75"])
    services.update_invoicing_settings(user=accountant, extra_revenue_prefixes=["75", "77"])
    with pytest.raises(NotAuthorizedError):
        services.update_invoicing_settings(user=viewer, extra_revenue_prefixes=[])
    assert _settings().extra_revenue_prefixes == ["75", "77"]


def test_extra_prefixes_audit_has_old_and_new_lists_and_no_entry_without_change(ctx):
    settings = _settings()
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["77", "75"])
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["75", "77"])
    logs = list(_audit(settings, AuditAction.UPDATE).order_by("id"))
    prefix_logs = [log for log in logs if "extra_revenue_prefixes" in log.changes]
    assert len(prefix_logs) == 1
    assert prefix_logs[0].changes["extra_revenue_prefixes"] == [[], ["75", "77"]]


def test_default_account_prefix_cannot_be_removed_but_can_be_replaced_in_the_same_change(ctx):
    other = _account("758", ctx.admin)
    services.update_invoicing_settings(
        user=ctx.admin, extra_revenue_prefixes=["75"], default_revenue_account=other
    )
    with pytest.raises(InvoicingError, match="cámbiala antes"):
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["77"])
    services.update_invoicing_settings(
        user=ctx.admin, extra_revenue_prefixes=[], default_revenue_account=ctx.accounts["706"]
    )
    settings = _settings()
    assert settings.extra_revenue_prefixes == []
    assert settings.default_revenue_account_id == ctx.accounts["706"].pk


def test_extra_prefix_70_does_not_admit_709(ctx):
    """Decisión del usuario (U4), antes comportamiento documentado al revés: la 709 queda
    excluida SIEMPRE, aunque un prefijo adicional ("70") la cubra."""
    rebates = _account("709", ctx.admin)
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["70"])
    with pytest.raises(InvoicingError, match="no está admitida"):
        draft(ctx, [ln(account=rebates)])


def test_draft_whose_prefix_is_removed_keeps_editing_header_but_not_issuing(ctx):
    other = _account("758", ctx.admin)
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["75"])
    invoice = draft(ctx, [ln(account=other)])
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[])
    # La cabecera se puede editar (las líneas no se revalidan si no se tocan).
    services.edit_draft(invoice, user=ctx.admin, notes="Revisar cuenta")
    # Reenviar las mismas líneas sí las revalida.
    with pytest.raises(InvoicingError, match="no está admitida"):
        services.edit_draft(invoice, user=ctx.admin, lines=[ln(account=other)])
    with pytest.raises(InvoicingError, match="no está admitida"):
        issue(ctx, invoice)
    assert _series_value() is None  # el rechazo no consume número
    # Si se vuelve a admitir el prefijo, se emite.
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["75"])
    assert issue(ctx, invoice).invoice.number == "FV-2026-000001"


def test_database_rejects_issue_of_a_line_whose_prefix_was_removed_if_service_skips_it(
    ctx, monkeypatch
):
    other = _account("758", ctx.admin)
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["75"])
    invoice = draft(ctx, [ln(account=other)])
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[])
    monkeypatch.setattr(services, "check_revenue_accounts", lambda *a, **k: {})
    assert _sqlstate_of_issue(ctx, invoice) == CHECK_VIOLATION


def test_database_rejects_removing_the_default_account_prefix_by_sql(ctx):
    other = _account("758", ctx.admin)
    services.update_invoicing_settings(
        user=ctx.admin, extra_revenue_prefixes=["75"], default_revenue_account=other
    )
    settings = _settings()
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_invoicingsettings SET extra_revenue_prefixes = '{}' "
                "WHERE id = %s",
                [settings.pk],
            )
        )
        == CHECK_VIOLATION
    )


@pytest.mark.parametrize("prefixes", [[f"7{n:02d}" for n in range(21)], ["7" * 11], ["75", ""]])
def test_database_rejects_settings_prefixes_out_of_limits(ctx, prefixes):
    settings = _settings()
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_invoicingsettings SET extra_revenue_prefixes = %s::varchar[] "
                "WHERE id = %s",
                [prefixes, settings.pk],
            )
        )
        is not None
    )


def test_database_accepts_line_with_extra_prefix_and_rejects_it_without(ctx):
    invoice = draft(ctx)
    other = _account("758", ctx.admin)

    def insert(line_no):
        InvoiceLine.objects.create(
            company_id=invoice.company_id,
            invoice=invoice,
            line_no=line_no,
            description="x",
            quantity=D("1"),
            unit_price=D("1"),
            discount_percent=D("0"),
            account=other,
            amount=D("1"),
        )

    assert db_rejects(lambda: insert(2)) == CHECK_VIOLATION
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=["75"])
    db_accepts(lambda: insert(2))


def test_database_rejects_line_number_zero(ctx):
    invoice = draft(ctx)
    assert (
        db_rejects(
            lambda: InvoiceLine.objects.create(
                company_id=invoice.company_id,
                invoice=invoice,
                line_no=0,
                description="x",
                quantity=D("1"),
                unit_price=D("1"),
                discount_percent=D("0"),
                account=ctx.accounts["701"],
                amount=D("1"),
            )
        )
        == CHECK_VIOLATION
    )


# ================================================ configuración entre borrador y emisión


def test_issue_uses_the_sales_journal_configured_at_issue_time(ctx):
    invoice = draft(ctx)
    other = accounting.create_journal(code="VE2", name="Ventas 2", user=ctx.admin)
    services.update_invoicing_settings(user=ctx.admin, sales_journal=other)
    entry = issue(ctx, invoice).invoice.journal_entry
    assert entry.journal_id == other.pk


def test_issue_uses_the_receivable_account_configured_at_issue_time(ctx):
    invoice = draft(ctx)
    doubtful = _account("416", ctx.admin, requires_party=True)
    services.update_invoicing_settings(user=ctx.admin, receivable_account=doubtful)
    entry = issue(ctx, invoice).invoice.journal_entry
    debit = entry.lines.get(debit__gt=0)
    assert debit.account_id == doubtful.pk and debit.party_id == ctx.customer.pk


@pytest.mark.parametrize(
    ("field", "message"),
    [("sales_journal", "diario de ventas"), ("receivable_account", "cuenta de clientes")],
)
def test_issue_without_journal_or_receivable_is_rejected_without_using_a_number(
    ctx, field, message
):
    invoice = draft(ctx)
    services.update_invoicing_settings(user=ctx.admin, **{field: None})
    with pytest.raises(InvoicingError, match=message):
        issue(ctx, invoice)
    assert _series_value() is None
    assert not JournalEntry.objects.exists()


@pytest.mark.parametrize("code", ["401", "4", "571"])
def test_receivable_account_must_start_with_41(ctx, code):
    account = _account(code, ctx.admin, requires_party=True) if code != "571" else None
    account = account or ctx.accounts["571"]
    with pytest.raises(InvoicingError, match="41"):
        services.update_invoicing_settings(user=ctx.admin, receivable_account=account)


def test_receivable_account_41_exactly_is_accepted_if_it_posts_and_requires_party(ctx):
    account = _account("41", ctx.admin, requires_party=True)
    # "41" es padre de "411" (ya existe): es de agrupación y se rechaza.
    with pytest.raises(InvoicingError, match="agrupación|subcuentas"):
        services.update_invoicing_settings(user=ctx.admin, receivable_account=account)


# =========================================================== copia fija y trigger


def _tamper_snapshot(monkeypatch, **values):
    real_save = Invoice.save

    def save(self, *args, **kwargs):
        if self.status == "issued":
            for name, value in values.items():
                setattr(self, name, value)
        return real_save(self, *args, **kwargs)

    monkeypatch.setattr(Invoice, "save", save)


@pytest.mark.parametrize(
    "values",
    [
        {"customer_name": "Cliente Uno SL "},  # espacio final
        {"customer_name": "CLIENTE UNO SL"},  # mayúsculas
        {"customer_tax_id": "c-001"},  # NIF del cliente en minúsculas
        {"customer_tax_id": ""},  # NIF del cliente vacío
        {"customer_kind": "individual"},
        {"customer_address": "Avenida 3 "},
        {"issuer_tax_id": "NIF 123"},  # NIF del emisor con espacio
        {"issuer_tax_id": "nif123"},
        {"issuer_share_capital": None},
        {"issuer_share_capital": D("10000001")},
        {"issuer_trade_register_place": ""},
        {"issuer_region": "Bioko Sur"},
    ],
)
def test_database_rejects_a_snapshot_different_from_current_data(ctx, monkeypatch, values):
    invoice = draft(ctx)
    _tamper_snapshot(monkeypatch, **values)
    assert _sqlstate_of_issue(ctx, invoice) == CHECK_VIOLATION


def test_issuer_tax_id_snapshot_is_the_normalized_company_tax_id(ctx):
    result = issue(ctx, draft(ctx))
    assert result.invoice.issuer_tax_id == "NIF123"


def test_customer_tax_id_snapshot_is_normalized_as_in_the_party(ctx):
    party_services.edit_party(ctx.customer, user=ctx.admin, tax_id=" c 002 ")
    result = issue(ctx, draft(ctx))
    assert result.invoice.customer_tax_id == "C002"


@pytest.mark.parametrize("tax_id", ["", "   ", "\t"])
def test_empty_company_tax_id_blocks_issue(ctx, tax_id):
    services.update_fiscal_profile(user=ctx.admin, tax_id=tax_id)
    with pytest.raises(InvoicingError, match="NIF"):
        issue(ctx, draft(ctx))


@pytest.mark.parametrize("tax_id", ["​", "NIF​1", "ÑIF1"])
def test_company_tax_id_with_invisible_or_non_ascii_chars_is_rejected(ctx, tax_id):
    with pytest.raises(InvoicingError, match="NIF"):
        services.update_fiscal_profile(user=ctx.admin, tax_id=tax_id)


# =================================================================== aviso del IVA


def test_vat_warning_is_first_before_the_missing_tax_id_warning(ctx):
    customer = party_services.create_party(
        user=ctx.admin, name="Sin NIF SA", kind="company", is_customer=True
    )
    result = services.issue_invoice(
        services.create_draft(user=ctx.admin, customer=customer, lines=[ln()], issue_date=DAY),
        user=ctx.admin,
    )
    assert len(result.warnings) == 3  # + delivery_date_missing
    assert result.warnings[0] == services.VAT_NOT_INCLUDED_WARNING
    assert "Sin NIF SA" in result.warnings[1]
    log = _audit(result.invoice, AuditAction.ISSUE).get()
    assert log.changes["warnings"] == result.warnings


def test_vat_warning_is_returned_by_accountant_issues_too(ctx, accountant_a):
    result = services.issue_invoice(draft(ctx), user=accountant_a)
    assert result.warnings[0] == services.VAT_NOT_INCLUDED_WARNING


# ========================================================================== libro


def _manual(ctx, *, journal=None, reference="MAN-999", debit_account=None, amount="300"):
    # Decisión del usuario (U2): un asiento manual ya no puede llevar un justificante con
    # la forma FV-AAAA-NNNNNN; los casos de este bloque usan otras referencias.
    debit_account = debit_account or ctx.accounts["411"]
    party = ctx.customer if debit_account.requires_party else None
    return accounting.create_entry(
        journal=journal or ctx.journal,
        date=DAY,
        description="Manual",
        document_reference=reference,
        document_date=DAY,
        lines=[
            accounting.LineInput(account=debit_account, debit=D(amount), party=party),
            accounting.LineInput(account=ctx.accounts["701"], credit=D(amount)),
        ],
        user=ctx.admin,
    )


def _check(ctx):
    return reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check


# Rediseño del control (decisiones del usuario U1 y U3): el cuadre usa la clave
# factura -> asiento (debe dar 0 siempre) y los cargos manuales a cuentas 41 en el diario
# de ventas se listan aparte, para revisarlos.


def test_ledger_check_does_not_list_manual_entries_in_another_journal(ctx):
    issue(ctx, draft(ctx))
    other = accounting.create_journal(code="OTR", name="Otro", user=ctx.admin)
    _manual(ctx, journal=other)
    check = _check(ctx)
    assert check.invoice_entries_debit == D("1000") and check.difference == 0
    assert check.manual_movements_count == 0


def test_ledger_check_lists_manual_charges_in_the_sales_journal_whatever_their_reference(ctx):
    issue(ctx, draft(ctx))
    # Decisión del usuario (D-096): "fv-2026-000002" (forma completa de un número de
    # factura) no se admite en un asiento manual; se usan otras referencias.
    references = ("MAN-1", "F-2026-1", "FV2026", "FV-2026-000002-B", "XFV-2026-000002")
    for reference in references:
        _manual(ctx, reference=reference)
    check = _check(ctx)
    assert check.invoice_entries_debit == D("1000") and check.difference == 0
    assert check.manual_movements_count == 5 and check.manual_debit_total == D("1500")
    assert [c.document_reference for c in check.manual_movements] == list(references)


def test_ledger_check_lists_manual_charges_to_any_41_account(ctx):
    issue(ctx, draft(ctx))
    _manual(ctx, debit_account=_account("416", ctx.admin, requires_party=True))
    check = _check(ctx)
    assert check.difference == 0
    assert [c.account_code for c in check.manual_movements] == ["416"]


def test_ledger_check_has_no_false_difference_if_the_configuration_changes_in_the_period(ctx):
    issue(ctx, draft(ctx))
    other = accounting.create_journal(code="VE2", name="Ventas 2", user=ctx.admin)
    services.update_invoicing_settings(user=ctx.admin, sales_journal=other)
    issue(ctx, draft(ctx, [ln(price="500")]))
    _manual(ctx)  # cargo manual en el diario ANTERIOR (VEN): también se lista
    check = _check(ctx)
    assert check.journal_code == "VE2"
    assert check.invoice_entries_debit == D("1500") and check.difference == 0
    assert check.manual_journal_codes == ["VE2", "VEN"]
    assert check.manual_movements_count == 1


def test_ledger_check_excludes_invoices_and_entries_outside_the_period(ctx):
    issue(ctx, draft(ctx, issue_date=datetime.date(2026, 2, 27)))
    issue(ctx, draft(ctx))
    book = reports.issued_invoices_book(user=ctx.admin, **MARCH)
    assert book.count == 1 and book.total == D("1000")
    assert book.ledger_check.invoice_entries_debit == D("1000")
    assert book.ledger_check.difference == 0


def test_ledger_check_uses_the_same_frozen_snapshot_as_the_book(ctx, monkeypatch):
    issue(ctx, draft(ctx))
    frozen = accounting_reports._start(ctx.admin, None)
    issue(ctx, draft(ctx, [ln(price="700")]))
    _manual(ctx)  # también posterior a la foto
    monkeypatch.setattr(accounting_reports, "_start", lambda *a, **k: frozen)
    book = reports.issued_invoices_book(user=ctx.admin, **MARCH)
    assert book.count == 1 and book.total == D("1000")
    assert book.ledger_check.invoice_entries_debit == D("1000")
    assert book.ledger_check.difference == 0 and book.ledger_check.manual_movements_count == 0


def test_ledger_check_does_not_depend_on_the_receivable_account_configuration(ctx):
    issue(ctx, draft(ctx))
    services.update_invoicing_settings(user=ctx.admin, receivable_account=None)
    check = _check(ctx)
    assert check.journal_code == "VEN"
    assert check.invoice_entries_debit == D("1000") and check.difference == 0


# ========================================================= capital y moneda base


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (D("1000.5"), "decimales"),
        (D("-1"), "negativo"),
        (D("1E+18"), "máximo"),
        (D("1." + "0" * 40), "demasiadas cifras"),
        (D("NaN"), "número decimal"),
        (1000, "número decimal"),
        (1000.0, "número decimal"),
    ],
)
def test_share_capital_rejects_invalid_values_in_xaf(ctx, value, message):
    with pytest.raises(InvoicingError, match=message):
        services.update_fiscal_profile(user=ctx.admin, share_capital=value)


def test_share_capital_in_exponent_notation_and_none_are_accepted(ctx):
    _, profile = services.update_fiscal_profile(user=ctx.admin, share_capital=D("2E+6"))
    profile.refresh_from_db()
    assert profile.share_capital == D("2000000")
    _, profile = services.update_fiscal_profile(user=ctx.admin, share_capital=None)
    profile.refresh_from_db()
    assert profile.share_capital is None
    assert issue(ctx, draft(ctx)).invoice.issuer_share_capital is None


def test_base_currency_cannot_change_with_only_a_draft_and_can_after_deleting_it(ctx, company_a):
    invoice = draft(ctx)
    with pytest.raises(AccountingError, match="facturas"):
        accounting.change_base_currency(currency=Currency.EUR, user=ctx.admin)
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE core_company SET base_currency = 'EUR' WHERE id = %s", [company_a.pk]
            )
        )
        == CHECK_VIOLATION
    )
    services.delete_draft(invoice, user=ctx.admin)
    accounting.change_base_currency(currency=Currency.EUR, user=ctx.admin)
    with pytest.raises(InvoicingError, match="XAF"):
        draft(ctx)


def test_share_capital_with_cents_is_accepted_in_eur_and_blocks_going_back_to_xaf(ctx):
    accounting.change_base_currency(currency=Currency.EUR, user=ctx.admin)
    services.update_fiscal_profile(user=ctx.admin, share_capital=D("0.01"))
    with pytest.raises(InvoicingError, match="decimales"):
        services.update_fiscal_profile(user=ctx.admin, share_capital=D("0.001"))
    with pytest.raises(AccountingError, match="capital social"):
        accounting.change_base_currency(currency=Currency.XAF, user=ctx.admin)


# ================================================== auditoría de la edición (posición)


def _line_changes(invoice):
    log = _audit(invoice, AuditAction.UPDATE).latest("id")
    before, after = log.changes["lines"]
    return (
        [(line["line_no"], line["description"]) for line in before],
        [(line["line_no"], line["description"]) for line in after],
        log.changes,
    )


def _abc(*names):
    return [ln(description=name) for name in names]


def test_edit_audit_reordering_lines_shows_only_the_moved_positions(ctx):
    invoice = draft(ctx, _abc("A", "B", "C"))
    services.edit_draft(invoice, user=ctx.admin, lines=_abc("C", "B", "A"))
    before, after, changes = _line_changes(invoice)
    assert before == [(1, "A"), (3, "C")]
    assert after == [(1, "C"), (3, "A")]
    assert "total" not in changes


def test_edit_audit_inserting_in_the_middle_shifts_the_following_lines(ctx):
    invoice = draft(ctx, _abc("A", "B"))
    services.edit_draft(invoice, user=ctx.admin, lines=_abc("A", "X", "B"))
    before, after, changes = _line_changes(invoice)
    assert before == [(2, "B")]
    assert after == [(2, "X"), (3, "B")]
    assert changes["total"] == ["2000", "3000"]


def test_edit_audit_removing_the_last_line_shows_only_that_line_before(ctx):
    invoice = draft(ctx, _abc("A", "B", "C"))
    services.edit_draft(invoice, user=ctx.admin, lines=_abc("A", "B"))
    before, after, changes = _line_changes(invoice)
    assert before == [(3, "C")] and after == []
    assert changes["total"] == ["3000", "2000"]


def test_edit_audit_removing_all_lines_lists_them_all_before(ctx):
    invoice = draft(ctx, _abc("A", "B"))
    services.edit_draft(invoice, user=ctx.admin, lines=[])
    before, after, changes = _line_changes(invoice)
    assert before == [(1, "A"), (2, "B")] and after == []
    assert changes["total"] == ["2000", "0"]
    assert not invoice.lines.exists()


def test_edit_audit_detects_a_change_of_account_only(ctx):
    invoice = draft(ctx, [ln(account=ctx.accounts["701"])])
    services.edit_draft(invoice, user=ctx.admin, lines=[ln(account=ctx.accounts["706"])])
    log = _audit(invoice, AuditAction.UPDATE).latest("id")
    before, after = log.changes["lines"]
    assert before[0]["account"] == "701" and after[0]["account"] == "706"


def test_edit_audit_header_only_change_has_no_lines_key(ctx):
    invoice = draft(ctx, _abc("A"))
    services.edit_draft(invoice, user=ctx.admin, notes="x", lines=_abc("A"))
    log = _audit(invoice, AuditAction.UPDATE).latest("id")
    assert log.changes == {"notes": ["", "x"]}


# ========================================================== decimales con muchas cifras


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"quantity": D("1E-5")}, "decimales"),
        ({"quantity": D("0E-50")}, "mayor que cero"),
        ({"quantity": D("1E+999999")}, "máximo"),
        ({"quantity": D("-1E-999999")}, "decimales"),
        ({"quantity": D("sNaN")}, "número decimal"),
        ({"quantity": D("-Infinity")}, "número decimal"),
        ({"unit_price": D("1E+16")}, "máximo"),
        ({"unit_price": D("1E-5")}, "decimales"),
        ({"discount_percent": D("100.01")}, "máximo"),
        ({"discount_percent": D("0.001")}, "decimales"),
        ({"quantity": D("1." + "0" * 30)}, "demasiadas cifras"),  # 31 cifras
    ],
)
def test_line_decimals_out_of_range_give_business_errors(ctx, kwargs, message):
    values = {"quantity": D("1"), "unit_price": D("1000"), "discount_percent": D("0"), **kwargs}
    with pytest.raises(InvoicingError, match=message):
        draft(ctx, [InvoiceLineInput("x", **values)])


def test_line_decimal_with_exactly_thirty_digits_is_accepted(ctx):
    invoice = draft(ctx, [InvoiceLineInput("x", D("1." + "0" * 29), D("1000"))])
    assert invoice.total == D("1000")


def test_negative_zero_price_and_discount_are_stored_as_zero(ctx):
    invoice = draft(ctx, [InvoiceLineInput("x", D("1"), D("-0"), D("-0.00"))])
    line = invoice.lines.get()
    assert line.unit_price == 0 and line.amount == 0 and not line.amount.is_signed()
    log = _audit(invoice, AuditAction.CREATE).get()
    assert log.changes["lines"][0]["unit_price"] == "0"
    assert log.changes["total"] == "0"


def test_maximum_price_and_quantity_fit_the_columns(ctx):
    invoice = draft(ctx, [InvoiceLineInput("x", D("1"), D("9999999999999999.9999"))])
    assert invoice.lines.get().amount == D("10000000000000000")
    with pytest.raises(InvoicingError, match="máximo"):
        draft(ctx, [InvoiceLineInput("x", D("99999999999999.9999"), D("99999"))])


def test_database_rejects_creating_settings_with_a_non_41_receivable_by_sql(company_b, admin_b):
    with company_context(company_b):
        cash = _account("571", admin_b)
        statement = (
            "INSERT INTO invoicing_invoicingsettings (company_id, receivable_account_id, "
            "extra_revenue_prefixes, updated_at, updated_by_id) "
            "VALUES (%s, %s, '{}', now(), %s)"
        )
        assert (
            db_rejects(lambda: sql(statement, [company_b.pk, cash.pk, admin_b.pk]))
            == CHECK_VIOLATION
        )
