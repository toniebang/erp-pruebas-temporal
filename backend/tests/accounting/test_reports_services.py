"""Informes de la función 3 (servicios): libro diario general, centralización mensual,
libro mayor y balance de comprobación.

Datos: ``report_data.build_books`` (tabla en su docstring). Periodo de referencia
2026-01-01 .. 2026-03-31.
"""

import datetime
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounting import reports, services
from apps.accounting.models import Account, JournalEntryLine
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import NoActiveCompanyError, company_context

from .helpers import line, post
from .report_data import (
    CHART,
    DATE_FROM,
    DATE_TO,
    EXPECTED_LEAVES,
    EXPECTED_TOTALS,
    build_books,
    make_chart,
)

pytestmark = pytest.mark.django_db

D = Decimal
PERIOD = {"date_from": DATE_FROM, "date_to": DATE_TO}
COLUMNS = (
    "opening_debit",
    "opening_credit",
    "period_debit",
    "period_credit",
    "closing_debit",
    "closing_credit",
)


@pytest.fixture
def books(company_a, admin_a):
    return build_books(company_a, admin_a)


def _cols(amounts) -> tuple[str, ...]:
    return tuple(str(getattr(amounts, c)) for c in COLUMNS)


def _money(*values) -> tuple[str, ...]:
    return tuple(f"{D(v):.2f}" for v in values)


def _rows(report):
    return {row.code: row for row in report.rows}


# --------------------------------------------------------------------------- comunes


def test_reports_require_active_company(admin_a):
    with pytest.raises(NoActiveCompanyError):
        reports.trial_balance(user=admin_a)


def test_reports_require_membership(company_a, admin_b):
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        reports.general_journal(user=admin_b)


def test_reports_require_user(company_a):
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        reports.trial_balance(user=None)


@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER])
def test_all_roles_can_read_every_report(books, company_a, user_with_role, admin_a, role):
    user = admin_a if role == Role.ADMIN else user_with_role(role)
    with company_context(company_a):
        reports.general_journal(user=user, **PERIOD)
        reports.monthly_centralization(user=user, **PERIOD)
        reports.general_ledger(user=user, account_code="571", **PERIOD)
        reports.trial_balance(user=user, **PERIOD)


def test_inactive_membership_cannot_read(books, company_a, user_with_role):
    user = user_with_role(Role.VIEWER)
    Membership.objects.filter(user=user).update(is_active=False)
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        reports.trial_balance(user=user)


def test_default_period_is_current_year_until_today(company_a, admin_a):
    with company_context(company_a):
        today = services.today()
        report = reports.trial_balance(user=admin_a)
    assert report.period == reports.Period(today.replace(month=1, day=1), today)


def test_default_date_from_is_january_first_of_date_to_year(company_a, admin_a):
    with company_context(company_a):
        report = reports.general_journal(user=admin_a, date_to=datetime.date(2025, 6, 30))
    assert report.period.date_from == datetime.date(2025, 1, 1)


def test_date_from_after_date_to_is_rejected(company_a, admin_a):
    with company_context(company_a), pytest.raises(reports.ReportError, match="posterior"):
        reports.trial_balance(
            user=admin_a,
            date_from=datetime.date(2026, 2, 1),
            date_to=datetime.date(2026, 1, 31),
        )


