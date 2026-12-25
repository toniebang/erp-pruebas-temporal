"""Ejercicios y periodos (función 4a): reglas del servicio.

Las empresas de este módulo NO reciben los ejercicios de prueba de ``tests/conftest.py``
(marca ``no_fiscal_years``): cada prueba crea los suyos con el servicio. Los años fijos
(2023, 2024...) son pasados respecto de cualquier fecha de ejecución; los que dependen de
hoy se calculan con la fecha de Postgres en Africa/Malabo.
"""

import datetime

import pytest

from apps.accounting import reports, services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Role
from apps.core.tenancy import company_context

from .conftest import make_ledger
from .helpers import malabo_today, reverse_entry, simple_entry

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

d = datetime.date


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


def fy(user, start, end=None):
    return services.create_fiscal_year(start_date=start, end_date=end, user=user)


def bounds(fiscal_year):
    return [
        (p.start_date, p.end_date)
        for p in AccountingPeriod.objects.filter(fiscal_year=fiscal_year).order_by("start_date")
    ]


def period_of(date):
    return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


def post_on(user, ledger, date):
    return simple_entry(user, ledger["601"], ledger["571"], date=date)


# --------------------------------------------------------------------------- sin ejercicio


def test_company_without_fiscal_year_cannot_post(ctx_a, admin_a):
    with pytest.raises(AccountingError, match="ningún ejercicio contable de la empresa cubre"):
        post_on(admin_a, ctx_a, d(2024, 3, 1))
    assert JournalEntry.objects.count() == 0


def test_fiscal_years_are_not_created_automatically(ctx_a):
    assert FiscalYear.objects.count() == 0
    assert AccountingPeriod.objects.count() == 0


# --------------------------------------------------------------------------- primer ejercicio


def test_first_year_starting_on_january_first_has_twelve_full_periods(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 1, 1))
    assert (year.start_date, year.end_date) == (d(2023, 1, 1), d(2023, 12, 31))
    periods = bounds(year)
    assert len(periods) == 12
    assert periods[0] == (d(2023, 1, 1), d(2023, 1, 31))
    assert periods[1] == (d(2023, 2, 1), d(2023, 2, 28))
    assert periods[-1] == (d(2023, 12, 1), d(2023, 12, 31))
    assert set(AccountingPeriod.objects.values_list("status", flat=True)) == {PeriodStatus.OPEN}


def test_first_year_starting_mid_month_in_the_first_half_ends_on_december_31(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 3, 15))
    assert year.end_date == d(2023, 12, 31)
    periods = bounds(year)
    assert periods[0] == (d(2023, 3, 15), d(2023, 3, 31))  # primer periodo parcial
    assert periods[1] == (d(2023, 4, 1), d(2023, 4, 30))
    assert len(periods) == 10


@pytest.mark.parametrize("start", [d(2023, 1, 1), d(2023, 3, 15), d(2023, 6, 30)])
def test_first_year_in_the_first_half_cannot_be_long(ctx_a, admin_a, start):
    with pytest.raises(AccountingError, match="primer semestre"):
        fy(admin_a, start, d(2024, 12, 31))
    assert FiscalYear.objects.count() == 0


def test_first_year_in_the_second_half_ends_by_default_on_december_31_of_the_same_year(
    ctx_a, admin_a
):
    year = fy(admin_a, d(2023, 9, 10))
    assert year.end_date == d(2023, 12, 31)
    assert bounds(year) == [
        (d(2023, 9, 10), d(2023, 9, 30)),
        (d(2023, 10, 1), d(2023, 10, 31)),
        (d(2023, 11, 1), d(2023, 11, 30)),
        (d(2023, 12, 1), d(2023, 12, 31)),
    ]


def test_first_year_in_the_second_half_can_explicitly_end_on_december_31(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 7, 1), d(2023, 12, 31))
    assert len(bounds(year)) == 6


