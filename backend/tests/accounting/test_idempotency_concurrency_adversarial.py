"""Concurrencia adversarial de Idempotency-Key y de la carga de la plantilla.

Complementa test_idempotency_concurrency.py (mismo esquema: hilos con conexión propia,
datos CONFIRMADOS en una empresa propia por módulo):
- tres peticiones con la misma clave a la vez (la primera se confirma o se deshace);
- misma clave y contenido distinto a la vez (422 al confirmarse la primera);
- la purga no espera ni borra una clave pendiente de otra transacción;
- plantilla: carga mientras un alta de cuenta está en curso (espera y se rechaza) y dos
  administradores distintos cargando a la vez por la API.
"""

import json
import threading
import uuid

import pytest
from django.db import connection
from rest_framework.test import APIClient

from apps.accounting import chart_templates, services
from apps.accounting.models import Account
from apps.accounting.services import AccountingError
from apps.core import idempotency
from apps.core.models import AuditLog, Company, IdempotencyKey, Membership, Role, User
from apps.core.tenancy import company_context
from tests.conftest import access_token_for, company_host

from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until
from .test_idempotency_concurrency import Abort, _call, _entries, env, unblocked  # noqa: F401

# Varias transacciones esperan a la vez (DB_LOCK_TIMEOUT): en paralelo, sin otras pruebas
# en marcha (marca exclusive, tests/conftest.py).
pytestmark = pytest.mark.exclusive


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


def _three_at_once(ctx, key, description, *, first_fails=False):
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _in_thread(
        lambda: _call(ctx, key, description, reached=reached, release=release, fail=first_fails)
    )
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _call(ctx, key, description))
        t3, r3 = _in_thread(lambda: _call(ctx, key, description))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 2)
        assert t2.is_alive() and t3.is_alive()
    finally:
        release.set()
    _join(t1, t2, t3)
    return r1, r2, r3


def test_three_requests_with_the_same_key_create_one_entry(env, unblocked):  # noqa: F811
    key, description = uuid.uuid4().hex, f"Tres {uuid.uuid4().hex[:8]}"
    r1, r2, r3 = _three_at_once(env, key, description)
    assert all("error" not in r for r in (r1, r2, r3)), (r1, r2, r3)
    first = r1["value"]
    assert first.status_code == 201
    for other in (r2["value"], r3["value"]):
        assert other.status_code == 201
        assert other["Idempotent-Replayed"] == "true"
        assert other.content == r2["value"].content
    assert _entries(env, description) == 1
    with company_context(env.company):
        assert IdempotencyKey.objects.filter(key=key).count() == 1


def test_three_requests_when_the_first_fails_create_exactly_one_entry(env, unblocked):  # noqa: F811
    """La primera se deshace (500 simulado): de las dos que esperaban, una ejecuta y la otra
    repite su respuesta (o, si su espera se cruza, termina igualmente sin duplicar)."""
    key, description = uuid.uuid4().hex, f"Tres falla {uuid.uuid4().hex[:8]}"
    r1, r2, r3 = _three_at_once(env, key, description, first_fails=True)
    assert isinstance(r1.get("error"), Abort)
    assert "error" not in r2 and "error" not in r3, (r2, r3)
    responses = [r2["value"], r3["value"]]
    assert all(r.status_code == 201 for r in responses)
    replayed = [r for r in responses if r.get("Idempotent-Replayed") == "true"]
    assert len(replayed) == 1
    executed = next(r for r in responses if r not in replayed)
    assert json.loads(replayed[0].content) == executed.data
    assert _entries(env, description) == 1


def test_same_key_with_other_content_at_the_same_time_is_422(env, unblocked):  # noqa: F811
    key = uuid.uuid4().hex
    first_desc, second_desc = (f"Contenido {n} {uuid.uuid4().hex[:8]}" for n in (1, 2))
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _in_thread(lambda: _call(env, key, first_desc, reached=reached, release=release))
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _call(env, key, second_desc))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    assert r1["value"].status_code == 201
    assert isinstance(r2.get("error"), idempotency.IdempotencyKeyReused), r2
    assert _entries(env, first_desc) == 1
    assert _entries(env, second_desc) == 0


