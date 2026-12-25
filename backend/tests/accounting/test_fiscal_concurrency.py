"""Concurrencia real de ejercicios y periodos (función 4a): dos conexiones.

Mismo esquema que test_concurrency.py: cada hilo tiene su conexión y su transacción; cada
prueba crea y CONFIRMA su propia empresa (sin los ejercicios de prueba de conftest, marca
``no_fiscal_years``) y sus ejercicios con el servicio. La base de pruebas se destruye al
final de la sesión.

Orden de bloqueos comprobado: contabilizar bloquea el periodo FOR SHARE (servicio y
trigger); cambiar su estado lo bloquea FOR NO KEY UPDATE. Así un bloqueo o cierre espera
a los asientos en curso en el periodo y viceversa.
"""

import datetime
import threading
import uuid

import pytest
from django.db import DatabaseError, connection

from apps.accounting import services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.accounting.services import AccountingError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import LEDGER
from .helpers import raw_entry, raw_line, simple_entry, sql
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until

pytestmark = pytest.mark.no_fiscal_years

d = datetime.date


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


class Env:
    def __init__(self, *, first_year=2023):
        tag = uuid.uuid4().hex[:10]
        assert connection.get_autocommit(), "Los datos de la prueba deben confirmarse."
        self.company = Company.all_objects.create(name=f"Concurrencia ejercicios {tag}")
        self.user = User.objects.create_user(f"concurrencia-ejercicios-{tag}@example.com", "x")
        Membership.objects.create(user=self.user, company=self.company, role=Role.ADMIN)
        with company_context(self.company):
            assert not FiscalYear.objects.exists()
            self.ledger = {
                code: services.create_account(code=code, name=name, user=self.user)
                for code, name in LEDGER.items()
            }
            if first_year is not None:
                services.create_fiscal_year(start_date=d(first_year, 1, 1), user=self.user)

    def period(self, date):
        with company_context(self.company):
            return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)

    def post(self, date):
        with company_context(self.company):
            return simple_entry(self.user, self.ledger["601"], self.ledger["571"], date=date)

    def change(self, date, status):
        with company_context(self.company):
            return services.change_period_status(self.period(date), status=status, user=self.user)

    def entries(self):
        with company_context(self.company):
            return JournalEntry.objects.count()


def _hold(first, second, *, second_waits=True):
    """``first`` se ejecuta y retiene su transacción; ``second`` empieza mientras. Si
    ``second_waits``, comprueba que ``second`` queda esperando un bloqueo hasta que
    ``first`` confirma. Devuelve los resultados de ambos."""
    done, release = threading.Event(), threading.Event()

    def holding():
        from django.db import transaction

        with transaction.atomic():
            value = first()
            done.set()
            assert release.wait(TIMEOUT)
        return value

    t1, r1 = _in_thread(holding)
    try:
        assert done.wait(TIMEOUT)
        t2, r2 = _in_thread(second)
        if second_waits:
            assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
            assert t2.is_alive()
        else:
            t2.join(TIMEOUT)
    finally:
        release.set()
    _join(t1, t2)
    return r1, r2


def test_locking_waits_for_an_entry_in_progress_in_the_period(unblocked):
    env = Env()
    r1, r2 = _hold(lambda: env.post(d(2023, 3, 10)), lambda: env.change(d(2023, 3, 1), "locked"))
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    # El asiento se confirmó antes del bloqueo; después ya no se puede contabilizar.
    assert env.entries() == 1
    assert env.period(d(2023, 3, 1)).status == PeriodStatus.LOCKED
    with pytest.raises(AccountingError, match="está bloqueado"):
        env.post(d(2023, 3, 11))


def test_posting_waits_for_a_lock_in_progress_and_then_is_rejected(unblocked):
    env = Env()
    r1, r2 = _hold(lambda: env.change(d(2023, 3, 1), "locked"), lambda: env.post(d(2023, 3, 10)))
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "está bloqueado" in str(r2["error"])
    assert env.entries() == 0


def test_closing_waits_for_an_entry_in_progress_and_then_rejects_new_ones(unblocked):
    env = Env()
    r1, r2 = _hold(lambda: env.post(d(2023, 1, 10)), lambda: env.change(d(2023, 1, 1), "closed"))
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert env.entries() == 1
    assert env.period(d(2023, 1, 1)).status == PeriodStatus.CLOSED
    with pytest.raises(AccountingError, match="está cerrado"):
        env.post(d(2023, 1, 11))


def test_entries_in_other_periods_do_not_wait_for_a_lock(unblocked):
    env = Env()
    r1, r2 = _hold(
        lambda: env.change(d(2023, 3, 1), "locked"),
        lambda: env.post(d(2023, 4, 10)),
        second_waits=False,
    )
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert env.entries() == 1


