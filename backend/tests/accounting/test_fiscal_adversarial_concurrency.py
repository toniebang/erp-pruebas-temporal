"""Función 4a, concurrencia adversaria (dos o más conexiones reales). Complementa
test_fiscal_concurrency.py sin repetirlo: cerrar contra contabilizar (en el otro orden),
desbloquear contra cerrar, bloquear contra revertir, dos bloqueos a la vez y búsqueda de
interbloqueos entre el orden de la contabilización (empresa -> periodo -> diario ->
cuentas -> series) y las demás operaciones que bloquean esas filas.

Cada prueba crea y confirma su propia empresa (``Env`` de test_fiscal_concurrency).
"""

import datetime
import threading

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounting import services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.accounting.services import AccountingError
from apps.core.models import AuditLog, Company
from apps.core.tenancy import company_context

from .helpers import od_journal, reverse_entry, sql
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until
from .test_fiscal_concurrency import Env, _hold

# Varias transacciones esperan a la vez (DB_LOCK_TIMEOUT): en paralelo, sin otras pruebas
# en marcha (marca exclusive, tests/conftest.py).
pytestmark = [pytest.mark.no_fiscal_years, pytest.mark.exclusive]

d = datetime.date
DEADLOCK = "40P01"


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _no_database_errors(*results):
    """Ningún hilo terminó con un error de la base (interbloqueo, tiempo de espera...)."""
    for result in results:
        error = result.get("error")
        if isinstance(error, DatabaseError):
            state = getattr(error.__cause__, "sqlstate", None)
            pytest.fail(f"Error de base de datos ({state}): {error}")


def _period_statuses(env, date):
    with company_context(env.company):
        period = AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)
        return [
            log.changes["status"]
            for log in AuditLog.objects.filter(
                object_type="accounting.AccountingPeriod", object_id=str(period.pk)
            ).order_by("id")
        ]


# ----------------------------------------------------------------- estado contra estado


