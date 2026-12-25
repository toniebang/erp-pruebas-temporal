"""Concurrencia adversarial de terceros (función 5), con conexiones reales:

- desactivar con saldo cero (D-062) mientras un asiento o una reversión en curso cambian
  el saldo del tercero;
- editar contra desactivar (en los dos órdenes);
- dos altas simultáneas con el mismo NIF;
- sin interbloqueos entre los bloqueos de terceros y los ya existentes (periodo,
  desactivar cuenta, ``change_base_currency``) con varias transacciones esperando a la
  vez, en los dos órdenes.

Mismo esquema que ``test_concurrency.py``: empresa propia confirmada, con nombre único;
cada prueba usa cuentas, terceros y meses propios.
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, IntegrityError, connection

from apps.accounting import services
from apps.accounting.models import AccountingPeriod
from apps.accounting.services import AccountingError
from apps.core.models import AuditLog, Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from apps.parties.services import PartyError

from .conftest import LEDGER
from .helpers import line, post, reverse_entry
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until

DATE = datetime.date(2025, 6, 2)
LATER = datetime.date(2025, 6, 20)
DEADLOCK = "40P01"

# Varias transacciones esperan a la vez (DB_LOCK_TIMEOUT): en paralelo, sin otras pruebas
# en marcha (marca exclusive, tests/conftest.py).
pytestmark = pytest.mark.exclusive


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture(scope="module")
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        company = Company.all_objects.create(name=f"Concurrencia adversarial terceros {tag}")
        user = User.objects.create_user(f"conc-adv-terceros-{tag}@example.com", "x")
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


def _ctx(env, fn):
    def run():
        with company_context(env.company):
            return fn()

    return run


def _account(env):
    code = "4" + str(uuid.uuid4().int)[:8]
    with company_context(env.company):
        return services.create_account(
            code=code, name=f"Colectiva {code}", user=env.user, requires_party=True
        )


def _party(env, **fields):
    with company_context(env.company):
        return party_services.create_party(
            user=env.user, name=f"Tercero {uuid.uuid4().hex[:8]}", kind="company", **fields
        )


def _sale(env, account, party, amount="100", date=DATE):
    with company_context(env.company):
        return post(
            env.user,
            [line(account, debit=amount, party=party), line(env.ledger["701"], credit=amount)],
            date=date,
        )


def _collect(env, account, party, amount="100", date=DATE):
    with company_context(env.company):
        return post(
            env.user,
            [line(env.ledger["571"], debit=amount), line(account, credit=amount, party=party)],
            date=date,
        )


def _hold_many(env, first, others, *, waiting_before_others=0):
    """``first`` se ejecuta y retiene su transacción; después arrancan ``others`` (en
    orden) y todos deben quedarse esperando un bloqueo. Al soltar ``first`` todos
    terminan. Devuelve los resultados (``{"value"}`` o ``{"error"}``) en orden."""
    done, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company):
            value = first()
            done.set()
            assert release.wait(TIMEOUT)
        return value

    t1, r1 = _in_thread(holding)
    threads, results = [t1], [r1]
    try:
        assert done.wait(TIMEOUT), r1
        for n, other in enumerate(others, start=1):
            t, r = _in_thread(_ctx(env, other))
            threads.append(t)
            results.append(r)
            target = waiting_before_others + n if n > 1 else 1
            assert _wait_until(lambda t=target: _sessions_waiting_on_lock() >= t), (
                f"La transacción {n} no esperó.",
                results,
            )
        assert all(t.is_alive() for t in threads[1:]), results
    finally:
        release.set()
    _join(*threads)
    return results


def _sqlstate(error):
    return getattr(getattr(error, "__cause__", None), "sqlstate", None)


def _assert_no_deadlock(results):
    for r in results:
        error = r.get("error")
        assert not (isinstance(error, DatabaseError) and _sqlstate(error) == DEADLOCK), results
        assert not isinstance(error, AssertionError), results


# ------------------------------------------------------------ saldo cero y asientos en curso


def test_deactivation_waits_for_a_posting_and_then_sees_its_balance(env, unblocked):
    account, party = _account(env), _party(env)
    r1, r2 = _hold_many(
        env,
        lambda: _sale(env, account, party).pk,
        [lambda: party_services.set_party_active(party, is_active=False, user=env.user)],
    )
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), PartyError), r2
    assert "saldo" in str(r2["error"])
    with company_context(env.company):
        assert Party.objects.get(pk=party.pk).is_active


def test_deactivation_waits_for_the_settling_payment_and_succeeds(env, unblocked):
    account, party = _account(env), _party(env)
    _sale(env, account, party)
    r1, r2 = _hold_many(
        env,
        lambda: _collect(env, account, party).pk,
        [lambda: party_services.set_party_active(party, is_active=False, user=env.user)],
    )
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        assert not Party.objects.get(pk=party.pk).is_active


def test_deactivation_waits_for_a_reversal_that_reopens_the_balance(env, unblocked):
    account, party = _account(env), _party(env)
    _sale(env, account, party)
    payment = _collect(env, account, party)

    def reverse_payment():
        with company_context(env.company):
            return reverse_entry(payment, date=LATER, user=env.user).pk

    r1, r2 = _hold_many(
        env,
        reverse_payment,
        [lambda: party_services.set_party_active(party, is_active=False, user=env.user)],
    )
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), PartyError), r2


def test_reversal_waits_for_a_deactivation_and_is_rejected(env, unblocked):
    """Saldada y desactivada mientras la reversión del cobro espera: al continuar ve el
    tercero desactivado y que lo dejaría con saldo."""
    account, party = _account(env), _party(env)
    _sale(env, account, party)
    payment = _collect(env, account, party)

    def reverse_payment():
        return reverse_entry(payment, date=LATER, user=env.user)

    r1, r2 = _hold_many(
        env,
        lambda: party_services.set_party_active(party, is_active=False, user=env.user),
        [reverse_payment],
    )
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "desactivado" in str(r2["error"])


# ------------------------------------------------------------ editar contra desactivar


def test_edit_and_deactivate_serialize_and_both_apply(env, unblocked):
    party = _party(env)
    r1, r2 = _hold_many(
        env,
        lambda: party_services.edit_party(party, user=env.user, city="Bata"),
        [lambda: party_services.set_party_active(party, is_active=False, user=env.user)],
    )
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        fresh = Party.objects.get(pk=party.pk)
        assert (fresh.city, fresh.is_active) == ("Bata", False)
        logs = AuditLog.objects.filter(object_type="parties.Party", object_id=str(party.pk))
        assert logs.count() == 3  # alta, edición, desactivación


def test_deactivate_then_edit_keeps_both_changes(env, unblocked):
    party = _party(env)
    r1, r2 = _hold_many(
        env,
        lambda: party_services.set_party_active(party, is_active=False, user=env.user),
        [lambda: party_services.edit_party(party, user=env.user, notes="Editado")],
    )
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        fresh = Party.objects.get(pk=party.pk)
        assert (fresh.notes, fresh.is_active) == ("Editado", False)


def test_two_concurrent_edits_to_the_same_tax_id_leave_one(env, unblocked):
    a, b = _party(env), _party(env)
    tax_id = "EDT" + uuid.uuid4().hex[:8].upper()
    r1, r2 = _hold_many(
        env,
        lambda: party_services.edit_party(a, user=env.user, tax_id=tax_id),
        [lambda: party_services.edit_party(b, user=env.user, tax_id=tax_id)],
    )
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), IntegrityError), r2
    with company_context(env.company):
        assert Party.objects.filter(tax_id=tax_id).count() == 1


# ------------------------------------------------------------ altas simultáneas


def test_two_concurrent_creates_with_the_same_tax_id_leave_one(env, unblocked):
    tax_id = "DUP" + uuid.uuid4().hex[:8].upper()
    r1, r2 = _hold_many(
        env,
        lambda: _party(env, tax_id=tax_id).pk,
        [lambda: _party(env, tax_id=tax_id.lower())],
    )
    assert "error" not in r1, r1
    error = r2.get("error")
    assert isinstance(error, IntegrityError), r2
    assert _sqlstate(error) == "23505"
    with company_context(env.company):
        assert Party.objects.filter(tax_id=tax_id).count() == 1


# ------------------------------------------------------------ sin interbloqueos


def _period(env, date):
    with company_context(env.company):
        return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


def _same_currency(env):
    """Toma el bloqueo exclusivo de la empresa sin cambiar nada (misma moneda)."""
    with company_context(env.company):
        currency = Company.all_objects.get(pk=env.company.pk).base_currency
    return lambda: services.change_base_currency(currency=currency, user=env.user)


def test_posting_holding_locks_blocks_everyone_without_deadlock(env, unblocked):
    """El asiento retiene empresa, periodo, cuenta y tercero (FOR SHARE). Esperan a la
    vez: desactivar el tercero, bloquear el periodo, desactivar la cuenta y el cambio de
    moneda base. Al terminar el asiento, ninguno acaba en interbloqueo."""
    day = datetime.date(2023, 8, 10)
    account, party = _account(env), _party(env)
    period = _period(env, day)
    results = _hold_many(
        env,
        lambda: _sale(env, account, party, date=day).pk,
        [
            lambda: party_services.set_party_active(party, is_active=False, user=env.user),
            lambda: services.lock_period(period, user=env.user),
            lambda: services.set_account_active(account, is_active=False, user=env.user),
            _same_currency(env),
        ],
    )
    _assert_no_deadlock(results)
    posting, deactivate_party, lock, deactivate_account, currency = results
    assert "error" not in posting, posting
    assert isinstance(deactivate_party.get("error"), PartyError)  # saldo
    assert "error" not in lock, lock
    assert isinstance(deactivate_account.get("error"), AccountingError)  # saldo
    assert "error" not in currency, currency


def test_party_deactivation_blocking_a_posting_that_blocks_others_has_no_deadlock(env, unblocked):
    """Orden inverso: la desactivación retiene el tercero; el asiento espera en el
    tercero con empresa, periodo y cuenta ya bloqueados; detrás esperan bloquear el
    periodo, desactivar la cuenta y el cambio de moneda base."""
    day = datetime.date(2023, 9, 12)
    account, party = _account(env), _party(env)
    period = _period(env, day)
    results = _hold_many(
        env,
        lambda: party_services.set_party_active(party, is_active=False, user=env.user),
        [
            lambda: _sale(env, account, party, date=day),
            lambda: services.lock_period(period, user=env.user),
            lambda: services.set_account_active(account, is_active=False, user=env.user),
            _same_currency(env),
        ],
    )
    _assert_no_deadlock(results)
    deactivate_party, posting, lock, deactivate_account, currency = results
    assert "error" not in deactivate_party, deactivate_party
    assert isinstance(posting.get("error"), AccountingError), posting
    assert "desactivado" in str(posting["error"])
    for r in (lock, deactivate_account, currency):
        assert "error" not in r, r


def test_requires_party_flip_and_party_deactivation_in_parallel_have_no_deadlock(env, unblocked):
    """El asiento retiene cuenta y tercero; esperan a la vez quitar ``requires_party`` a
    la cuenta y desactivar el tercero. Ambos fallan por las líneas confirmadas."""
    account, party = _account(env), _party(env)
    results = _hold_many(
        env,
        lambda: _sale(env, account, party).pk,
        [
            lambda: services.set_account_requires_party(
                account, requires_party=False, user=env.user
            ),
            lambda: party_services.set_party_active(party, is_active=False, user=env.user),
        ],
    )
    _assert_no_deadlock(results)
    _, unrequire, deactivate = results
    assert isinstance(unrequire.get("error"), AccountingError), unrequire
    assert isinstance(deactivate.get("error"), PartyError), deactivate
