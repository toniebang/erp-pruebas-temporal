"""Concurrencia real del storno y de la numeración por ejercicio (migración 0021):

- dos stornos simultáneos del mismo asiento (con barrera, sin orden forzado): uno solo
  gana y no queda ningún hueco en las tres series;
- contabilizaciones y stornos mezclados en dos ejercicios y dos empresas a la vez: cada
  empresa tiene su serie global y cada ejercicio la suya, sin huecos ni repetidos, y
  ninguna empresa ve ni numera con las series de la otra.

Como ``test_registration_concurrency.py``: hilos con su propia conexión y empresas
propias CONFIRMADAS (no se puede usar ``transactional_db``).
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection

from apps.accounting import services
from apps.accounting.models import JournalEntry, Sequence
from apps.accounting.services import AccountingError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import LEDGER
from .helpers import reverse_entry, simple_entry

TIMEOUT = 60


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


def _company(tag, suffix):
    company = Company.all_objects.create(name=f"Storno concurrente {suffix} {tag}")
    user = User.objects.create_user(f"storno-{suffix}-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    with company_context(company):
        ledger = {
            code: services.create_account(code=code, name=name, user=user)
            for code, name in LEDGER.items()
        }
    return SimpleNamespace(company=company, user=user, ledger=ledger)


@pytest.fixture(scope="module")
def shared(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        return SimpleNamespace(a=_company(tag, "a"), b=_company(tag, "b"))


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _run(jobs):
    """Ejecuta ``jobs`` (funciones sin argumentos) a la vez tras una barrera."""
    barrier = threading.Barrier(len(jobs))
    outcomes = [{} for _ in jobs]

    def work(job, out):
        try:
            barrier.wait(TIMEOUT)
            out["value"] = job()
        except BaseException as exc:  # noqa: BLE001
            out["error"] = exc
        finally:
            connection.close()

    threads = [
        threading.Thread(target=work, args=(job, out), daemon=True)
        for job, out in zip(jobs, outcomes, strict=True)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT)
        assert not thread.is_alive(), "Un hilo no terminó a tiempo (¿bloqueo?)."
    return outcomes


def _assert_gapless(tenant):
    """Serie global 1..n, cada ejercicio 1..m y cada (diario, año) 1..k; las secuencias
    acaban en el último número."""
    with company_context(tenant.company):
        rows = list(
            JournalEntry.objects.values_list(
                "posting_number",
                "fiscal_year_id",
                "registration_number",
                "journal_id",
                "year",
                "sequence_number",
            )
        )
        sequences = dict(Sequence.objects.values_list("key", "last_value"))
    postings = sorted(r[0] for r in rows)
    assert postings == list(range(1, len(rows) + 1))
    assert sequences[services.POSTING_SERIES] == len(rows)
    by_year, by_series = {}, {}
    for _, fy, reg, journal, year, seq in rows:
        by_year.setdefault(fy, []).append(reg)
        by_series.setdefault((journal, year), []).append(seq)
    for fy, numbers in by_year.items():
        assert sorted(numbers) == list(range(1, len(numbers) + 1)), fy
        assert sequences[services.REGISTRATION_SERIES.format(fiscal_year_id=fy)] == len(numbers)
    for (journal, year), numbers in by_series.items():
        assert sorted(numbers) == list(range(1, len(numbers) + 1))
        key = services.ENTRY_SERIES.format(journal_id=journal, year=year)
        assert sequences[key] == len(numbers)
    return rows


def test_two_simultaneous_stornos_of_the_same_entry_only_one_wins(shared, unblocked):
    tenant = shared.a
    date = datetime.date(2019, 5, 1)
    with company_context(tenant.company):
        original = simple_entry(tenant.user, tenant.ledger["601"], tenant.ledger["571"], date=date)

    def storno():
        with company_context(tenant.company):
            return reverse_entry(original, date=date, user=tenant.user).pk

    outcomes = _run([storno, storno, storno])
    won = [o["value"] for o in outcomes if "value" in o]
    lost = [o["error"] for o in outcomes if "error" in o]
    assert len(won) == 1, outcomes
    assert all(isinstance(e, AccountingError) for e in lost), lost
    assert {e.code for e in lost} == {"already_reversed"}
    with company_context(tenant.company):
        assert JournalEntry.objects.filter(reversal_of=original).count() == 1
        storno_entry = JournalEntry.objects.get(pk=won[0])
        assert all(line.is_storno for line in storno_entry.lines.all())
    _assert_gapless(tenant)


def test_postings_and_stornos_in_two_fiscal_years_and_two_companies_have_no_gaps(shared, unblocked):
    years = (datetime.date(2020, 3, 1), datetime.date(2021, 3, 1))
    # Asientos previos que se corregirán en paralelo (cada uno en su ejercicio).
    originals = {}
    for tenant in (shared.a, shared.b):
        with company_context(tenant.company):
            originals[tenant.company.pk] = [
                simple_entry(tenant.user, tenant.ledger["601"], tenant.ledger["571"], date=d)
                for d in years
            ]

    def post(tenant, date):
        def job():
            with company_context(tenant.company):
                return simple_entry(
                    tenant.user, tenant.ledger["601"], tenant.ledger["571"], date=date
                ).pk

        return job

    def storno(tenant, original, date):
        def job():
            with company_context(tenant.company):
                return reverse_entry(original, date=date, user=tenant.user).pk

        return job

    def cross_year(tenant, original):
        """Storno en otro ejercicio: se rechaza (POR VERIFICAR) y no consume números."""

        def job():
            with company_context(tenant.company), pytest.raises(AccountingError) as excinfo:
                reverse_entry(original, date=datetime.date(2021, 6, 1), user=tenant.user)
            return excinfo.value.code

        return job

    jobs = []
    for tenant in (shared.a, shared.b):
        first, second = originals[tenant.company.pk]
        jobs += [post(tenant, d) for d in years for _ in range(2)]
        jobs += [
            storno(tenant, second, datetime.date(2021, 3, 2)),
            cross_year(tenant, first),
        ]
    outcomes = _run(jobs)
    assert [o for o in outcomes if "error" in o] == []
    assert sum(o["value"] == "other_fiscal_year" for o in outcomes) == 2

    _assert_gapless(shared.a)
    rows_b = _assert_gapless(shared.b)
    # Por empresa: 2 originales + 4 asientos + 1 storno (A tiene además el asiento y el
    # storno de 2019 de la prueba anterior del módulo, si se ha ejecutado).
    assert len(rows_b) == 7
    with company_context(shared.a.company):
        assert JournalEntry.objects.filter(date__year__in=(2020, 2021)).count() == 7
    # Aislamiento: ninguna empresa ve los asientos de la otra.
    with company_context(shared.a.company):
        visible = set(JournalEntry.objects.values_list("company_id", flat=True))
    assert visible == {shared.a.company.pk}