def test_same_key_with_other_content_proceeds_if_the_first_rolls_back(env, unblocked):  # noqa: F811
    key = uuid.uuid4().hex
    first_desc, second_desc = (f"Deshace {n} {uuid.uuid4().hex[:8]}" for n in (1, 2))
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _in_thread(
        lambda: _call(env, key, first_desc, reached=reached, release=release, fail=True)
    )
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(lambda: _call(env, key, second_desc))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
    finally:
        release.set()
    _join(t1, t2)
    assert isinstance(r1.get("error"), Abort)
    assert r2["value"].status_code == 201
    assert _entries(env, first_desc) == 0
    assert _entries(env, second_desc) == 1


def test_purge_does_not_wait_for_nor_delete_a_pending_key(env, unblocked):  # noqa: F811
    key, description = uuid.uuid4().hex, f"Purga {uuid.uuid4().hex[:8]}"
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _in_thread(lambda: _call(env, key, description, reached=reached, release=release))
    try:
        assert reached.wait(TIMEOUT)
        t2, r2 = _in_thread(idempotency.purge_expired)
        _join(t2)  # no se bloquea con la fila pendiente
    finally:
        release.set()
    _join(t1)
    assert "error" not in r2, r2
    assert r1["value"].status_code == 201
    with company_context(env.company):
        assert IdempotencyKey.objects.filter(key=key, response_status=201).count() == 1


# --------------------------------------------------------------------- plantilla


def _fresh_company(tag_prefix, admins=1):
    tag = uuid.uuid4().hex[:10]
    company = Company.all_objects.create(name=f"{tag_prefix} {tag}")
    users = []
    for n in range(admins):
        user = User.objects.create_user(f"{tag_prefix.lower()}-{n}-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        users.append(user)
    return company, users


def test_load_waits_for_an_account_creation_in_progress_and_then_is_rejected(django_db_blocker):
    """Orden inverso al de test_account_created_during_a_load_waits_for_it: el alta empieza
    primero (FOR SHARE); la carga espera (FOR NO KEY UPDATE) y, al confirmarse el alta,
    ve la cuenta y se rechaza. Nunca queda un plan mezclado."""
    with django_db_blocker.unblock():
        company, (user,) = _fresh_company("Alta primero")
        created, release = threading.Event(), threading.Event()

        def create():
            with company_context(company):
                account = services.create_account(code="521", name="Banco local", user=user)
                created.set()
                assert release.wait(TIMEOUT)
                return account.pk

        def load():
            with company_context(company):
                return len(services.load_chart_template(user=user))

        t1, r1 = _in_thread(create)
        try:
            assert created.wait(TIMEOUT)
            t2, r2 = _in_thread(load)
            assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
            assert t2.is_alive()
        finally:
            release.set()
        _join(t1, t2)
        assert "error" not in r1, r1
        assert isinstance(r2.get("error"), AccountingError), r2
        assert "ya tiene cuentas" in str(r2["error"])
        with company_context(company):
            assert list(Account.objects.values_list("code", flat=True)) == ["521"]
            assert AuditLog.objects.filter(action="load_template").count() == 0


def test_two_admins_loading_through_the_api_at_once_create_the_chart_once(django_db_blocker):
    with django_db_blocker.unblock():
        company, users = _fresh_company("Dos admins", admins=2)
        barrier = threading.Barrier(2)

        def post(user):
            client = APIClient()
            client.credentials(
                HTTP_AUTHORIZATION=f"Bearer {access_token_for(user, company)}",
                HTTP_HOST=company_host(company),
            )
            barrier.wait(TIMEOUT)
            return client.post("/api/accounting/accounts/load-template/", {}, format="json")

        started = [_in_thread(lambda u=u: post(u)) for u in users]
        _join(*(t for t, _ in started))
        outcomes = [o for _, o in started]
        assert all("error" not in o for o in outcomes), outcomes
        codes = sorted(o["value"].status_code for o in outcomes)
        assert codes == [201, 400], [o["value"].content for o in outcomes]
        rejected = next(o["value"] for o in outcomes if o["value"].status_code == 400)
        assert "ya tiene cuentas" in rejected.json()["detail"]
        with company_context(company):
            assert Account.objects.count() == len(chart_templates.load().accounts)
            summaries = AuditLog.objects.filter(action="load_template")
            assert summaries.count() == 1
            # Todas las altas de la carga están en su único registro.
            assert summaries.get().changes["accounts_created"] == Account.objects.count()
