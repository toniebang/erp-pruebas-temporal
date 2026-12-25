"""Concurrencia real de Idempotency-Key y de la carga de la plantilla del plan.

Mismo esquema que test_concurrency.py: hilos con su propia conexión y transacción y una
empresa propia CONFIRMADA (nombre único) por módulo; la base de pruebas se destruye al
final. Cada prueba usa su propia clave y su propio concepto de asiento.

Casos de la misma clave a la vez (ver apps/core/idempotency.py, "CONCURRENCIA"):
- la primera se confirma -> la segunda, que esperaba en el índice único, repite su
  respuesta: un solo asiento;
- la primera se deshace -> la segunda continúa y crea el asiento: uno solo;
- la primera tarda más que lock_timeout -> la segunda recibe 409 y no crea nada.
"""

import json
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection
from rest_framework.response import Response
from rest_framework.test import APIClient

from apps.accounting import chart_templates, services
from apps.accounting.models import Account, JournalEntry
from apps.accounting.services import AccountingError
from apps.core import idempotency
from apps.core.models import AuditLog, Company, IdempotencyKey, Membership, Role, User
from apps.core.tenancy import company_context
from tests.conftest import access_token_for, company_host

from .conftest import LEDGER
from .helpers import DOCUMENT, od_journal, simple_entry
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until

ENDPOINT = "POST /prueba/"


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture(scope="module")
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        company = Company.all_objects.create(name=f"Idempotencia {tag}")
        user = User.objects.create_user(f"idempotencia-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            ledger = {
                code: services.create_account(code=code, name=name, user=user)
                for code, name in LEDGER.items()
            }
            od = od_journal()
    return SimpleNamespace(company=company, user=user, ledger=ledger, od=od)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


class Abort(Exception):
    pass


def _entries(env, description):
    with company_context(env.company):
        return JournalEntry.objects.filter(description=description).count()


def _call(env, key, description, *, reached=None, release=None, fail=False, lock_timeout=None):
    """Petición idempotente que crea un asiento con ``description``. Si se dan
    ``reached``/``release``, avisa tras crear el asiento y espera antes de confirmar."""

    def handler():
        entry = simple_entry(
            env.user, env.ledger["601"], env.ledger["571"], description=description
        )
        if reached is not None:
            reached.set()
            assert release.wait(TIMEOUT)
        if fail:
            raise Abort
        return Response({"id": entry.pk, "description": description}, status=201)

    with company_context(env.company):
        if lock_timeout:
            with connection.cursor() as cursor:
                cursor.execute(f"SET LOCAL lock_timeout = '{lock_timeout}'")
        return idempotency.execute(
            user=env.user,
            endpoint=ENDPOINT,
            key=key,
            payload={"description": description},
            handler=handler,
        )


def _first_holds_second_waits(env, key, description, *, first_fails=False):
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _in_thread(
        lambda: _call(env, key, description, reached=reached, release=release, fail=first_fails)
    )
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _call(env, key, description))
        # La segunda espera al índice único (fila pendiente de la primera).
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
        assert t2.is_alive()
    finally:
        release.set()
    _join(t1, t2)
    return r1, r2


def test_second_request_waits_and_replays_when_first_commits(env, unblocked):
    key, description = uuid.uuid4().hex, f"Confirma {uuid.uuid4().hex[:8]}"
    r1, r2 = _first_holds_second_waits(env, key, description)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert r1["value"].status_code == 201
    replay = r2["value"]
    assert replay.status_code == 201
    assert replay["Idempotent-Replayed"] == "true"
    expected = {"id": r1["value"].data["id"], "description": description}
    assert replay.content.decode() == json.dumps(expected, separators=(",", ":"))
    assert _entries(env, description) == 1


def test_second_request_continues_when_first_rolls_back(env, unblocked):
    key, description = uuid.uuid4().hex, f"Deshace {uuid.uuid4().hex[:8]}"
    r1, r2 = _first_holds_second_waits(env, key, description, first_fails=True)
    assert isinstance(r1.get("error"), Abort)
    assert "error" not in r2, r2
    assert r2["value"].status_code == 201
    assert "Idempotent-Replayed" not in r2["value"]
    assert _entries(env, description) == 1
    with company_context(env.company):
        assert IdempotencyKey.objects.filter(key=key, response_status=201).count() == 1


def test_second_request_gets_409_after_lock_timeout(env, unblocked):
    key, description = uuid.uuid4().hex, f"Espera {uuid.uuid4().hex[:8]}"
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _in_thread(lambda: _call(env, key, description, reached=reached, release=release))
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _call(env, key, description, lock_timeout="300ms"))
        _join(t2)
    finally:
        release.set()
    _join(t1)
    assert isinstance(r2.get("error"), idempotency.IdempotencyRequestInProgress)
    assert r2["error"].status_code == 409
    assert "error" not in r1
    assert _entries(env, description) == 1
    # Terminada la primera, la misma petición se repite.
    t3, r3 = _in_thread(lambda: _call(env, key, description))
    _join(t3)
    assert r3["value"]["Idempotent-Replayed"] == "true"
    assert _entries(env, description) == 1


