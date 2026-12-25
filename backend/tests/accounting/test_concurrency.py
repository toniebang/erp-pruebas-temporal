"""Concurrencia real: varios hilos, cada uno con su conexión y su transacción.

No se puede usar ``transactional_db`` (el vaciado usa TRUNCATE, prohibido al rol de la
aplicación). En su lugar, un fixture de módulo crea y CONFIRMA una empresa propia, con
nombre único, que no se borra: la base de pruebas se destruye al final de la sesión.
Las pruebas de este módulo no usan la transacción de pytest-django; cada una usa un año
(pasado: no se admiten fechas futuras) o unas cuentas distintas para no interferir con
las demás.
"""

import datetime
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection

from apps.accounting import services
from apps.accounting.models import Account, JournalEntry, JournalEntryLine, Sequence
from apps.accounting.services import AccountingError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import LEDGER
from .helpers import D, raw_entry, raw_line, reverse_entry, series_key, simple_entry, sql

TIMEOUT = 30


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    """La marca django_db hace que pytest-django cree la base de pruebas aunque este
    módulo se ejecute solo (sus demás pruebas no la llevan: confirman datos)."""
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture(scope="module")
def shared(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        company = Company.all_objects.create(name=f"Concurrencia {tag}")
        user = User.objects.create_user(f"concurrencia-{tag}@example.com", "x")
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


def _in_thread(fn):
    """Lanza fn en un hilo con su propia conexión, que se cierra al terminar."""
    outcome = {}

    def run():
        try:
            outcome["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            outcome["error"] = exc
        finally:
            connection.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def _join(*threads):
    for thread in threads:
        thread.join(TIMEOUT)
        assert not thread.is_alive(), "Un hilo no terminó a tiempo (¿bloqueo?)."


def _sessions_waiting_on_lock():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock' "
            "AND pid <> pg_backend_pid()"
        )
        return cursor.fetchone()[0]


def _wait_until(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _post(shared, date, debit="601", credit="571"):
    with company_context(shared.company):
        return simple_entry(
            shared.user, shared.ledger[debit], shared.ledger[credit], date=date
        ).sequence_number


def _post_on(shared, account, date):
    with company_context(shared.company):
        return simple_entry(shared.user, account, shared.ledger["571"], date=date).sequence_number


def _new_account(shared, code):
    with company_context(shared.company):
        return services.create_account(code=code, name=f"Cuenta {code}", user=shared.user)


# --------------------------------------------------------------------------- numeración


def test_concurrent_entry_waits_for_the_first_transaction_and_takes_the_next_number(
    shared, unblocked
):
    date = datetime.date(2020, 6, 1)
    first_posted, release = threading.Event(), threading.Event()

    def first():
        with company_context(shared.company):
            entry = simple_entry(shared.user, shared.ledger["601"], shared.ledger["571"], date=date)
            first_posted.set()
            assert release.wait(TIMEOUT)
        return entry.sequence_number

    t1, r1 = _in_thread(first)
    try:
        assert first_posted.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _post(shared, date))
        # El segundo hilo debe quedar bloqueado por el contador del primero.
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert (r1["value"], r2["value"]) == (1, 2)


def test_many_concurrent_entries_get_distinct_consecutive_numbers_without_gaps(shared, unblocked):
    date = datetime.date(2021, 6, 1)
    n_threads, per_thread = 4, 5
    barrier = threading.Barrier(n_threads)

    def worker():
        barrier.wait(TIMEOUT)
        return [_post(shared, date) for _ in range(per_thread)]

    started = [_in_thread(worker) for _ in range(n_threads)]
    _join(*(t for t, _ in started))
    errors = [o["error"] for _, o in started if "error" in o]
    assert errors == []
    numbers = sorted(n for _, o in started for n in o["value"])
    assert numbers == list(range(1, n_threads * per_thread + 1))

    with company_context(shared.company):
        stored = list(
            JournalEntry.objects.filter(year=2021)
            .order_by("sequence_number")
            .values_list("sequence_number", flat=True)
        )
        assert stored == numbers
        assert Sequence.objects.get(key=series_key(2021)).last_value == len(numbers)


def test_concurrent_rolled_back_entry_does_not_leave_a_gap(shared, unblocked):
    """Un hilo toma un número y deshace su transacción mientras otro espera: el que
    espera recibe ese mismo número."""
    date = datetime.date(2022, 6, 1)
    taken, release = threading.Event(), threading.Event()

    class Abort(Exception):
        pass

    def aborting():
        with company_context(shared.company):
            number = simple_entry(
                shared.user, shared.ledger["601"], shared.ledger["571"], date=date
            ).sequence_number
            taken.set()
            assert release.wait(TIMEOUT)
            raise Abort(number)

    t1, r1 = _in_thread(aborting)
    try:
        assert taken.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _post(shared, date))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    assert isinstance(r1.get("error"), Abort) and r1["error"].args == (1,)
    assert r2.get("value") == 1, r2


# --------------------------------------------------------------------------- reversión