@pytest.mark.parametrize("start", [d(2023, 7, 1), d(2023, 7, 15)])
def test_long_first_year_from_july_has_eighteen_periods(ctx_a, admin_a, start):
    year = fy(admin_a, start, d(2024, 12, 31))
    periods = bounds(year)
    assert len(periods) == 18
    assert periods[0] == (start, d(2023, 7, 31))
    assert periods[-1] == (d(2024, 12, 1), d(2024, 12, 31))
    # Contiguos y sin solapes.
    for (_, end), (next_start, _) in zip(periods, periods[1:], strict=False):
        assert next_start == end + datetime.timedelta(days=1)


def test_long_first_year_starting_in_december_has_thirteen_periods(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 12, 20), d(2024, 12, 31))
    periods = bounds(year)
    assert len(periods) == 13
    assert periods[0] == (d(2023, 12, 20), d(2023, 12, 31))


@pytest.mark.parametrize("end", [d(2023, 11, 30), d(2024, 6, 30), d(2025, 12, 31), d(2023, 9, 1)])
def test_first_year_end_must_be_december_31_of_its_year_or_the_next(ctx_a, admin_a, end):
    with pytest.raises(AccountingError, match="debe terminar el 2023-12-31 o el 2024-12-31"):
        fy(admin_a, d(2023, 9, 10), end)


def test_first_year_starting_on_february_29(ctx_a, admin_a):
    year = fy(admin_a, d(2024, 2, 29))
    periods = bounds(year)
    assert periods[0] == (d(2024, 2, 29), d(2024, 2, 29))  # periodo de un día
    assert periods[1] == (d(2024, 3, 1), d(2024, 3, 31))
    assert len(periods) == 11


def test_leap_year_february_period_ends_on_the_29th_and_accepts_entries(ctx_a, admin_a):
    fy(admin_a, d(2024, 1, 1))
    assert period_of(d(2024, 2, 29)).end_date == d(2024, 2, 29)
    entry = post_on(admin_a, ctx_a, d(2024, 2, 29))
    assert entry.date == d(2024, 2, 29)


# --------------------------------------------------------------------------- siguientes


def test_next_years_follow_the_first_without_gaps(ctx_a, admin_a):
    fy(admin_a, d(2022, 5, 10))
    second = fy(admin_a, d(2023, 1, 1))
    third = fy(admin_a, d(2024, 1, 1), d(2024, 12, 31))
    assert (second.start_date, second.end_date) == (d(2023, 1, 1), d(2023, 12, 31))
    assert (third.start_date, third.end_date) == (d(2024, 1, 1), d(2024, 12, 31))
    assert len(bounds(second)) == 12
    assert AccountingPeriod.objects.count() == 8 + 12 + 12


def test_after_a_long_first_year_the_next_starts_two_years_later(ctx_a, admin_a):
    fy(admin_a, d(2022, 8, 1), d(2023, 12, 31))
    with pytest.raises(AccountingError, match="debe empezar el 2024-01-01"):
        fy(admin_a, d(2023, 1, 1))
    assert fy(admin_a, d(2024, 1, 1)).end_date == d(2024, 12, 31)


@pytest.mark.parametrize(
    "start",
    [d(2024, 1, 2), d(2025, 1, 1), d(2023, 12, 31), d(2023, 6, 1)],
    ids=["hueco-de-un-dia", "hueco-de-un-año", "solape", "solape-a-mitad"],
)
def test_next_year_must_start_the_day_after_the_last_one(ctx_a, admin_a, start):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="debe empezar el 2024-01-01"):
        fy(admin_a, start)
    assert FiscalYear.objects.count() == 1


def test_no_year_before_the_first_one(ctx_a, admin_a):
    fy(admin_a, d(2023, 4, 1))
    with pytest.raises(AccountingError, match="anterior al primero de la empresa"):
        fy(admin_a, d(2022, 1, 1))


@pytest.mark.parametrize("end", [d(2025, 12, 31), d(2024, 6, 30)])
def test_only_the_first_year_may_be_long_or_short(ctx_a, admin_a, end):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="Solo el primer ejercicio"):
        fy(admin_a, d(2024, 1, 1), end)


