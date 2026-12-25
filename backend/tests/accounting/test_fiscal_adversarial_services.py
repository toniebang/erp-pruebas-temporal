"""Función 4a, pruebas adversarias de los servicios: límites de fechas, el primer
ejercicio largo y sus dos series de numeración (POR VERIFICAR), objetos obsoletos,
informes sobre periodos bloqueados o cerrados y la regla nueva "solo se cierra un
periodo ya terminado". Complementan test_fiscal_services.py sin repetirlo.
"""

import datetime

import pytest

from apps.accounting import reports, services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditLog, Membership
from apps.core.tenancy import company_context

from .helpers import malabo_today, reverse_entry, simple_entry

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

d = datetime.date


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


def fy(user, start, end=None):
    return services.create_fiscal_year(start_date=start, end_date=end, user=user)


def period_of(date):
    return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


def post_on(user, ledger, date, amount="1000"):
    return simple_entry(user, ledger["601"], ledger["571"], amount=amount, date=date)


def period_audit_count():
    return AuditLog.objects.filter(object_type="accounting.AccountingPeriod").count()


# --------------------------------------------------------------------------- límites


def test_one_day_first_year_on_december_31_then_next_year(ctx_a, admin_a):
    """Primer ejercicio de un solo día (31-dic): un periodo; el siguiente empieza el
    1-ene y la numeración cambia de serie con el año natural."""
    first = fy(admin_a, d(2023, 12, 31))
    assert (first.start_date, first.end_date) == (d(2023, 12, 31), d(2023, 12, 31))
    assert list(
        AccountingPeriod.objects.filter(fiscal_year=first).values_list("start_date", "end_date")
    ) == [(d(2023, 12, 31), d(2023, 12, 31))]
    with pytest.raises(AccountingError, match="fecha 2023-12-30: ningún ejercicio"):
        post_on(admin_a, ctx_a, d(2023, 12, 30))
    december = post_on(admin_a, ctx_a, d(2023, 12, 31))
    with pytest.raises(AccountingError, match="fecha 2024-01-01: ningún ejercicio"):
        post_on(admin_a, ctx_a, d(2024, 1, 1))
    fy(admin_a, d(2024, 1, 1))
    january = post_on(admin_a, ctx_a, d(2024, 1, 1))
    assert (december.number, january.number) == ("OD-2023-000001", "OD-2024-000001")


def test_long_first_year_from_december_31_has_a_one_day_first_period(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 12, 31), d(2024, 12, 31))
    periods = list(
        AccountingPeriod.objects.filter(fiscal_year=year)
        .order_by("start_date")
        .values_list("start_date", "end_date")
    )
    assert len(periods) == 13
    assert periods[:2] == [(d(2023, 12, 31), d(2023, 12, 31)), (d(2024, 1, 1), d(2024, 1, 31))]


@pytest.mark.parametrize(
    ("start", "periods", "first_period"),
    [
        (d(2023, 1, 31), 12, (d(2023, 1, 31), d(2023, 1, 31))),
        (d(2023, 3, 31), 10, (d(2023, 3, 31), d(2023, 3, 31))),
        (d(2023, 6, 30), 7, (d(2023, 6, 30), d(2023, 6, 30))),
        (d(2023, 2, 28), 11, (d(2023, 2, 28), d(2023, 2, 28))),
    ],
)
def test_first_year_starting_on_the_last_day_of_a_month(
    ctx_a, admin_a, start, periods, first_period
):
    year = fy(admin_a, start)
    rows = list(
        AccountingPeriod.objects.filter(fiscal_year=year)
        .order_by("start_date")
        .values_list("start_date", "end_date")
    )
    assert (len(rows), rows[0]) == (periods, first_period)
    assert rows[1][0] == first_period[1] + datetime.timedelta(days=1)


def test_long_first_year_starting_on_august_31(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 8, 31), d(2024, 12, 31))
    assert AccountingPeriod.objects.filter(fiscal_year=year).count() == 17