@pytest.mark.parametrize("partial", [False, True])
def test_concurrent_double_reversal_lets_only_one_succeed(shared, unblocked, partial):
    allocations = {1: D("200"), 2: D("200")} if partial else None

    def correct():
        return reverse_entry(original, date=date, user=shared.user, allocations=allocations)

    date = datetime.date(2023, 6, 1)
    original_number = _post(shared, date)
    with company_context(shared.company):
        original = JournalEntry.objects.get(year=2023, sequence_number=original_number)

    reversed_once, release = threading.Event(), threading.Event()

    def first():
        with company_context(shared.company):
            rev = correct()
            reversed_once.set()
            assert release.wait(TIMEOUT)
        return rev.sequence_number

    def second():
        with company_context(shared.company):
            return correct().sequence_number

    t1, r1 = _in_thread(first)
    try:
        assert reversed_once.wait(TIMEOUT)
        t2, r2 = _in_thread(second)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    assert r1.get("value") == original_number + 1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    if partial:
        assert "saldo ha cambiado" in str(r2["error"])
    with company_context(shared.company):
        assert JournalEntry.objects.filter(reversal_of=original).count() == 1
        # El número que tomó la reversión fallida quedó libre: sin huecos.
        assert _post(shared, date) == original_number + 2


# --------------------------------------------------------------------------- cuentas hoja


def _account_has_lines_and_children(shared, code):
    with company_context(shared.company):
        account = Account.objects.get(code=code)
        has_lines = JournalEntryLine.objects.filter(account=account).exists()
        has_children = Account.objects.filter(parent=account).exists()
    return has_lines, has_children