def test_same_day_period_is_valid(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.general_journal(user=admin_a, date_from=DATE_TO, date_to=DATE_TO)
    assert [e.id for e in report.entries] == [books["entries"]["E6"].pk]


def test_reports_leave_no_audit_records(books, company_a, admin_a):
    with company_context(company_a):
        before = AuditLog.objects.count()
        reports.general_journal(user=admin_a, **PERIOD)
        reports.monthly_centralization(user=admin_a, **PERIOD)
        reports.general_ledger(user=admin_a, account_code="6", **PERIOD)
        reports.trial_balance(user=admin_a, **PERIOD)
        assert AuditLog.objects.count() == before


# --------------------------------------------------------------- empresa sin datos


def test_empty_company_reports(company_a, admin_a):
    with company_context(company_a):
        journal = reports.general_journal(user=admin_a, **PERIOD)
        central = reports.monthly_centralization(user=admin_a, **PERIOD)
        balance = reports.trial_balance(user=admin_a, **PERIOD)
        full = reports.trial_balance(user=admin_a, include_zero=True, **PERIOD)
    assert journal.entries == [] and journal.page.count == 0 and journal.page.num_pages == 1
    assert (journal.totals.debit, journal.totals.credit) == (D("0.00"), D("0.00"))
    assert central.months == [] and central.journals == []
    assert central.totals == reports.DebitCredit(D("0.00"), D("0.00"))
    assert balance.rows == [] and full.rows == []
    assert _cols(balance.totals) == _money(0, 0, 0, 0, 0, 0)


def test_empty_ledger(company_a, admin_a):
    with company_context(company_a):
        make_chart(admin_a, [("571", "Caja")])
        report = reports.general_ledger(user=admin_a, account_code="571", **PERIOD)
    assert report.lines == [] and report.page.count == 0
    assert report.opening_balance == report.closing_balance == D("0.00")


# --------------------------------------------------------------------------- libro diario


def test_general_journal_orders_by_date_then_registration(books, company_a, admin_a):
    e = books["entries"]
    with company_context(company_a):
        report = reports.general_journal(user=admin_a, **PERIOD)
    expected = [e[k].pk for k in ("E2", "E3", "E4", "E5", "E8", "E9", "E6")]
    assert [x.id for x in report.entries] == expected
    assert report.page.count == 7


def test_general_journal_orders_by_registration_number(books, company_a, admin_a):
    e = books["entries"]
    with company_context(company_a):
        report = reports.general_journal(user=admin_a, order="registration", **PERIOD)
    expected = [e[k].pk for k in ("E2", "E3", "E4", "E6", "E8", "E9", "E5")]
    assert [x.id for x in report.entries] == expected
    numbers = [x.registration_number for x in report.entries]
    assert numbers == sorted(numbers)


def test_general_journal_rejects_unknown_order(company_a, admin_a):
    with company_context(company_a), pytest.raises(reports.ReportError):
        reports.general_journal(user=admin_a, order="journal")


def test_general_journal_includes_bounds_and_excludes_outside(books, company_a, admin_a):
    e = books["entries"]
    with company_context(company_a):
        ids = {x.id for x in reports.general_journal(user=admin_a, **PERIOD).entries}
    assert e["E2"].pk in ids  # justo en date_from
    assert e["E6"].pk in ids  # justo en date_to
    assert e["E1"].pk not in ids and e["E7"].pk not in ids


def test_general_journal_entry_content(books, company_a, admin_a):
    e = books["entries"]
    with company_context(company_a):
        report = reports.general_journal(user=admin_a, **PERIOD)
    by_id = {x.id: x for x in report.entries}
    bank = by_id[e["E4"].pk]  # diario desactivado: aparece
    assert bank.journal_code == "BAN"
    assert bank.number == "BAN-2026-000001"
    assert bank.document_reference == "FAC-2026-0001"
    assert [(ln.line_no, ln.account_code, ln.debit, ln.credit) for ln in bank.lines] == [
        (1, "571", D("2000.00"), D("0.00")),
        (2, "521", D("0.00"), D("2000.00")),
    ]
    assert bank.lines[0].account_name == "Caja sede"
    reversal = by_id[e["E5"].pk]
    assert reversal.reversal_of_id == e["E3"].pk
    assert reversal.reversal_of_number == "OD-2026-000001"
    assert by_id[e["E3"].pk].reversal_of_number is None


def test_general_journal_totals_cover_whole_period_not_page(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.general_journal(user=admin_a, page_size=2, **PERIOD)
    assert len(report.entries) == 2
    # Netos: los storno E5 (−300) y E9 (−400) restan en su columna (0021).
    assert report.totals == reports.DebitCredit(D("7700.00"), D("7700.00"))


def test_general_journal_pagination_boundaries(books, company_a, admin_a):
    with company_context(company_a):
        pages = [
            reports.general_journal(user=admin_a, page=p, page_size=3, **PERIOD) for p in (1, 2, 3)
        ]
        with pytest.raises(reports.PageNotFoundError):
            reports.general_journal(user=admin_a, page=4, page_size=3, **PERIOD)
        exact = reports.general_journal(user=admin_a, page_size=7, **PERIOD)
        with pytest.raises(reports.PageNotFoundError):
            reports.general_journal(user=admin_a, page=2, page_size=7, **PERIOD)
        full = reports.general_journal(user=admin_a, page_size=100, **PERIOD)
    assert [len(p.entries) for p in pages] == [3, 3, 1]
    assert {p.page.num_pages for p in pages} == {3}
    assert [x.id for p in pages for x in p.entries] == [x.id for x in full.entries]
    assert exact.page.num_pages == 1 and len(exact.entries) == 7


@pytest.mark.parametrize("kwargs", [{"page": 0}, {"page_size": 0}, {"page_size": 101}])
def test_general_journal_rejects_bad_page_arguments(company_a, admin_a, kwargs):
    with company_context(company_a), pytest.raises(reports.ReportError):
        reports.general_journal(user=admin_a, **kwargs)


# --------------------------------------------------------------- centralización mensual


def test_monthly_centralization(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.monthly_centralization(user=admin_a, **PERIOD)

    def month(m):
        return [
            (j.journal_code, j.journal_is_active, str(j.debit), str(j.credit)) for j in m.journals
        ]

    assert [(m.year, m.month) for m in report.months] == [(2026, 1), (2026, 2), (2026, 3)]
    jan, feb, mar = report.months
    assert month(jan) == [("OD", True, "300.00", "300.00"), ("VEN", True, "5000.00", "5000.00")]
    # Febrero: el storno E5 de OD suma −300 en cada columna. Marzo: 700 + 400 − 400.
    assert month(feb) == [
        ("BAN", False, "2000.00", "2000.00"),
        ("OD", True, "-300.00", "-300.00"),
    ]
    assert month(mar) == [("OD", True, "700.00", "700.00")]
    assert jan.totals == reports.DebitCredit(D("5300.00"), D("5300.00"))
    assert [(j.journal_code, str(j.debit)) for j in report.journals] == [
        ("BAN", "2000.00"),
        ("OD", "700.00"),
        ("VEN", "5000.00"),
    ]
    assert report.totals == reports.DebitCredit(D("7700.00"), D("7700.00"))


def test_centralization_total_equals_sum_of_lines(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.monthly_centralization(
            user=admin_a, date_from=datetime.date(2025, 1, 1), date_to=datetime.date(2026, 12, 1)
        )
        expected = JournalEntryLine.objects.aggregate(d=Sum("debit"))["d"]
    assert report.totals.debit == report.totals.credit == expected
    assert [(m.year, m.month) for m in report.months][0] == (2025, 12)


# --------------------------------------------------------------------------- libro mayor


def _ledger_rows(report):
    return [
        (ln.account_code, ln.date.isoformat(), str(ln.debit), str(ln.credit), str(ln.balance))
        for ln in report.lines
    ]


def test_ledger_of_posting_account(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.general_ledger(user=admin_a, account_code="571", **PERIOD)
    assert report.account.code == "571" and report.account.is_leaf
    assert report.opening_balance == D("-1000.00")
    assert _ledger_rows(report) == [
        ("571", "2026-02-10", "2000.00", "0.00", "1000.00"),
        ("571", "2026-03-05", "0.00", "400.00", "600.00"),
        ("571", "2026-03-06", "0.00", "-400.00", "1000.00"),  # storno de E8
        ("571", "2026-03-31", "0.00", "700.00", "300.00"),
    ]
    assert report.totals == reports.DebitCredit(D("2000.00"), D("700.00"))
    assert report.closing_balance == D("300.00")


def test_ledger_line_details(books, company_a, admin_a):
    e = books["entries"]
    with company_context(company_a):
        report = reports.general_ledger(user=admin_a, account_code="571", **PERIOD)
    first = report.lines[0]
    assert first.entry_id == e["E4"].pk
    assert first.entry_number == "BAN-2026-000001"
    assert first.journal_code == "BAN"
    assert first.registration_number == e["E4"].registration_number
    assert first.document_reference == "FAC-2026-0001"
    assert first.entry_description == "Asiento de prueba"
    assert first.line_no == 1


def test_ledger_of_grouping_account_includes_descendants(books, company_a, admin_a):
    with company_context(company_a):
        by_code = {
            code: reports.general_ledger(user=admin_a, account_code=code, **PERIOD)
            for code in ("6", "60", "601")
        }
    expected = [
        ("6012", "2026-01-20", "300.00", "0.00", "1300.00"),
        ("6012", "2026-02-28", "-300.00", "0.00", "1000.00"),  # storno de E3
        ("6013", "2026-03-05", "400.00", "0.00", "1400.00"),
        ("6013", "2026-03-06", "-400.00", "0.00", "1000.00"),  # storno de E8
        ("6011", "2026-03-31", "700.00", "0.00", "1700.00"),
    ]
    for report in by_code.values():
        assert not report.account.is_leaf
        assert report.opening_balance == D("1000.00")
        assert _ledger_rows(report) == expected
        assert report.closing_balance == D("1700.00")


def test_ledger_by_id_equals_by_code(books, company_a, admin_a):
    account = books["accounts"]["521"]
    with company_context(company_a):
        by_id = reports.general_ledger(user=admin_a, account_id=account.pk, **PERIOD)
        by_code = reports.general_ledger(user=admin_a, account_code="521", **PERIOD)
    assert by_id == by_code


def test_ledger_of_deactivated_account(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.general_ledger(user=admin_a, account_code="6013", **PERIOD)
    assert not report.account.is_active
    # 400 del original − 400 del storno, en el Debe; el Haber no se mueve.
    assert report.totals == reports.DebitCredit(D("0.00"), D("0.00"))
    assert report.closing_balance == D("0.00")


def test_ledger_running_balance_is_correct_across_pages(books, company_a, admin_a):
    with company_context(company_a):
        full = reports.general_ledger(user=admin_a, account_code="6", **PERIOD)
        pages = [
            reports.general_ledger(user=admin_a, account_code="6", page=p, page_size=2, **PERIOD)
            for p in (1, 2, 3)
        ]
        with pytest.raises(reports.PageNotFoundError):
            reports.general_ledger(user=admin_a, account_code="6", page=4, page_size=2, **PERIOD)
    assert [len(p.lines) for p in pages] == [2, 2, 1]
    assert [ln for p in pages for ln in p.lines] == full.lines
    for p in pages:  # saldo inicial, totales y final son los del periodo en cada página
        assert (p.opening_balance, p.totals, p.closing_balance) == (
            full.opening_balance,
            full.totals,
            full.closing_balance,
        )


def test_ledger_orders_lines_of_the_same_entry_by_line_number(books, company_a, admin_a):
    acc = books["accounts"]
    with company_context(company_a):
        post(
            admin_a,
            [
                line(acc["6012"], debit="10"),
                line(acc["6011"], debit="20"),
                line(acc["6012"], debit="30"),
                line(acc["571"], credit="60"),
            ],
            date=datetime.date(2026, 3, 31),
        )
        report = reports.general_ledger(user=admin_a, account_code="601", **PERIOD)
    tail = [(ln.line_no, ln.account_code, str(ln.balance)) for ln in report.lines[-3:]]
    assert tail == [(1, "6012", "1710.00"), (2, "6011", "1730.00"), (3, "6012", "1760.00")]


def test_ledger_requires_exactly_one_account_reference(books, company_a, admin_a):
    with company_context(company_a):
        with pytest.raises(reports.ReportError):
            reports.general_ledger(user=admin_a)
        with pytest.raises(reports.ReportError):
            reports.general_ledger(
                user=admin_a, account_id=books["accounts"]["571"].pk, account_code="571"
            )


def test_ledger_of_another_company_account_does_not_exist(
    books, company_a, company_b, admin_a, admin_b
):
    with company_context(company_b):
        other = make_chart(admin_b, [("571", "Caja B"), ("999", "Solo en B")])
    with company_context(company_a):
        with pytest.raises(Account.DoesNotExist):
            reports.general_ledger(user=admin_a, account_id=other["571"].pk)
        with pytest.raises(Account.DoesNotExist):
            reports.general_ledger(user=admin_a, account_code="999")


# ------------------------------------------------------------- balance de comprobación


def test_trial_balance_leaf_rows(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.trial_balance(user=admin_a, **PERIOD)
    rows = _rows(report)
    for code, values in EXPECTED_LEAVES.items():
        assert _cols(rows[code].amounts) == _money(*values), code
    assert _cols(report.totals) == _money(*EXPECTED_TOTALS)


def test_trial_balance_grouping_subtotals_without_double_counting(books, company_a, admin_a):
    with company_context(company_a):
        rows = _rows(reports.trial_balance(user=admin_a, **PERIOD))
    expense = _money("1000", "0", "700", "0", "1700", "0")
    for code in ("6", "60", "601"):
        assert _cols(rows[code].amounts) == expense, code
    assert _cols(rows["5"].amounts) == _money("0", "1000", "7000", "2700", "3300", "0")
    assert _cols(rows["52"].amounts) == _cols(rows["521"].amounts)
    assert _cols(rows["7"].amounts) == _cols(rows["701"].amounts)


def test_trial_balance_row_metadata(books, company_a, admin_a):
    with company_context(company_a):
        rows = _rows(reports.trial_balance(user=admin_a, **PERIOD))
    assert [
        (rows[c].level, rows[c].depth, rows[c].is_leaf) for c in ("6", "60", "601", "6011")
    ] == [
        (1, 1, False),
        (2, 2, False),
        (3, 3, False),
        (4, 4, True),
    ]
    assert not rows["6013"].is_active
    assert rows["6011"].name == "Mercaderías A"


def test_trial_balance_hides_accounts_without_balance_or_movement(books, company_a, admin_a):
    with company_context(company_a):
        default = reports.trial_balance(user=admin_a, **PERIOD)
        full = reports.trial_balance(user=admin_a, include_zero=True, **PERIOD)
    shown = [r.code for r in default.rows]
    assert shown == [
        "5",
        "52",
        "521",
        "57",
        "571",
        "6",
        "60",
        "601",
        "6011",
        "6012",
        "6013",
        "7",
        "70",
        "701",
    ]
    assert [r.code for r in full.rows] == sorted(code for code, _ in CHART)
    assert _cols(_rows(full)["8"].amounts) == _money(0, 0, 0, 0, 0, 0)
    assert full.totals == default.totals


def test_trial_balance_account_with_zero_opening_and_no_movement_is_hidden(
    books, company_a, admin_a
):
    """6013 se movió antes del periodo y quedó a 0: no aparece; 6011 tiene saldo inicial."""
    with company_context(company_a):
        report = reports.trial_balance(
            user=admin_a, date_from=datetime.date(2026, 4, 1), date_to=datetime.date(2026, 4, 30)
        )
    rows = _rows(report)
    assert "6013" not in rows and "6012" not in rows
    assert _cols(rows["6011"].amounts) == _money("1700", "0", "50", "0", "1750", "0")
    assert _cols(rows["701"].amounts) == _money("0", "5000", "0", "0", "0", "5000")


def test_trial_balance_max_level_limits_rows_not_totals(books, company_a, admin_a):
    with company_context(company_a):
        full = reports.trial_balance(user=admin_a, **PERIOD)
        level2 = reports.trial_balance(user=admin_a, max_level=2, **PERIOD)
        level1 = reports.trial_balance(user=admin_a, max_level=1, **PERIOD)
    assert [r.code for r in level2.rows] == ["5", "52", "57", "6", "60", "7", "70"]
    assert [r.code for r in level1.rows] == ["5", "6", "7"]
    assert level1.totals == level2.totals == full.totals
    assert _cols(_rows(level1)["6"].amounts) == _cols(_rows(full)["6"].amounts)


@pytest.mark.parametrize("value", [0, 21, True, "2"])
def test_trial_balance_rejects_bad_max_level(company_a, admin_a, value):
    with company_context(company_a), pytest.raises(reports.ReportError):
        reports.trial_balance(user=admin_a, max_level=value)


def test_trial_balance_rejects_non_boolean_include_zero(company_a, admin_a):
    with company_context(company_a), pytest.raises(reports.ReportError):
        reports.trial_balance(user=admin_a, include_zero=1)


def test_trial_balance_invariants(books, company_a, admin_a):
    with company_context(company_a):
        report = reports.trial_balance(user=admin_a, **PERIOD)
        lines = JournalEntryLine.objects.filter(
            entry__date__gte=DATE_FROM, entry__date__lte=DATE_TO
        ).aggregate(d=Sum("debit"), c=Sum("credit"))
    t = report.totals
    assert t.period_debit == lines["d"] == t.period_credit == lines["c"]
    assert t.opening_debit - t.opening_credit == 0
    assert t.closing_debit - t.closing_credit == 0


def test_grouping_subtotal_sums_each_column_not_the_net(company_a, admin_a):
    """Regla POR VERIFICAR: una clase con una subcuenta deudora y otra acreedora muestra
    importes en las dos columnas de saldo, no el neto del grupo."""
    with company_context(company_a):
        acc = make_chart(
            admin_a,
            [
                ("4", "Terceros"),
                ("40", "Proveedores"),
                ("401", "Prov."),
                ("41", "Clientes"),
                ("411", "Clientes"),
            ],
        )
        post(admin_a, [line(acc["411"], debit="800"), line(acc["401"], credit="800")])
        rows = _rows(reports.trial_balance(user=admin_a, **PERIOD))
    assert _cols(rows["4"].amounts) == _money("0", "0", "800", "800", "800", "800")
    assert _cols(rows["40"].amounts) == _money("0", "0", "0", "800", "0", "800")
    assert _cols(rows["41"].amounts) == _money("0", "0", "800", "0", "800", "0")


def test_reversal_cancels_in_trial_balance(company_a, admin_a):
    with company_context(company_a):
        acc = make_chart(admin_a, [("571", "Caja"), ("601", "Compras")])
        entry = post(admin_a, [line(acc["601"], debit="999"), line(acc["571"], credit="999")])
        services.reverse_entry(entry, date=entry.date, user=admin_a, document_reference="CORR-1")
        rows = _rows(reports.trial_balance(user=admin_a, **PERIOD))
    # Storno (0021): el negativo resta en la misma columna, el movimiento neto es 0, pero
    # la cuenta sigue en el balance porque tiene líneas en el periodo.
    assert _cols(rows["601"].amounts) == _money("0", "0", "0", "0", "0", "0")


# --------------------------------------------------------------------------- aislamiento


def test_company_b_data_never_appears_in_company_a(books, company_a, company_b, admin_a, admin_b):
    """Misma cuenta (mismo código) y asientos en las dos empresas: los informes de A son
    idénticos con o sin los datos de B."""
    with company_context(company_a):
        before = (
            reports.general_journal(user=admin_a, **PERIOD),
            reports.monthly_centralization(user=admin_a, **PERIOD),
            reports.general_ledger(user=admin_a, account_code="571", **PERIOD),
            reports.trial_balance(user=admin_a, include_zero=True, **PERIOD),
        )
    with company_context(company_b):
        acc = make_chart(admin_b, [("5", "Fin."), ("571", "Caja B"), ("601", "Compras B")])
        for _ in range(3):
            post(
                admin_b,
                [line(acc["571"], debit="123457"), line(acc["601"], credit="123457")],
                date=datetime.date(2026, 2, 1),
            )
    with company_context(company_a):
        after = (
            reports.general_journal(user=admin_a, **PERIOD),
            reports.monthly_centralization(user=admin_a, **PERIOD),
            reports.general_ledger(user=admin_a, account_code="571", **PERIOD),
            reports.trial_balance(user=admin_a, include_zero=True, **PERIOD),
        )
    assert after == before
    with company_context(company_b):
        b_balance = reports.trial_balance(user=admin_b, **PERIOD)
    assert {r.code for r in b_balance.rows} == {"5", "571", "601"}
    assert b_balance.totals.period_debit == D("370371.00")


# --------------------------------------------------------------------- exactitud decimal


def test_many_small_amounts_sum_exactly(company_eur, ledger_eur, admin_a):
    """499 líneas de 0,10 EUR: con float la suma no daría 49,90 exacto."""
    assert sum([0.1] * 499) != 49.9  # el problema que se evita
    with company_context(company_eur):
        lines = [line(ledger_eur["601"], debit="0.10") for _ in range(499)]
        lines.append(line(ledger_eur["571"], credit="49.90"))
        post(admin_a, lines)
        balance = reports.trial_balance(user=admin_a, **PERIOD)
        ledger = reports.general_ledger(user=admin_a, account_code="601", page_size=500, **PERIOD)
    rows = _rows(balance)
    assert rows["601"].amounts.period_debit == D("49.90")
    assert balance.totals.period_debit == balance.totals.period_credit == D("49.90")
    assert ledger.closing_balance == D("49.90")
    assert ledger.lines[-1].balance == D("49.90")
    assert ledger.lines[0].balance == D("0.10")


def test_huge_amounts_sum_exactly_beyond_column_precision(company_eur, ledger_eur, admin_a):
    """Tres asientos de 900.000.000.000.000.000,99: el total (≈ 2,7·10^18) no cabe en
    NUMERIC(20, 2) ni en un float sin perder los céntimos."""
    amount = "900000000000000000.99"
    with company_context(company_eur):
        for _ in range(3):
            post(
                admin_a,
                [line(ledger_eur["601"], debit=amount), line(ledger_eur["571"], credit=amount)],
            )
        balance = reports.trial_balance(user=admin_a, **PERIOD)
        journal = reports.general_journal(user=admin_a, **PERIOD)
        central = reports.monthly_centralization(user=admin_a, **PERIOD)
        ledger = reports.general_ledger(user=admin_a, account_code="571", **PERIOD)
    expected = D("2700000000000000002.97")
    assert float(expected) == float(expected + D("0.01"))  # float no los distingue
    assert balance.totals.period_debit == balance.totals.closing_credit == expected
    assert journal.totals.debit == central.totals.credit == expected
    assert ledger.closing_balance == -expected