def test_close_waits_for_an_unlock_in_progress_and_then_closes(unblocked):
    env = Env()
    env.change(d(2023, 1, 1), "locked")
    r1, r2 = _hold(lambda: env.change(d(2023, 1, 1), "open"),
                   lambda: env.change(d(2023, 1, 1), "closed"))  # fmt: skip
    _no_database_errors(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert env.period(d(2023, 1, 1)).status == PeriodStatus.CLOSED
    assert _period_statuses(env, d(2023, 1, 1)) == [
        ["open", "locked"],
        ["locked", "open"],
        ["open", "closed"],
    ]


def test_unlock_waits_for_a_close_in_progress_and_then_is_refused(unblocked):
    env = Env()
    env.change(d(2023, 1, 1), "locked")
    r1, r2 = _hold(lambda: env.change(d(2023, 1, 1), "closed"),
                   lambda: env.change(d(2023, 1, 1), "open"))  # fmt: skip
    _no_database_errors(r1, r2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "cierre es definitivo" in str(r2["error"])
    assert env.period(d(2023, 1, 1)).status == PeriodStatus.CLOSED


def test_two_concurrent_locks_change_and_audit_once(unblocked):
    env = Env()
    r1, r2 = _hold(lambda: env.change(d(2023, 5, 1), "locked"),
                   lambda: env.change(d(2023, 5, 1), "locked"))  # fmt: skip
    _no_database_errors(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert _period_statuses(env, d(2023, 5, 1)) == [["open", "locked"]]


# ------------------------------------------------------------ estado contra contabilizar


def test_posting_waits_for_a_close_in_progress_and_then_is_rejected(unblocked):
    env = Env()
    r1, r2 = _hold(lambda: env.change(d(2023, 1, 1), "closed"), lambda: env.post(d(2023, 1, 20)))
    _no_database_errors(r1, r2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "está cerrado" in str(r2["error"])
    assert env.entries() == 0


def test_reversal_waits_for_a_lock_in_progress_and_then_is_rejected(unblocked):
    env = Env()
    original = env.post(d(2023, 3, 10))

    def reverse():
        with company_context(env.company):
            return reverse_entry(original, date=d(2023, 4, 2), user=env.user)

    r1, r2 = _hold(lambda: env.change(d(2023, 4, 1), "locked"), reverse)
    _no_database_errors(r1, r2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "está bloqueado" in str(r2["error"])
    with company_context(env.company):
        assert not JournalEntry.objects.filter(reversal_of=original).exists()


def test_lock_waits_for_a_reversal_in_progress(unblocked):
    env = Env()
    original = env.post(d(2023, 3, 10))

    def reverse():
        with company_context(env.company):
            return reverse_entry(original, date=d(2023, 4, 2), user=env.user)

    r1, r2 = _hold(reverse, lambda: env.change(d(2023, 4, 1), "locked"))
    _no_database_errors(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        assert JournalEntry.objects.filter(reversal_of=original).count() == 1
    assert env.period(d(2023, 4, 1)).status == PeriodStatus.LOCKED


def test_closing_another_period_does_not_wait_for_an_entry(unblocked):
    """Asiento en curso en marzo: cerrar enero no comparte bloqueo con él."""
    env = Env()
    r1, r2 = _hold(
        lambda: env.post(d(2023, 3, 10)),
        lambda: env.change(d(2023, 1, 1), "closed"),
        second_waits=False,
    )
    _no_database_errors(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)


def test_creating_the_next_year_does_not_wait_for_a_period_change(unblocked):
    env = Env()
    r1, r2 = _hold(
        lambda: env.change(d(2023, 12, 1), "locked"),
        lambda: _create_year(env, d(2024, 1, 1)),
        second_waits=False,
    )
    _no_database_errors(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)


def _create_year(env, start):
    with company_context(env.company):
        return services.create_fiscal_year(start_date=start, user=env.user)


# --------------------------------------------------------------------------- interbloqueos


def _change_base_currency(env):
    with company_context(env.company):
        return services.change_base_currency(currency="EUR", user=env.user)


@pytest.mark.parametrize("company_writer", ["change_base_currency", "create_fiscal_year"])
def test_no_deadlock_when_a_status_change_commits_behind_a_queued_company_lock(
    unblocked, company_writer
):
    """Ciclo buscado: el cambio de estado retiene el periodo; un asiento retiene la
    empresa (FOR SHARE) y espera al periodo; detrás, una operación que pide la empresa en
    exclusiva espera al asiento. Al terminar, el cambio de estado inserta su auditoría
    (clave foránea a la empresa, FOR KEY SHARE). No debe quedar esperando a la cola de la
    empresa: si lo hiciera, habría interbloqueo (40P01)."""
    env = Env()
    march = env.period(d(2023, 3, 1))
    held, go = threading.Event(), threading.Event()

    def status_change():
        with transaction.atomic(), company_context(env.company):
            sql(
                "SELECT id FROM accounting_accountingperiod WHERE id = %s FOR NO KEY UPDATE",
                [march.pk],
            )
            held.set()
            assert go.wait(TIMEOUT)
            return services.lock_period(march, user=env.user).status

    writer = {
        "change_base_currency": lambda: _change_base_currency(env),
        "create_fiscal_year": lambda: _create_year(env, d(2024, 1, 1)),
    }[company_writer]

    t1, r1 = _in_thread(status_change)
    threads = [t1]
    try:
        assert held.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: env.post(d(2023, 3, 10)))
        threads.append(t2)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        t3, r3 = _in_thread(writer)
        threads.append(t3)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 2)
    finally:
        go.set()
    _join(*threads)
    _no_database_errors(r1, r2, r3)
    assert r1.get("value") == PeriodStatus.LOCKED, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "error" not in r3, r3
    assert env.entries() == 0


def test_no_deadlock_between_a_held_entry_and_every_operation_that_waits_for_it(unblocked):
    """Un asiento retiene empresa, periodo, diario, cuentas y series. Mientras, esperan a
    la vez: bloquear su periodo, cambiar la moneda base, crear el ejercicio siguiente,
    desactivar el diario y desactivar una de sus cuentas. Todos deben terminar sin
    interbloqueo (cada uno toma un único recurso del orden o los toma en el mismo orden)."""
    env = Env()
    with company_context(env.company):
        journal = od_journal()
    account = env.ledger["601"]
    held, release = threading.Event(), threading.Event()

    def holding_entry():
        with transaction.atomic():
            entry = env.post(d(2023, 3, 10))
            held.set()
            assert release.wait(TIMEOUT)
        return entry.number

    def deactivate_journal():
        with company_context(env.company):
            return services.set_journal_active(journal, is_active=False, user=env.user)

    def deactivate_account():
        with company_context(env.company):
            return services.set_account_active(account, is_active=False, user=env.user)

    waiters = [
        lambda: env.change(d(2023, 3, 1), "locked"),
        lambda: _change_base_currency(env),
        lambda: _create_year(env, d(2024, 1, 1)),
        deactivate_journal,
        deactivate_account,
    ]
    t0, r0 = _in_thread(holding_entry)
    threads, results = [t0], []
    try:
        assert held.wait(TIMEOUT)
        for n, waiter in enumerate(waiters, start=1):
            thread, result = _in_thread(waiter)
            threads.append(thread)
            results.append(result)
            assert _wait_until(lambda n=n: _sessions_waiting_on_lock() >= n), n
    finally:
        release.set()
    _join(*threads)
    _no_database_errors(r0, *results)
    lock, currency, year, journal_off, account_off = results
    assert "error" not in r0, r0
    assert "error" not in lock and "error" not in year and "error" not in journal_off
    # Después del asiento: la moneda ya no se cambia y la cuenta tiene saldo.
    assert "ya tiene asientos" in str(currency.get("error")), currency
    assert "tiene saldo" in str(account_off.get("error")), account_off
    with company_context(env.company):
        assert Company.objects.get(pk=env.company.pk).base_currency == "XAF"
        assert FiscalYear.objects.count() == 2
    assert env.period(d(2023, 3, 1)).status == PeriodStatus.LOCKED
    assert env.entries() == 1


def test_no_deadlock_between_two_entries_and_a_lock_of_their_period(unblocked):
    """Dos asientos en el mismo periodo (FOR SHARE compartido) y un bloqueo que espera a
    ambos: los dos asientos se confirman y después el periodo queda bloqueado."""
    env = Env()
    held, release = threading.Event(), threading.Event()

    def holding_entry():
        with transaction.atomic():
            entry = env.post(d(2023, 6, 10))
            held.set()
            assert release.wait(TIMEOUT)
        return entry.number

    t0, r0 = _in_thread(holding_entry)
    threads = [t0]
    try:
        assert held.wait(TIMEOUT)
        # El segundo asiento espera solo a la serie del primero (no al periodo).
        t1, r1 = _in_thread(lambda: env.post(d(2023, 6, 11)))
        threads.append(t1)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        t2, r2 = _in_thread(lambda: env.change(d(2023, 6, 1), "locked"))
        threads.append(t2)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 2)
    finally:
        release.set()
    _join(*threads)
    _no_database_errors(r0, r1, r2)
    assert "error" not in r0 and "error" not in r1 and "error" not in r2, (r0, r1, r2)
    assert env.entries() == 2
    assert env.period(d(2023, 6, 1)).status == PeriodStatus.LOCKED
