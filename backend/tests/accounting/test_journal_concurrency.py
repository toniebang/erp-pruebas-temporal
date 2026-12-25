"""Concurrencia real de la numeración por diario y de la creación de diarios.

Mismo esquema que test_concurrency.py (hilos con su propia conexión y transacción,
empresa propia confirmada con nombre único; la base de pruebas se destruye al final).
Cada prueba crea sus propios diarios, con código único, para no interferir.
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import IntegrityError, connection

from apps.accounting import services
from apps.accounting.models import Journal, JournalEntry, Sequence
from apps.accounting.services import AccountingError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import LEDGER
from .helpers import series_key, simple_entry
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture(scope="module")
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        company = Company.all_objects.create(name=f"Concurrencia diarios {tag}")
        user = User.objects.create_user(f"concurrencia-diarios-{tag}@example.com", "x")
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


def _code():
    return "J" + uuid.uuid4().hex[:4].upper()


def _journal(env):
    with company_context(env.company):
        return services.create_journal(code=_code(), name="Concurrencia", user=env.user)


def _post(env, journal, date):
    with company_context(env.company):
        return simple_entry(
            env.user, env.ledger["601"], env.ledger["571"], date=date, journal=journal
        ).sequence_number


def _stored(env, journal, year):
    with company_context(env.company):
        numbers = list(
            JournalEntry.objects.filter(journal=journal, year=year)
            .order_by("sequence_number")
            .values_list("sequence_number", flat=True)
        )
        last = Sequence.objects.filter(key=series_key(year, journal.pk)).first()
    return numbers, (last.last_value if last else None)


class Abort(Exception):
    pass


def test_concurrent_entries_in_two_journals_get_independent_gapless_series(env, unblocked):
    """Hilos que contabilizan a la vez en dos diarios nuevos (primera serie de cada uno),
    algunos deshaciendo su transacción tras numerar: cada diario queda 1..n sin huecos."""
    j1, j2 = _journal(env), _journal(env)
    date = datetime.date(2026, 2, 1)
    n_threads, per_thread = 6, 4
    barrier = threading.Barrier(n_threads)

    def worker(i):
        journal = j1 if i % 2 == 0 else j2
        barrier.wait(TIMEOUT)
        done = []
        for k in range(per_thread):
            if k == 1:  # una por hilo: numera y se deshace
                try:
                    with company_context(env.company):
                        simple_entry(
                            env.user, env.ledger["601"], env.ledger["571"],
                            date=date, journal=journal,
                        )  # fmt: skip
                        raise Abort
                except Abort:
                    continue
            done.append(_post(env, journal, date))
        return done

    started = [_in_thread(lambda i=i: worker(i)) for i in range(n_threads)]
    _join(*(t for t, _ in started))
    assert [o["error"] for _, o in started if "error" in o] == []
    expected = (n_threads // 2) * (per_thread - 1)
    for journal in (j1, j2):
        numbers, last = _stored(env, journal, 2026)
        assert numbers == list(range(1, expected + 1))
        assert last == expected


def _hold_then_post(env, first, second):
    """``first`` contabiliza y retiene su transacción; ``second`` contabiliza mientras.
    Devuelve los asientos de ambos (diario, año, número, número de registro)."""
    posted, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company):
            entry = first()
            posted.set()
            assert release.wait(TIMEOUT)
        return entry

    def other():
        with company_context(env.company):
            return second()

    t1, r1 = _in_thread(holding)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(other)
        # El número de contabilización es común a toda la empresa (migración 0021): el
        # segundo asiento espera al primero aunque sea de otro diario o de otro ejercicio.
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    return r1["value"], r2["value"]


def test_entry_in_another_journal_waits_for_the_registration_number(env, unblocked):
    j1, j2 = _journal(env), _journal(env)
    date = datetime.date(2026, 1, 15)
    e1, e2 = _hold_then_post(
        env,
        lambda: simple_entry(env.user, env.ledger["601"], env.ledger["571"], date=date, journal=j1),
        lambda: simple_entry(env.user, env.ledger["601"], env.ledger["571"], date=date, journal=j2),
    )
    # Cada diario conserva su serie; el registro (mismo ejercicio) es consecutivo.
    assert (e1.sequence_number, e2.sequence_number) == (1, 1)
    assert e2.registration_number == e1.registration_number + 1
    assert e2.posting_number == e1.posting_number + 1


def test_entry_in_another_year_of_the_same_journal_waits_and_keeps_its_own_series(env, unblocked):
    """Cambio de año: series de 2025 y 2026 independientes, también las del número de
    registro (por ejercicio, 0021); la de contabilización, común."""
    journal = _journal(env)
    e1, e2 = _hold_then_post(
        env,
        lambda: simple_entry(
            env.user,
            env.ledger["601"],
            env.ledger["571"],
            date=datetime.date(2025, 12, 31),
            journal=journal,
        ),  # fmt: skip
        lambda: simple_entry(
            env.user,
            env.ledger["601"],
            env.ledger["571"],
            date=datetime.date(2026, 1, 1),
            journal=journal,
        ),  # fmt: skip
    )
    assert (e1.sequence_number, e2.sequence_number) == (1, 1)
    assert e2.posting_number == e1.posting_number + 1
    assert e1.fiscal_year_id != e2.fiscal_year_id
    assert _stored(env, journal, 2025) == ([1], 1)
    assert _stored(env, journal, 2026) == ([1], 1)


def test_concurrent_first_entries_of_a_new_series_wait_and_number_one_then_two(env, unblocked):
    """Dos transacciones abren a la vez la misma serie nueva (INSERT ... ON CONFLICT
    sobre una fila que aún no existe): la segunda espera y recibe el 2."""
    journal = _journal(env)
    date = datetime.date(2024, 5, 5)
    posted, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company):
            number = simple_entry(
                env.user, env.ledger["601"], env.ledger["571"], date=date, journal=journal
            ).sequence_number
            posted.set()
            assert release.wait(TIMEOUT)
        return number

    t1, r1 = _in_thread(holding)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _post(env, journal, date))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert (r1.get("value"), r2.get("value")) == (1, 2), (r1, r2)
    assert _stored(env, journal, 2024) == ([1, 2], 2)


def test_concurrent_creation_of_the_same_journal_code_creates_only_one(env, unblocked):
    """Dos administradores crean a la vez el mismo código: uno gana; el otro falla (no
    se crean dos diarios con el mismo código, que darían números visibles repetidos)."""
    code = _code()
    created, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company):
            journal = services.create_journal(code=code, name="Primero", user=env.user)
            created.set()
            assert release.wait(TIMEOUT)
        return journal.pk

    def second():
        with company_context(env.company):
            return services.create_journal(code=code.lower(), name="Segundo", user=env.user).pk

    t1, r1 = _in_thread(holding)
    try:
        assert created.wait(TIMEOUT)
        t2, r2 = _in_thread(second)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError | IntegrityError), r2
    with company_context(env.company):
        assert Journal.objects.filter(code=code).count() == 1