def test_years_in_the_past_are_allowed_for_migrating_history(ctx_a, admin_a):
    year = fy(admin_a, d(1990, 1, 1))
    assert year.end_date == d(1990, 12, 31)


def test_creation_is_capped_at_the_year_after_the_current_one(ctx_a, admin_a):
    today = malabo_today()
    with pytest.raises(AccountingError, match="como mucho, el del año siguiente"):
        fy(admin_a, d(today.year + 2, 1, 1))
    # El año siguiente sí (preparar el próximo ejercicio).
    first = fy(admin_a, d(today.year + 1, 1, 1))
    assert first.end_date == d(today.year + 1, 12, 31)


def test_next_year_created_in_advance_does_not_admit_future_dates(ctx_a, admin_a):
    today = malabo_today()
    fy(admin_a, d(today.year, 1, 1))
    fy(admin_a, d(today.year + 1, 1, 1))
    with pytest.raises(AccountingError, match="posterior a hoy"):
        post_on(admin_a, ctx_a, d(today.year + 1, 1, 1))


@pytest.mark.parametrize("bad", ["2023-01-01", datetime.datetime(2023, 1, 1), None, 20230101])
def test_invalid_start_date_is_rejected(ctx_a, admin_a, bad):
    with pytest.raises(AccountingError, match="fecha de inicio del ejercicio no es válida"):
        fy(admin_a, bad)


def test_invalid_end_date_is_rejected(ctx_a, admin_a):
    with pytest.raises(AccountingError, match="fecha de fin del ejercicio no es válida"):
        fy(admin_a, d(2023, 1, 1), "2023-12-31")


def test_creation_leaves_audit(ctx_a, admin_a):
    year = fy(admin_a, d(2023, 7, 15), d(2024, 12, 31))
    log = AuditLog.objects.get(object_type="accounting.FiscalYear", object_id=str(year.pk))
    assert (log.action, log.user) == (AuditAction.CREATE, admin_a)
    assert log.changes == {
        "start_date": "2023-07-15",
        "end_date": "2024-12-31",
        "first": True,
        "periods": 18,
        "source": "service",
        "os_user": None,
    }
    assert year.created_by == admin_a