def test_concurrent_subaccount_and_posting_never_leave_movements_on_a_parent_account(
    shared, unblocked
):
    """Regla: una cuenta con movimientos no admite subcuentas, y una cuenta con
    subcuentas no admite movimientos. Un hilo contabiliza en 609 (sin confirmar) mientras
    otro crea la subcuenta 6091; al terminar, 609 no puede tener ambas cosas."""
    leaf = _new_account(shared, "609")
    posted, release = threading.Event(), threading.Event()

    def posting():
        with company_context(shared.company):
            simple_entry(shared.user, leaf, shared.ledger["571"], date=datetime.date(2024, 1, 1))
            posted.set()
            assert release.wait(TIMEOUT)

    t1, r1 = _in_thread(posting)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _new_account(shared, "6091"))
        # El segundo termina o queda esperando a un bloqueo; ambas cosas son válidas.
        assert _wait_until(lambda: not t2.is_alive() or _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    has_lines, has_children = _account_has_lines_and_children(shared, "609")
    assert not (has_lines and has_children), (
        f"La cuenta 609 quedó con movimientos y con subcuentas: posting={r1}, subcuenta={r2}"
    )


def test_concurrent_posting_and_subaccount_never_leave_movements_on_a_parent_account(
    shared, unblocked
):
    """Orden inverso: un hilo crea la subcuenta 6081 (sin confirmar) mientras otro
    contabiliza en 608."""
    leaf = _new_account(shared, "608")
    created, release = threading.Event(), threading.Event()

    def subaccount():
        with company_context(shared.company):
            services.create_account(code="6081", name="Hija", user=shared.user)
            created.set()
            assert release.wait(TIMEOUT)

    t1, r1 = _in_thread(subaccount)
    try:
        assert created.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _post_on(shared, leaf, datetime.date(2025, 1, 1)))
        assert _wait_until(lambda: not t2.is_alive() or _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    has_lines, has_children = _account_has_lines_and_children(shared, "608")
    assert not (has_lines and has_children), (
        f"La cuenta 608 quedó con movimientos y con subcuentas: subcuenta={r1}, posting={r2}"
    )


# --------------------------------------------------- moneda base frente a contabilizar


def _fresh_company():
    """Empresa confirmada y sin asientos (cada prueba cambia su moneda base)."""
    tag = uuid.uuid4().hex[:10]
    company = Company.all_objects.create(name=f"Moneda {tag}")
    user = User.objects.create_user(f"moneda-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    with company_context(company):
        ledger = {
            code: services.create_account(code=code, name=name, user=user)
            for code, name in LEDGER.items()
        }
    return SimpleNamespace(company=company, user=user, ledger=ledger)


def _currency_and_entries(env):
    env.company.refresh_from_db()
    with company_context(env.company):
        return env.company.base_currency, JournalEntry.objects.count()


def test_currency_change_by_service_waits_for_entry_in_progress(unblocked):
    env = _fresh_company()
    posted, release = threading.Event(), threading.Event()

    def post_entry():
        with company_context(env.company):
            simple_entry(env.user, env.ledger["601"], env.ledger["571"])
            posted.set()
            assert release.wait(TIMEOUT)

    def change_currency():
        with company_context(env.company):
            services.change_base_currency(currency="EUR", user=env.user)

    t1, r1 = _in_thread(post_entry)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(change_currency)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert _currency_and_entries(env) == ("XAF", 1)


def test_currency_change_by_sql_waits_for_entry_inserted_by_sql(unblocked):
    """Sin el servicio: el trigger BEFORE INSERT del asiento bloquea la empresa, así que
    el UPDATE de la moneda espera y después su trigger ve el asiento."""
    env = _fresh_company()
    posted, release = threading.Event(), threading.Event()

    def post_entry_sql():
        with company_context(env.company):
            entry_id = raw_entry(env.company.pk, env.user.pk, year=2024, date="2024-01-10")
            raw_line(env.company.pk, entry_id, 1, env.ledger["601"].pk, debit="100")
            raw_line(env.company.pk, entry_id, 2, env.ledger["571"].pk, credit="100")
            posted.set()
            assert release.wait(TIMEOUT)

    def change_currency_sql():
        # RLS de core_company: solo se puede modificar la empresa activa.
        with company_context(env.company):
            sql(
                "UPDATE core_company SET base_currency = 'EUR' WHERE id = %s",
                [env.company.pk],
            )

    t1, r1 = _in_thread(post_entry_sql)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(change_currency_sql)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El UPDATE no esperó."
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert getattr(r2.get("error"), "__cause__", None) is not None, r2
    assert r2["error"].__cause__.sqlstate == "23514"
    assert _currency_and_entries(env) == ("XAF", 1)


# ------------------------------------------------ desactivar frente a contabilizar


def test_deactivation_waits_for_posting_in_progress_and_sees_its_balance(unblocked):
    """Un asiento en curso sobre la cuenta (FOR SHARE) hace esperar a la desactivación
    (FOR UPDATE); al terminar, esta ve el saldo ya confirmado y la rechaza."""
    env = _fresh_company()
    posted, release = threading.Event(), threading.Event()

    def post_entry():
        with company_context(env.company):
            simple_entry(env.user, env.ledger["601"], env.ledger["571"])
            posted.set()
            assert release.wait(TIMEOUT)

    def deactivate():
        with company_context(env.company):
            services.set_account_active(env.ledger["601"], is_active=False, user=env.user)

    t1, r1 = _in_thread(post_entry)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(deactivate)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "No esperó al asiento."
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "tiene saldo" in str(r2["error"])
    with company_context(env.company):
        assert Account.objects.get(pk=env.ledger["601"].pk).is_active


# ------------------------------------- revertir frente a desactivar (opción b del usuario)


def test_reversal_waits_for_deactivation_and_then_refuses_to_leave_a_balance(unblocked):
    """La desactivación en curso (FOR UPDATE) hace esperar a la reversión (FOR SHARE);
    después la reversión ve la cuenta desactivada y no le deja saldo."""
    env = _fresh_company()
    with company_context(env.company):
        first = simple_entry(env.user, env.ledger["521"], env.ledger["571"], amount="300")
        simple_entry(env.user, env.ledger["571"], env.ledger["521"], amount="300")
    deactivated, release = threading.Event(), threading.Event()

    def deactivate():
        with company_context(env.company):
            services.set_account_active(env.ledger["521"], is_active=False, user=env.user)
            deactivated.set()
            assert release.wait(TIMEOUT)

    def reverse():
        with company_context(env.company):
            reverse_entry(first, date=first.date, user=env.user)

    t1, r1 = _in_thread(deactivate)
    try:
        assert deactivated.wait(TIMEOUT)
        t2, r2 = _in_thread(reverse)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "No esperó."
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "desactivada con saldo -300" in str(r2["error"])
    with company_context(env.company):
        assert not JournalEntry.objects.filter(reversal_of=first).exists()


# --------------------------------------------------------------------------- diarios


def test_journal_deactivation_waits_for_entry_in_progress_and_then_blocks_new_ones(
    shared, unblocked
):
    """El asiento bloquea su diario FOR SHARE (servicio y trigger); desactivarlo
    (FOR UPDATE) espera a que se confirme, y los asientos posteriores lo ven desactivado."""
    code = "C" + uuid.uuid4().hex[:4].upper()
    with company_context(shared.company):
        journal = services.create_journal(code=code, name="Concurrencia", user=shared.user)
    date = datetime.date(2019, 6, 1)
    posted, release = threading.Event(), threading.Event()

    def post_entry():
        with company_context(shared.company):
            entry = simple_entry(
                shared.user, shared.ledger["601"], shared.ledger["571"], date=date, journal=journal
            )
            posted.set()
            assert release.wait(TIMEOUT)
        return entry.sequence_number

    def deactivate():
        with company_context(shared.company):
            services.set_journal_active(journal, is_active=False, user=shared.user)

    t1, r1 = _in_thread(post_entry)
    try:
        assert posted.wait(TIMEOUT)
        t2, r2 = _in_thread(deactivate)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    assert r1.get("value") == 1, r1
    assert "error" not in r2, r2
    with company_context(shared.company):
        with pytest.raises(AccountingError, match="desactivado"):
            simple_entry(
                shared.user, shared.ledger["601"], shared.ledger["571"], date=date, journal=journal
            )
        assert JournalEntry.objects.filter(journal=journal).count() == 1
