"""Número de registro por ejercicio con contabilizaciones concurrentes (migración 0021).

Como ``test_concurrency.py``: hilos con su propia conexión y una empresa propia,
CONFIRMADA (no se puede usar ``transactional_db``: el vaciado usa TRUNCATE). Cada prueba
usa años distintos para no interferir con las demás.
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection

from apps.accounting import services
from apps.accounting.models import JournalEntry
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import LEDGER
from .helpers import simple_entry

TIMEOUT = 60
THREADS = 6


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture(scope="module")
def shared(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        company = Company.all_objects.create(name=f"Registro concurrente {tag}")
        user = User.objects.create_user(f"registro-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            ledger = {
                code: services.create_account(code=code, name=name, user=user)
                for code, name in LEDGER.items()
            }
    return SimpleNamespace(company=company, user=user, ledger=ledger)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _run_concurrently(shared, dates):
    barrier = threading.Barrier(len(dates))
    results, errors = [], []

    def work(date):
        try:
            barrier.wait(TIMEOUT)
            with company_context(shared.company):
                entry = simple_entry(
                    shared.user, shared.ledger["601"], shared.ledger["571"], date=date
                )
            results.append(entry.pk)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(d,), daemon=True) for d in dates]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT)
        assert not thread.is_alive(), "Un hilo no terminó a tiempo (¿bloqueo?)."
    assert errors == []
    return results


def _numbers(shared, ids):
    with company_context(shared.company):
        return list(
            JournalEntry.objects.filter(pk__in=ids)
            .order_by("posting_number")
            .values_list("date__year", "registration_number", "posting_number")
        )


def test_concurrent_postings_in_one_fiscal_year_have_no_gaps(shared, unblocked):
    ids = _run_concurrently(shared, [datetime.date(2020, 6, 1)] * THREADS)
    rows = _numbers(shared, ids)
    assert sorted(r[1] for r in rows) == list(range(1, THREADS + 1))
    # Mismo orden en las dos series: la global serializa las contabilizaciones.
    assert [r[1] for r in rows] == sorted(r[1] for r in rows)


def test_concurrent_postings_in_two_fiscal_years_restart_each_series(shared, unblocked):
    dates = [datetime.date(2021, 3, 1), datetime.date(2022, 3, 1)] * (THREADS // 2)
    before = _max_posting(shared)
    ids = _run_concurrently(shared, dates)
    rows = _numbers(shared, ids)
    for year in (2021, 2022):
        numbers = [r[1] for r in rows if r[0] == year]
        assert numbers == list(range(1, THREADS // 2 + 1))
    assert [r[2] for r in rows] == list(range(before + 1, before + THREADS + 1))


def _max_posting(shared):
    with company_context(shared.company):
        return max(JournalEntry.objects.values_list("posting_number", flat=True), default=0)