def test_same_key_from_two_api_clients_creates_one_entry(env, unblocked, monkeypatch):
    """De extremo a extremo por la API (ATOMIC_REQUESTS, permisos, límite de frecuencia):
    dos POST simultáneos con la misma clave dejan un solo asiento y la misma respuesta."""
    description = f"API {uuid.uuid4().hex[:8]}"
    key = uuid.uuid4().hex
    reached, release = threading.Event(), threading.Event()
    original = services.create_entry
    calls = []

    def slow_create_entry(**kwargs):
        entry = original(**kwargs)
        calls.append(entry.pk)
        if len(calls) == 1:
            reached.set()
            assert release.wait(TIMEOUT)
        return entry

    monkeypatch.setattr(services, "create_entry", slow_create_entry)
    token = access_token_for(env.user, env.company)
    body = {
        "journal": env.od.pk,
        "document_reference": DOCUMENT,
        "date": "2026-03-02",
        "description": description,
        "lines": [
            {"account": env.ledger["601"].pk, "debit": "100"},
            {"account": env.ledger["571"].pk, "credit": "100"},
        ],
    }

    def post():
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {token}",
            HTTP_HOST=company_host(env.company),
            HTTP_IDEMPOTENCY_KEY=key,
        )
        return client.post("/api/accounting/entries/", body, format="json")

    t1, r1 = _in_thread(post)
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(post)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    first, second = r1["value"], r2["value"]
    assert first.status_code == second.status_code == 201, (first.content, second.content)
    assert second["Idempotent-Replayed"] == "true"
    assert second.content == first.content
    assert calls == [first.json()["id"]]
    assert _entries(env, description) == 1


# --------------------------------------------------------------------- plantilla


def test_concurrent_template_loads_create_the_chart_once(django_db_blocker):
    with django_db_blocker.unblock():
        tag = uuid.uuid4().hex[:10]
        company = Company.all_objects.create(name=f"Plantilla {tag}")
        user = User.objects.create_user(f"plantilla-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        barrier = threading.Barrier(2)

        def load():
            barrier.wait(TIMEOUT)
            with company_context(company):
                return len(services.load_chart_template(user=user))

        started = [_in_thread(load) for _ in range(2)]
        _join(*(t for t, _ in started))
        outcomes = [o for _, o in started]
        assert sorted("value" in o for o in outcomes) == [False, True]
        failed = next(o["error"] for o in outcomes if "error" in o)
        assert isinstance(failed, AccountingError)
        assert "ya tiene cuentas" in str(failed)
        with company_context(company):
            assert Account.objects.count() == len(chart_templates.load().accounts)
            assert AuditLog.objects.filter(action="load_template").count() == 1


def test_account_created_during_a_load_waits_for_it(django_db_blocker):
    """Un alta de cuenta concurrente espera a la carga (empresa FOR SHARE frente a FOR NO
    KEY UPDATE) y se cuelga después de su clase; nunca queda un plan mezclado a medias."""
    with django_db_blocker.unblock():
        tag = uuid.uuid4().hex[:10]
        company = Company.all_objects.create(name=f"Plantilla alta {tag}")
        user = User.objects.create_user(f"plantilla-alta-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        loaded, release = threading.Event(), threading.Event()

        def load():
            with company_context(company):
                accounts = services.load_chart_template(user=user)
                loaded.set()
                assert release.wait(TIMEOUT)
                return len(accounts)

        def create():
            with company_context(company):
                return services.create_account(code="52111", name="Banco local", user=user).pk

        t1, r1 = _in_thread(load)
        try:
            assert loaded.wait(TIMEOUT)
            t2, r2 = _in_thread(create)
            assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
            assert t2.is_alive()
        finally:
            release.set()
        _join(t1, t2)
        assert r1.get("value") == len(chart_templates.load().accounts), r1
        assert "error" not in r2, r2
        with company_context(company):
            assert Account.objects.get(code="52111").parent.code == "5211"


def _chart_company(name):
    tag = uuid.uuid4().hex[:10]
    company = Company.all_objects.create(name=f"{name} {tag}")
    user = User.objects.create_user(f"completar-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    with company_context(company):
        services.create_account(code="57", name="Caja", user=user, allows_posting=False)
    return company, user


def test_concurrent_completions_add_the_accounts_once(django_db_blocker):
    with django_db_blocker.unblock():
        company, user = _chart_company("Completar")
        barrier = threading.Barrier(2)

        def complete():
            barrier.wait(TIMEOUT)
            with company_context(company):
                return len(services.complete_chart_template(user=user)[0])

        started = [_in_thread(complete) for _ in range(2)]
        _join(*(t for t, _ in started))
        outcomes = [o for _, o in started]
        assert sorted("value" in o for o in outcomes) == [False, True], outcomes
        failed = next(o["error"] for o in outcomes if "error" in o)
        assert isinstance(failed, AccountingError) and failed.code == "chart_complete"
        with company_context(company):
            assert Account.objects.count() == len(chart_templates.load().accounts)


def test_a_completion_waits_for_an_entry_in_progress_and_sees_it(django_db_blocker):
    """El asiento en curso sobre una cuenta termina antes: su rama se omite, no se rompe."""
    with django_db_blocker.unblock():
        company, user = _chart_company("Completar asiento")
        with company_context(company):
            debit = services.create_account(code="601", name="Compras", user=user)
            credit = services.create_account(code="58999", name="Traspaso", user=user)
        posted, release = threading.Event(), threading.Event()

        def post():
            with company_context(company):
                entry = simple_entry(user, debit, credit)
                posted.set()
                assert release.wait(TIMEOUT)
                return entry.pk

        def complete():
            with company_context(company):
                return services.complete_chart_template(user=user)[1]

        t1, r1 = _in_thread(post)
        try:
            assert posted.wait(TIMEOUT)
            t2, r2 = _in_thread(complete)
            assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
            assert t2.is_alive()
        finally:
            release.set()
        _join(t1, t2)
        assert "error" not in r1, r1
        assert "error" not in r2, r2
        assert [(b.code, b.reason) for b in r2["value"].skipped] == [("601", "entries")]