def test_june_30_cannot_be_long_but_july_1_can(ctx_a, admin_a):
    """Límite del semestre: el 30-jun es primer semestre; el 1-jul, segundo."""
    with pytest.raises(AccountingError, match="primer semestre"):
        fy(admin_a, d(2023, 6, 30), d(2024, 12, 31))
    assert FiscalYear.objects.count() == 0
    assert fy(admin_a, d(2023, 7, 1), d(2024, 12, 31)).end_date == d(2024, 12, 31)


@pytest.mark.parametrize("year", [1800, 1900])
def test_non_leap_century_february_ends_on_the_28th(ctx_a, admin_a, year):
    """1800 y 1900 no son bisiestos (regla gregoriana de los siglos)."""
    fy(admin_a, d(year, 1, 1))
    assert period_of(d(year, 2, 1)).end_date == d(year, 2, 28)


def test_leap_day_inside_a_long_first_year(ctx_a, admin_a):
    fy(admin_a, d(2023, 7, 1), d(2024, 12, 31))
    assert period_of(d(2024, 2, 1)).end_date == d(2024, 2, 29)
    assert post_on(admin_a, ctx_a, d(2024, 2, 29)).number == "OD-2024-000001"


def test_end_date_before_start_or_equal_to_start_in_the_first_half(ctx_a, admin_a):
    for start, end in [(d(2023, 9, 1), d(2023, 8, 31)), (d(2023, 3, 1), d(2023, 3, 1))]:
        with pytest.raises(AccountingError, match="debe terminar el"):
            fy(admin_a, start, end)
    assert FiscalYear.objects.count() == 0


def test_explicit_end_date_for_a_later_year_must_be_its_december_31(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="debe empezar el 2024-01-01"):
        fy(admin_a, d(2024, 1, 2), d(2024, 12, 31))
    assert fy(admin_a, d(2024, 1, 1), d(2024, 12, 31)).end_date == d(2024, 12, 31)


def test_the_cap_applies_to_later_years_too(ctx_a, admin_a):
    """Con ejercicios hasta el año siguiente, el de dentro de dos años se rechaza aunque
    sea contiguo."""
    today = malabo_today()
    fy(admin_a, d(today.year, 1, 1))
    fy(admin_a, d(today.year + 1, 1, 1))
    with pytest.raises(AccountingError, match="como mucho, el del año siguiente"):
        fy(admin_a, d(today.year + 2, 1, 1))
    assert FiscalYear.objects.count() == 2


# --------------------------------------------------------------------- primer ejercicio largo


def test_long_first_year_numbering_reversal_and_registration(ctx_a, admin_a):
    """Ejercicio largo 2023-07..2024-12: la serie del diario se reinicia el 1-ene (año
    natural, POR VERIFICAR si debe ir por ejercicio); el número de registro sigue. Una
    reversión de un asiento de 2023 fechada en 2024 toma la serie de 2024."""
    fy(admin_a, d(2023, 7, 1), d(2024, 12, 31))
    a = post_on(admin_a, ctx_a, d(2023, 7, 1))
    b = post_on(admin_a, ctx_a, d(2023, 12, 31))
    c = post_on(admin_a, ctx_a, d(2024, 1, 1))
    reversal = reverse_entry(a, date=d(2024, 12, 31), user=admin_a)
    assert [e.number for e in (a, b, c, reversal)] == [
        "OD-2023-000001",
        "OD-2023-000002",
        "OD-2024-000001",
        "OD-2024-000002",
    ]
    assert [e.registration_number for e in (a, b, c, reversal)] == [1, 2, 3, 4]
    assert FiscalYear.objects.count() == 1


def test_closing_a_long_first_year_crosses_the_calendar_year_in_order(ctx_a, admin_a):
    fy(admin_a, d(2023, 7, 1), d(2024, 12, 31))
    for month in range(7, 13):
        services.close_period(period_of(d(2023, month, 1)), user=admin_a)
    with pytest.raises(AccountingError, match="del 2024-01-01 al 2024-01-31"):
        services.close_period(period_of(d(2024, 2, 1)), user=admin_a)
    services.close_period(period_of(d(2024, 1, 1)), user=admin_a)
    assert AccountingPeriod.objects.filter(status=PeriodStatus.CLOSED).count() == 7