def test_failed_creation_leaves_nothing(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    before = AuditLog.objects.count()
    with pytest.raises(AccountingError):
        fy(admin_a, d(2025, 1, 1))
    assert FiscalYear.objects.count() == 1
    assert AccountingPeriod.objects.count() == 12
    assert AuditLog.objects.count() == before


# --------------------------------------------------------------------------- contabilizar


def test_posting_on_the_first_and_last_day_of_a_period(ctx_a, admin_a):
    fy(admin_a, d(2023, 3, 15))
    for date in (d(2023, 3, 15), d(2023, 3, 31), d(2023, 4, 1), d(2023, 4, 30), d(2023, 12, 31)):
        assert post_on(admin_a, ctx_a, date).date == date


def test_posting_outside_every_fiscal_year_is_rejected(ctx_a, admin_a):
    fy(admin_a, d(2023, 3, 15))
    for date in (d(2023, 3, 14), d(2024, 1, 1), d(1999, 1, 4)):
        with pytest.raises(AccountingError, match=f"fecha {date.isoformat()}: ningún ejercicio"):
            post_on(admin_a, ctx_a, date)
    assert JournalEntry.objects.count() == 0


def test_future_date_message_takes_priority(ctx_a, admin_a):
    tomorrow = malabo_today() + datetime.timedelta(days=1)
    with pytest.raises(AccountingError, match="posterior a hoy"):
        post_on(admin_a, ctx_a, tomorrow)


def test_locked_period_rejects_entries_and_unlocking_reopens_it(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    march = period_of(d(2023, 3, 10))
    services.lock_period(march, user=admin_a)
    with pytest.raises(
        AccountingError,
        match="periodo del 2023-03-01 al 2023-03-31 está bloqueado. Un administrador puede",
    ):
        post_on(admin_a, ctx_a, d(2023, 3, 10))
    # Los periodos vecinos siguen abiertos.
    post_on(admin_a, ctx_a, d(2023, 2, 28))
    post_on(admin_a, ctx_a, d(2023, 4, 1))
    services.unlock_period(march, user=admin_a)
    assert post_on(admin_a, ctx_a, d(2023, 3, 10)).date == d(2023, 3, 10)


def test_closed_period_rejects_entries(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    with pytest.raises(AccountingError, match="está cerrado y el cierre es definitivo"):
        post_on(admin_a, ctx_a, d(2023, 1, 31))


def test_late_manual_entry_preserves_dates_and_journal(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    for month in (1, 2):
        services.close_period(period_of(d(2023, month, 1)), user=admin_a)
    entry = simple_entry(
        admin_a,
        ctx_a["601"],
        ctx_a["571"],
        date=d(2023, 3, 1),
        operation_date=d(2023, 1, 17),
        document_date=d(2023, 1, 16),
    )
    entry.refresh_from_db()
    assert entry.date == d(2023, 3, 1)
    assert entry.operation_date == d(2023, 1, 17)
    assert entry.document_date == d(2023, 1, 16)
    journal = reports.general_journal(user=admin_a, date_from=entry.date, date_to=entry.date)
    assert "2023-01-17" in journal.entries[0].description
    ledger = reports.general_ledger(
        user=admin_a, account_id=ctx_a["601"].pk, date_from=entry.date, date_to=entry.date
    )
    assert "2023-01-17" in ledger.lines[0].entry_description
    assert not reports.general_journal(
        user=admin_a, date_from=d(2023, 1, 1), date_to=d(2023, 2, 28)
    ).entries


@pytest.mark.parametrize("case", ["locked", "skipped", "wrong_day", "open", "other_year", "stale"])
def test_late_manual_entry_cannot_bypass_periods(ctx_a, admin_a, case):
    fy(admin_a, d(2023, 1, 1))
    january = period_of(d(2023, 1, 1))
    if case != "open":
        services.close_period(january, user=admin_a)
    if case == "locked":
        services.lock_period(period_of(d(2023, 2, 1)), user=admin_a)
    if case == "stale":
        services.close_period(period_of(d(2023, 2, 1)), user=admin_a)
    date = d(2023, 3 if case in ("locked", "skipped") else 2, 2 if case == "wrong_day" else 1)
    operation = d(2022, 12, 15) if case == "other_year" else d(2023, 1, 17)
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], date=date, operation_date=operation)
    assert not JournalEntry.objects.exists()


def test_reversal_into_a_locked_period_is_rejected(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    original = post_on(admin_a, ctx_a, d(2023, 3, 1))
    services.lock_period(period_of(d(2023, 4, 1)), user=admin_a)
    with pytest.raises(AccountingError, match="está bloqueado"):
        reverse_entry(original, date=d(2023, 4, 2), user=admin_a)
    assert not JournalEntry.objects.filter(reversal_of=original).exists()
    # En un periodo abierto, sí.
    assert reverse_entry(original, date=d(2023, 5, 2), user=admin_a).reversal_of == original


def test_reversal_into_a_closed_period_is_rejected(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    original = post_on(admin_a, ctx_a, d(2023, 1, 10))
    services.close_period(period_of(d(2023, 1, 10)), user=admin_a)
    with pytest.raises(AccountingError, match="está cerrado"):
        reverse_entry(original, date=d(2023, 1, 20), user=admin_a)


def test_entry_of_a_closed_period_can_be_reversed_in_an_open_period(ctx_a, admin_a):
    """El original queda en su periodo cerrado; la corrección va a un periodo abierto."""
    fy(admin_a, d(2023, 1, 1))
    original = post_on(admin_a, ctx_a, d(2023, 1, 10))
    services.close_period(period_of(d(2023, 1, 10)), user=admin_a)
    reversal = reverse_entry(original, date=d(2023, 2, 1), user=admin_a)
    assert reversal.reversal_of == original


def test_reversal_without_a_fiscal_year_for_its_date_is_rejected(ctx_a, admin_a):
    """Una fecha sin ejercicio queda siempre después del fin del ejercicio del original:
    desde la regla del 17-12-2026 (POR VERIFICAR) se rechaza antes, con other_fiscal_year.
    Lo que se garantiza sigue igual: no se contabiliza nada fuera de un ejercicio."""
    fy(admin_a, d(2023, 1, 1))
    original = post_on(admin_a, ctx_a, d(2023, 12, 1))
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(original, date=d(2024, 1, 2), user=admin_a)
    assert excinfo.value.code == "other_fiscal_year"
    assert JournalEntry.objects.count() == 1


def test_long_first_year_spans_two_number_series(ctx_a, admin_a):
    """La numeración sigue por año natural (POR VERIFICAR si debe ir por ejercicio)."""
    fy(admin_a, d(2023, 8, 1), d(2024, 12, 31))
    december = post_on(admin_a, ctx_a, d(2023, 12, 31))
    january = post_on(admin_a, ctx_a, d(2024, 1, 1))
    assert december.number == "OD-2023-000001"
    assert january.number == "OD-2024-000001"
    assert january.registration_number == december.registration_number + 1


# --------------------------------------------------------------------------- estados


def test_lock_unlock_and_close_record_who_and_when(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    january = period_of(d(2023, 1, 1))
    assert (january.status_changed_at, january.status_changed_by) == (None, None)
    locked = services.lock_period(january, user=admin_a)
    assert locked.status == PeriodStatus.LOCKED
    assert locked.status_changed_by == admin_a
    assert locked.status_changed_at is not None
    reopened = services.unlock_period(locked, user=admin_a)
    assert reopened.status == PeriodStatus.OPEN
    closed = services.close_period(reopened, user=admin_a)
    assert closed.status == PeriodStatus.CLOSED
    logs = AuditLog.objects.filter(
        object_type="accounting.AccountingPeriod", object_id=str(january.pk)
    ).order_by("id")
    assert [log.changes["status"] for log in logs] == [
        ["open", "locked"],
        ["locked", "open"],
        ["open", "closed"],
    ]
    assert {log.user for log in logs} == {admin_a}
    assert {log.action for log in logs} == {AuditAction.UPDATE}
    assert logs[0].changes["start_date"] == "2023-01-01"


def test_a_locked_period_can_be_closed(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    january = services.lock_period(period_of(d(2023, 1, 1)), user=admin_a)
    assert services.close_period(january, user=admin_a).status == PeriodStatus.CLOSED


def test_lock_and_unlock_in_any_order(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    services.lock_period(period_of(d(2023, 11, 1)), user=admin_a)
    services.lock_period(period_of(d(2023, 2, 1)), user=admin_a)
    services.unlock_period(period_of(d(2023, 11, 1)), user=admin_a)
    assert dict(AccountingPeriod.objects.values_list("start_date", "status"))[d(2023, 2, 1)] == (
        PeriodStatus.LOCKED
    )


@pytest.mark.parametrize("change", ["lock_period", "unlock_period", "close_period"])
def test_a_closed_period_never_changes_again(ctx_a, admin_a, change):
    fy(admin_a, d(2023, 1, 1))
    january = services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    before = AuditLog.objects.count()
    if change == "close_period":
        # Pedir el estado que ya tiene no hace nada (sin auditoría).
        assert getattr(services, change)(january, user=admin_a).status == PeriodStatus.CLOSED
    else:
        with pytest.raises(AccountingError, match="está cerrado: el cierre es definitivo"):
            getattr(services, change)(january, user=admin_a)
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.CLOSED
    assert AuditLog.objects.count() == before


def test_requesting_the_current_status_is_a_no_op(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    january = period_of(d(2023, 1, 1))
    before = AuditLog.objects.count()
    assert services.unlock_period(january, user=admin_a).status == PeriodStatus.OPEN
    assert AuditLog.objects.count() == before
    assert period_of(d(2023, 1, 1)).status_changed_by is None


def test_closing_out_of_order_is_refused(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(
        AccountingError,
        match="antes hay que cerrar el periodo del 2023-01-01 al 2023-01-31 y todos los anteriores",
    ):
        services.close_period(period_of(d(2023, 3, 1)), user=admin_a)
    assert period_of(d(2023, 3, 1)).status == PeriodStatus.OPEN


def test_closing_requires_earlier_periods_closed_not_just_locked(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    services.lock_period(period_of(d(2023, 1, 1)), user=admin_a)
    with pytest.raises(AccountingError, match="antes hay que cerrar"):
        services.close_period(period_of(d(2023, 2, 1)), user=admin_a)


def test_closing_in_order_across_fiscal_years(ctx_a, admin_a):
    """Los periodos del primer ejercicio son los más antiguos: se cierran antes."""
    fy(admin_a, d(2022, 11, 15))
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="del 2022-11-15 al 2022-11-30"):
        services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    for date in (d(2022, 11, 15), d(2022, 12, 1), d(2023, 1, 1)):
        services.close_period(period_of(date), user=admin_a)
    closed = list(
        AccountingPeriod.objects.filter(status=PeriodStatus.CLOSED)
        .order_by("start_date")
        .values_list("start_date", flat=True)
    )
    assert closed == [d(2022, 11, 15), d(2022, 12, 1), d(2023, 1, 1)]


def test_invalid_status_is_rejected(ctx_a, admin_a):
    fy(admin_a, d(2023, 1, 1))
    with pytest.raises(AccountingError, match="Estado de periodo no válido"):
        services.change_period_status(period_of(d(2023, 1, 1)), status="draft", user=admin_a)


def test_period_label(ctx_a, admin_a):
    fy(admin_a, d(2023, 9, 10))
    assert period_of(d(2023, 9, 10)).label == "2023-09"


# --------------------------------------------------------------------------- roles


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_only_the_admin_creates_fiscal_years(ctx_a, user_with_role, role):
    user = user_with_role(role)
    with pytest.raises(NotAuthorizedError):
        fy(user, d(2023, 1, 1))
    assert FiscalYear.objects.count() == 0


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
@pytest.mark.parametrize("change", ["lock_period", "unlock_period", "close_period"])
def test_only_the_admin_changes_period_status(ctx_a, admin_a, user_with_role, role, change):
    fy(admin_a, d(2023, 1, 1))
    january = period_of(d(2023, 1, 1))
    if change == "unlock_period":
        january = services.lock_period(january, user=admin_a)
    user = user_with_role(role)
    with pytest.raises(NotAuthorizedError):
        getattr(services, change)(january, user=user)
    assert period_of(d(2023, 1, 1)).status == january.status


def test_accountant_posts_in_open_periods(ctx_a, admin_a, user_with_role):
    fy(admin_a, d(2023, 1, 1))
    accountant = user_with_role(Role.ACCOUNTANT)
    assert post_on(accountant, ctx_a, d(2023, 6, 1)).created_by == accountant


def test_no_user_is_rejected(ctx_a):
    with pytest.raises(NotAuthorizedError):
        fy(None, d(2023, 1, 1))


# --------------------------------------------------------------------------- aislamiento


def test_fiscal_years_and_periods_are_isolated_between_companies(
    company_a, company_b, admin_a, admin_b
):
    ledger_a = make_ledger(company_a, admin_a)
    ledger_b = make_ledger(company_b, admin_b)
    with company_context(company_a):
        fy(admin_a, d(2023, 1, 1))
        services.lock_period(period_of(d(2023, 3, 1)), user=admin_a)
        period_a = period_of(d(2023, 3, 1))
    with company_context(company_b):
        # B no ve los ejercicios de A ni puede contabilizar con ellos.
        assert FiscalYear.objects.count() == 0
        assert AccountingPeriod.objects.count() == 0
        with pytest.raises(AccountingError, match="ningún ejercicio"):
            post_on(admin_b, ledger_b, d(2023, 2, 1))
        # Su primer ejercicio es independiente (otra fecha de inicio).
        fy(admin_b, d(2023, 9, 1), d(2024, 12, 31))
        post_on(admin_b, ledger_b, d(2023, 9, 1))
        # Un periodo de A no se puede cambiar desde B.
        with pytest.raises(AccountingError, match="no existe en esta empresa"):
            services.unlock_period(period_a, user=admin_b)
    with company_context(company_a):
        assert period_of(d(2023, 3, 1)).status == PeriodStatus.LOCKED
        assert FiscalYear.objects.count() == 1
        with pytest.raises(AccountingError, match="ningún ejercicio"):
            post_on(admin_a, ledger_a, d(2024, 1, 1))


def test_admin_of_another_company_cannot_create_years_here(ctx_a, admin_b):
    with pytest.raises(NotAuthorizedError):
        fy(admin_b, d(2023, 1, 1))


# ------------------------------------------------- cierre solo de periodos terminados


def _years_from_previous_month(user):
    """Primer ejercicio desde el 1 del mes anterior a hoy (y el del año actual si el mes
    anterior es diciembre del año pasado). Devuelve (mes anterior, mes actual)."""
    today = malabo_today()
    current = today.replace(day=1)
    previous = (current - datetime.timedelta(days=1)).replace(day=1)
    fy(user, previous)
    if previous.year != today.year:
        fy(user, d(today.year, 1, 1))
    return previous, current


def test_the_current_month_cannot_be_closed_until_it_ends(ctx_a, admin_a):
    previous, current = _years_from_previous_month(admin_a)
    assert services.close_period(period_of(previous), user=admin_a).status == "closed"
    with pytest.raises(AccountingError, match="aún no ha terminado") as excinfo:
        services.close_period(period_of(current), user=admin_a)
    assert "se puede bloquear" in str(excinfo.value)
    assert period_of(current).status == PeriodStatus.OPEN
    # Bloquear sí, en cualquier momento; y bloqueado tampoco se cierra.
    locked = services.lock_period(period_of(current), user=admin_a)
    assert locked.status == PeriodStatus.LOCKED
    with pytest.raises(AccountingError, match="aún no ha terminado"):
        services.close_period(locked, user=admin_a)


def test_future_periods_cannot_be_closed_but_can_be_locked(ctx_a, admin_a):
    today = malabo_today()
    fy(admin_a, d(today.year + 1, 1, 1))
    january = period_of(d(today.year + 1, 1, 1))
    with pytest.raises(AccountingError, match="aún no ha terminado"):
        services.close_period(january, user=admin_a)
    assert services.lock_period(january, user=admin_a).status == PeriodStatus.LOCKED


def test_the_not_ended_rule_comes_before_the_order_rule(ctx_a, admin_a):
    _, current = _years_from_previous_month(admin_a)
    with pytest.raises(AccountingError, match="aún no ha terminado"):
        services.close_period(period_of(current), user=admin_a)


def test_a_period_can_be_closed_from_the_day_after_its_end(ctx_a, admin_a, monkeypatch):
    """Límite exacto en el servicio: el día de fin todavía no; el siguiente, sí."""
    fy(admin_a, d(2023, 1, 1))
    january = period_of(d(2023, 1, 1))
    monkeypatch.setattr(services, "today", lambda: d(2023, 1, 31))
    with pytest.raises(AccountingError, match=r"aún no ha terminado \(hoy es 2023-01-31\)"):
        services.close_period(january, user=admin_a)
    monkeypatch.setattr(services, "today", lambda: d(2023, 2, 1))
    assert services.close_period(january, user=admin_a).status == PeriodStatus.CLOSED
