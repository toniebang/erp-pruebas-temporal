"""Concurrencia real (dos conexiones) de la contabilidad auxiliar (función 5):

- desactivar un tercero mientras se contabiliza con él (en los dos órdenes, y por SQL
  directo): el bloqueo FOR SHARE del tercero al contabilizar y el FOR NO KEY UPDATE al
  desactivarlo hacen que el segundo espere y vea el estado confirmado;
- cambiar ``requires_party`` de una cuenta mientras se contabiliza en ella (en los dos
  órdenes): el FOR UPDATE de la cuenta espera al asiento y comprueba sus líneas.

Mismo esquema que ``test_concurrency.py``: empresa propia confirmada con nombre único; cada
prueba usa cuentas y terceros propios.
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, connection

from apps.accounting import services
from apps.accounting.models import Account, JournalEntry
from apps.accounting.services import AccountingError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from apps.parties.services import PartyError

from .conftest import LEDGER
from .helpers import line, post, raw_entry, sql
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until

DATE = datetime.date(2025, 5, 2)


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture(scope="module")
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        company = Company.all_objects.create(name=f"Concurrencia terceros {tag}")
        user = User.objects.create_user(f"concurrencia-terceros-{tag}@example.com", "x")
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


def _account(env, *, requires_party):
    code = "4" + str(uuid.uuid4().int)[:8]
    with company_context(env.company):
        return services.create_account(
            code=code, name=f"Colectiva {code}", user=env.user, requires_party=requires_party
        )


def _party(env):
    with company_context(env.company):
        return party_services.create_party(
            user=env.user, name=f"Tercero {uuid.uuid4().hex[:8]}", kind="company"
        )


def _sale(env, account, party):
    return post(
        env.user,
        [line(account, debit="100", party=party), line(env.ledger["701"], credit="100")],
        date=DATE,
    )


def _hold(first, second):
    """``first`` se ejecuta y retiene su transacción; ``second`` empieza mientras y debe
    quedarse esperando un bloqueo. Al soltar ``first``, ``second`` termina. Devuelve los
    resultados (``{"value": ...}`` o ``{"error": ...}``) de ambos."""
    done, release = threading.Event(), threading.Event()

    def holding():
        with company_context(_hold.env.company):
            value = first()
            done.set()
            assert release.wait(TIMEOUT)
        return value

    def other():
        with company_context(_hold.env.company):
            return second()

    t1, r1 = _in_thread(holding)
    try:
        assert done.wait(TIMEOUT), r1
        t2, r2 = _in_thread(other)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El segundo no esperó."
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    return r1, r2


@pytest.fixture
def hold(env):
    _hold.env = env
    return _hold


def test_deactivating_a_party_waits_for_a_posting_that_uses_it(env, unblocked, hold):
    """La desactivación espera al asiento en curso (FOR SHARE del tercero) y calcula el
    saldo después, con su línea ya confirmada: lo rechaza (D-062). Sin la espera vería
    saldo cero y lo desactivaría, dejando un tercero desactivado con saldo."""
    account, party = _account(env, requires_party=True), _party(env)
    r1, r2 = hold(
        lambda: _sale(env, account, party).pk,
        lambda: party_services.set_party_active(party, is_active=False, user=env.user),
    )
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), PartyError), r2
    assert "tiene saldo en la cuenta" in str(r2["error"])
    with company_context(env.company):
        assert JournalEntry.objects.filter(pk=r1["value"]).exists()
        assert Party.objects.get(pk=party.pk).is_active


def test_posting_waits_for_a_deactivation_in_progress_and_is_rejected(env, unblocked, hold):
    account, party = _account(env, requires_party=True), _party(env)
    r1, r2 = hold(
        lambda: party_services.set_party_active(party, is_active=False, user=env.user),
        lambda: _sale(env, account, party),
    )
    assert "error" not in r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "desactivado" in str(r2["error"])


def test_raw_sql_posting_waits_for_a_deactivation_in_progress(env, unblocked, hold):
    """Por SQL directo el trigger bloquea el tercero FOR SHARE: espera a la desactivación
    y la rechaza después (23514)."""
    account, party = _account(env, requires_party=True), _party(env)

    def raw():
        company_id, user_id = env.company.pk, env.user.pk
        entry_id = raw_entry(company_id, user_id, year=DATE.year, date=DATE.isoformat())
        sql(
            "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, account_id, "
            "debit, credit, description, party_id) VALUES (%s, %s, 1, %s, 100, 0, '', %s)",
            [company_id, entry_id, account.pk, party.pk],
        )

    r1, r2 = hold(
        lambda: party_services.set_party_active(party, is_active=False, user=env.user), raw
    )
    assert "error" not in r1
    error = r2.get("error")
    assert isinstance(error, DatabaseError), r2
    assert getattr(error.__cause__, "sqlstate", None) == "23514"


def test_requiring_party_waits_for_a_posting_without_party_and_is_rejected(env, unblocked, hold):
    account = _account(env, requires_party=False)

    def posting():
        return post(
            env.user,
            [line(account, debit="100"), line(env.ledger["701"], credit="100")],
            date=DATE,
        ).pk

    r1, r2 = hold(
        posting,
        lambda: services.set_account_requires_party(account, requires_party=True, user=env.user),
    )
    assert "error" not in r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "sin tercero" in str(r2["error"])
    with company_context(env.company):
        assert Account.objects.get(pk=account.pk).requires_party is False


def test_posting_without_party_waits_for_requires_party_change_and_is_rejected(
    env, unblocked, hold
):
    account = _account(env, requires_party=False)
    r1, r2 = hold(
        lambda: services.set_account_requires_party(account, requires_party=True, user=env.user),
        lambda: post(
            env.user,
            [line(account, debit="100"), line(env.ledger["701"], credit="100")],
            date=DATE,
        ),
    )
    assert "error" not in r1
    assert isinstance(r2.get("error"), AccountingError), r2
    assert "exige un tercero" in str(r2["error"])


def test_unrequiring_party_waits_for_a_posting_with_party_and_is_rejected(env, unblocked, hold):
    account, party = _account(env, requires_party=True), _party(env)
    r1, r2 = hold(
        lambda: _sale(env, account, party).pk,
        lambda: services.set_account_requires_party(account, requires_party=False, user=env.user),
    )
    assert "error" not in r1
    assert isinstance(r2.get("error"), AccountingError), r2
    with company_context(env.company):
        assert Account.objects.get(pk=account.pk).requires_party is True