# ----------------------------------------------------------------------- objetos obsoletos


def test_stale_period_object_cannot_reopen_a_closed_period(ctx_a, admin_a):
    """El servicio relee el periodo bloqueado: un objeto en memoria con estado 'open' no
    sirve para saltarse el cierre."""
    fy(admin_a, d(2023, 1, 1))
    stale = period_of(d(2023, 1, 1))
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    assert stale.status == PeriodStatus.OPEN
    for change in (services.lock_period, services.unlock_period):
        with pytest.raises(AccountingError, match="cierre es definitivo"):
            change(stale, user=admin_a)
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.CLOSED


def test_stale_locked_object_still_locks_a_period_that_was_unlocked(ctx_a, admin_a):
    """El "ya tiene el estado" se decide con el estado releído, no con el del objeto."""
    fy(admin_a, d(2023, 1, 1))
    locked = services.lock_period(period_of(d(2023, 3, 1)), user=admin_a)
    services.unlock_period(period_of(d(2023, 3, 1)), user=admin_a)
    assert locked.status == PeriodStatus.LOCKED  # obsoleto
    before = period_audit_count()
    assert services.lock_period(locked, user=admin_a).status == PeriodStatus.LOCKED
    assert period_of(d(2023, 3, 1)).status == PeriodStatus.LOCKED
    assert period_audit_count() == before + 1


def test_tampered_company_id_on_a_period_of_another_company_changes_nothing(
    company_a, company_b, admin_a, admin_b, ledger_a
):
    """Un objeto de B con company_id cambiado en memoria a A: la RLS lo oculta; nada
    cambia en B."""
    with company_context(company_b):
        fy(admin_b, d(2023, 1, 1))
        b_january = period_of(d(2023, 1, 1))
    b_january.company_id = company_a.pk
    with company_context(company_a):
        fy(admin_a, d(2023, 1, 1))
        with pytest.raises((AccountingError, AccountingPeriod.DoesNotExist)):
            services.lock_period(b_january, user=admin_a)
    with company_context(company_b):
        assert period_of(d(2023, 1, 1)).status == PeriodStatus.OPEN


@pytest.mark.parametrize("bad", [None, "1", 1])
def test_change_status_rejects_objects_that_are_not_periods(ctx_a, admin_a, bad):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="no existe en esta empresa"):
        services.lock_period(bad, user=admin_a)


def test_fiscal_year_object_is_not_accepted_as_a_period(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="no existe en esta empresa"):
        services.lock_period(year, user=admin_a)
    assert not AccountingPeriod.objects.exclude(status=PeriodStatus.OPEN).exists()


@pytest.mark.parametrize("status", ["CLOSED", " closed", "closed ", "", None, "cerrado"])
def test_status_values_are_exact(ctx_a, admin_a, status):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="Estado de periodo no válido"):
        services.change_period_status(period_of(d(2023, 1, 1)), status=status, user=admin_a)


# --------------------------------------------------------------------------- roles


def test_admin_with_inactive_membership_cannot_change_periods_or_create_years(
    ctx_a, admin_a, company_a
):
    fy(admin_a, d(2023, 1, 1))
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    with pytest.raises(NotAuthorizedError):
        services.lock_period(period_of(d(2023, 1, 1)), user=admin_a)
    with pytest.raises(NotAuthorizedError):
        fy(admin_a, d(2024, 1, 1))
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.OPEN


def test_role_is_checked_before_anything_else_on_a_closed_period(ctx_a, admin_a, user_with_role):
    """Un contador recibe NotAuthorized también al pedir el estado que ya tiene (no-op):
    no se le revela nada ni se le permite la acción."""
    fy(admin_a, d(2023, 1, 1))
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    accountant = user_with_role("accountant")
    with pytest.raises(NotAuthorizedError):
        services.close_period(period_of(d(2023, 1, 1)), user=accountant)