def test_sql_status_change_waits_for_an_entry_inserted_by_sql(unblocked):
    """Lo mismo sin el servicio: el trigger del asiento bloquea el periodo FOR SHARE y el
    UPDATE del estado espera."""
    env = Env()
    march = env.period(d(2023, 3, 1))

    def insert_entry():
        with company_context(env.company):
            entry_id = raw_entry(env.company.pk, env.user.pk, year=2023, date="2023-03-10")
            raw_line(env.company.pk, entry_id, 1, env.ledger["601"].pk, debit="100")
            raw_line(env.company.pk, entry_id, 2, env.ledger["571"].pk, credit="100")
        return entry_id

    def lock_by_sql():
        from django.db import transaction

        with transaction.atomic(), company_context(env.company):
            sql(
                "UPDATE accounting_accountingperiod SET status = 'locked', "
                "status_changed_by_id = %s WHERE id = %s",
                [env.user.pk, march.pk],
            )

    r1, r2 = _hold(insert_entry, lock_by_sql)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert env.entries() == 1
    assert env.period(d(2023, 3, 1)).status == PeriodStatus.LOCKED


def test_sql_entry_waits_for_a_sql_lock_and_then_is_rejected(unblocked):
    env = Env()
    march = env.period(d(2023, 3, 1))

    def lock_by_sql():
        with company_context(env.company):
            sql(
                "UPDATE accounting_accountingperiod SET status = 'locked', "
                "status_changed_by_id = %s WHERE id = %s",
                [env.user.pk, march.pk],
            )

    def insert_entry():
        from django.db import transaction

        with transaction.atomic(), company_context(env.company):
            entry_id = raw_entry(env.company.pk, env.user.pk, year=2023, date="2023-03-10")
            raw_line(env.company.pk, entry_id, 1, env.ledger["601"].pk, debit="100")
            raw_line(env.company.pk, entry_id, 2, env.ledger["571"].pk, credit="100")

    r1, r2 = _hold(lock_by_sql, insert_entry)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), DatabaseError), r2
    assert getattr(r2["error"].__cause__, "sqlstate", None) == "23514"
    assert env.entries() == 0


def test_closing_a_period_while_the_previous_close_is_uncommitted_is_refused(unblocked):
    """El cierre de febrero no ve el de enero sin confirmar: se rechaza (lado seguro), y
    no espera (no comparten bloqueo)."""
    env = Env()
    r1, r2 = _hold(
        lambda: env.change(d(2023, 1, 1), "closed"),
        lambda: env.change(d(2023, 2, 1), "closed"),
        second_waits=False,
    )
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert env.period(d(2023, 1, 1)).status == PeriodStatus.CLOSED
    assert env.period(d(2023, 2, 1)).status == PeriodStatus.OPEN
    # Ya confirmado el de enero, febrero se puede cerrar.
    env.change(d(2023, 2, 1), "closed")


def test_two_concurrent_first_years_cannot_both_be_created(unblocked):
    """Dos altas del primer ejercicio a la vez: la segunda espera al bloqueo de la empresa
    y después ve el primero, así que la rechaza."""
    env = Env(first_year=None)

    def create(start):
        def run():
            with company_context(env.company):
                return services.create_fiscal_year(start_date=start, user=env.user)

        return run

    r1, r2 = _hold(create(d(2023, 1, 1)), create(d(2023, 5, 1)))
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "debe empezar el 2024-01-01" in str(r2["error"])
    with company_context(env.company):
        assert list(FiscalYear.objects.values_list("start_date", flat=True)) == [d(2023, 1, 1)]


def test_two_concurrent_next_years_create_only_one(unblocked):
    env = Env()

    def create():
        with company_context(env.company):
            return services.create_fiscal_year(start_date=d(2024, 1, 1), user=env.user)

    r1, r2 = _hold(create, create)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    with company_context(env.company):
        assert FiscalYear.objects.count() == 2
        assert AccountingPeriod.objects.count() == 24


def test_posting_waits_for_a_fiscal_year_being_created_and_then_succeeds(unblocked):
    """Crear el ejercicio bloquea la empresa; el asiento espera y, al confirmarse el
    ejercicio, contabiliza en su periodo."""
    env = Env(first_year=None)

    def create():
        with company_context(env.company):
            return services.create_fiscal_year(start_date=d(2023, 1, 1), user=env.user)

    r1, r2 = _hold(create, lambda: env.post(d(2023, 6, 1)))
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert env.entries() == 1