# ------------------------------------------------------ regla: cerrar solo lo ya terminado


def test_failed_close_of_an_unfinished_period_leaves_no_audit_and_no_change(ctx_a, admin_a):
    today = malabo_today()
    fy(admin_a, today.replace(day=1))
    before = period_audit_count()
    with pytest.raises(AccountingError, match="aún no ha terminado"):
        services.close_period(period_of(today), user=admin_a)
    fresh = period_of(today)
    assert (fresh.status, fresh.status_changed_by, fresh.status_changed_at) == (
        PeriodStatus.OPEN,
        None,
        None,
    )
    assert period_audit_count() == before


def test_closing_an_already_closed_period_is_a_no_op_regardless_of_the_date(
    ctx_a, admin_a, monkeypatch
):
    """Pedir 'closed' sobre un cerrado no hace nada aunque el reloj diga que el periodo
    no ha terminado: el no-op va antes que la regla de fecha."""
    fy(admin_a, d(2023, 1, 1))
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    monkeypatch.setattr(services, "today", lambda: d(2023, 1, 15))
    before = period_audit_count()
    assert services.close_period(period_of(d(2023, 1, 1)), user=admin_a).status == "closed"
    assert period_audit_count() == before


def test_the_one_day_period_of_december_31_closes_from_january_1(ctx_a, admin_a, monkeypatch):
    fy(admin_a, d(2023, 12, 31))
    period = period_of(d(2023, 12, 31))
    monkeypatch.setattr(services, "today", lambda: d(2023, 12, 31))
    with pytest.raises(AccountingError, match="aún no ha terminado"):
        services.close_period(period, user=admin_a)
    monkeypatch.setattr(services, "today", lambda: d(2024, 1, 1))
    assert services.close_period(period, user=admin_a).status == PeriodStatus.CLOSED


def test_the_leap_day_period_closes_from_march_1(ctx_a, admin_a, monkeypatch):
    fy(admin_a, d(2024, 1, 1))
    services.close_period(period_of(d(2024, 1, 1)), user=admin_a)
    february = period_of(d(2024, 2, 1))
    monkeypatch.setattr(services, "today", lambda: d(2024, 2, 29))
    with pytest.raises(AccountingError, match="aún no ha terminado"):
        services.close_period(february, user=admin_a)
    monkeypatch.setattr(services, "today", lambda: d(2024, 3, 1))
    assert services.close_period(february, user=admin_a).status == PeriodStatus.CLOSED


def test_locking_the_current_month_blocks_todays_entries_and_unlocking_restores_them(
    ctx_a, admin_a
):
    today = malabo_today()
    fy(admin_a, today.replace(day=1))
    services.lock_period(period_of(today), user=admin_a)
    with pytest.raises(AccountingError, match="está bloqueado"):
        post_on(admin_a, ctx_a, today)
    services.unlock_period(period_of(today), user=admin_a)
    assert post_on(admin_a, ctx_a, today).date == today


# --------------------------------------------------------------------------- informes


def _report_snapshot(user):
    """Informes del ejercicio 2023: el estado de los periodos no debe cambiarlos."""
    trial = reports.trial_balance(
        user=user, date_from=d(2023, 1, 1), date_to=d(2023, 12, 31), include_zero=True
    )
    journal = reports.general_journal(user=user, date_from=d(2023, 1, 1), date_to=d(2023, 12, 31))
    return repr(trial), repr(journal)


def test_reports_are_unchanged_by_locking_and_closing_periods(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    for month, amount in ((1, "100"), (2, "250"), (3, "75"), (6, "1000")):
        post_on(admin_a, ctx_a, d(2023, month, 10), amount=amount)
    before = _report_snapshot(admin_a)
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    services.lock_period(period_of(d(2023, 2, 1)), user=admin_a)
    services.lock_period(period_of(d(2023, 6, 1)), user=admin_a)
    assert _report_snapshot(admin_a) == before
    assert JournalEntry.objects.count() == 4
