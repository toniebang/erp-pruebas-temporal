"""Concurrencia adversarial de la facturación (función 6a): varias conexiones reales.

Complementa ``test_concurrency.py``:
- muchas emisiones simultáneas con fechas mezcladas: números consecutivos sin huecos ni
  duplicados y fechas en el mismo orden que los números;
- dos empresas emitiendo a la vez: cada una su serie;
- misma Idempotency-Key en dos emisiones simultáneas: un solo número;
- datos fiscales editados durante una emisión (en los dos órdenes);
- borrar un borrador mientras se emite;
- libro registro con una emisión confirmada a mitad del informe (foto fija);
- cambio de moneda base mientras se crea un borrador.

Mismo esquema que ``tests/accounting/test_concurrency.py``: empresa propia CONFIRMADA con
nombre único por prueba. Marca ``exclusive``: varias transacciones esperan a la vez
dentro del ``lock_timeout``.
"""

import datetime
import random
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection
from rest_framework.response import Response

from apps.accounting import reports as accounting_reports
from apps.accounting import services as accounting
from apps.core import idempotency
from apps.core.models import AuditAction, AuditLog, Company, Currency, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import reports, services
from apps.invoicing.models import Invoice, InvoiceSequence, InvoiceStatus
from apps.invoicing.services import InvoicingError

from ..accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .helpers import DAY, build_scene, draft

pytestmark = pytest.mark.exclusive


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


def _new_env():
    tag = uuid.uuid4().hex[:10]
    company = Company.all_objects.create(name=f"Facturas adversarial {tag}")
    user = User.objects.create_user(f"facturas-adv-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    with company_context(company):
        scene = build_scene(company, user)
    return SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        yield _new_env()


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _drafts(env, dates):
    with company_context(env.company):
        return [draft(env.scene, issue_date=d) for d in dates]


def _issue(env, invoice):
    with company_context(env.company):
        return services.issue_invoice(invoice, user=env.user).invoice


def _issued(env):
    with company_context(env.company):
        return list(Invoice.objects.filter(status=InvoiceStatus.ISSUED).order_by("sequence_number"))


# -------------------------------------------------------------------- numeración


def test_many_concurrent_issues_with_mixed_dates_keep_numbers_and_dates_in_order(env, unblocked):
    rng = random.Random(6)  # noqa: S311 (determinista, no criptográfico)
    dates = [DAY + datetime.timedelta(days=rng.randint(0, 3)) for _ in range(12)]
    invoices = _drafts(env, dates)
    start = threading.Barrier(len(invoices))

    def run(invoice):
        start.wait(TIMEOUT)
        return _issue(env, invoice).sequence_number

    threads = [_in_thread(lambda inv=inv: run(inv)) for inv in invoices]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    ok = [r["value"] for r in results if "value" in r]
    errors = [r["error"] for r in results if "error" in r]
    assert ok, results
    assert all(isinstance(e, InvoicingError) and "anterior" in str(e) for e in errors), errors
    assert sorted(ok) == list(range(1, len(ok) + 1))  # sin huecos ni duplicados

    issued = _issued(env)
    assert [i.sequence_number for i in issued] == list(range(1, len(ok) + 1))
    assert [i.number for i in issued] == [f"FV-2026-{n:06d}" for n in range(1, len(ok) + 1)]
    issue_dates = [i.issue_date for i in issued]
    assert issue_dates == sorted(issue_dates)  # fechas en el orden de los números
    with company_context(env.company):
        assert InvoiceSequence.objects.get().last_value == len(ok)
        assert Invoice.objects.filter(status=InvoiceStatus.DRAFT).count() == len(errors)
        # Cada emitida tiene su asiento con el número como justificante.
        assert all(i.journal_entry.document_reference == i.number for i in issued)


def test_two_companies_issuing_at_the_same_time_keep_separate_series(unblocked):
    envs = [_new_env(), _new_env()]
    work = [(env, inv) for env in envs for inv in _drafts(env, [DAY] * 4)]
    start = threading.Barrier(len(work))

    def run(env, invoice):
        start.wait(TIMEOUT)
        return _issue(env, invoice).sequence_number

    threads = [_in_thread(lambda e=e, i=i: run(e, i)) for e, i in work]
    _join(*(t for t, _ in threads))
    assert all("value" in r for _, r in threads), [r for _, r in threads]
    for env in envs:
        assert [i.sequence_number for i in _issued(env)] == [1, 2, 3, 4]


# --------------------------------------------------------------- idempotencia


def test_same_idempotency_key_on_two_simultaneous_issues_uses_one_number(env, unblocked):
    (invoice,) = _drafts(env, [DAY])
    endpoint = f"POST /api/invoicing/invoices/{invoice.pk}/issue/"
    reached, release = threading.Event(), threading.Event()

    def call(hold):
        def handler():
            result = services.issue_invoice(invoice, user=env.user)
            if hold:
                reached.set()
                assert release.wait(TIMEOUT)
            return Response({"number": result.invoice.number}, status=200)

        with company_context(env.company):
            return idempotency.execute(
                user=env.user, endpoint=endpoint, key="emitir-una-vez", payload={}, handler=handler
            )

    t1, r1 = _in_thread(lambda: call(True))
    try:
        assert reached.wait(TIMEOUT), r1
        t2, r2 = _in_thread(lambda: call(False))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La segunda no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert r1["value"].data == {"number": "FV-2026-000001"}
    assert r2["value"]["Idempotent-Replayed"] == "true"
    with company_context(env.company):
        assert InvoiceSequence.objects.get().last_value == 1
        assert AuditLog.objects.filter(action=AuditAction.ISSUE).count() == 1


# ------------------------------------------------- datos fiscales durante la emisión


def _hold(env, fn, reached, release):
    def run():
        with company_context(env.company):
            value = fn()
            reached.set()
            assert release.wait(TIMEOUT)
            return value

    return _in_thread(run)


def test_issue_waits_for_a_fiscal_profile_edit_and_copies_the_new_data(env, unblocked):
    (invoice,) = _drafts(env, [DAY])
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _hold(
        env,
        lambda: services.update_fiscal_profile(user=env.user, legal_name="Razón nueva SA"),
        reached,
        release,
    )
    try:
        assert reached.wait(TIMEOUT), r1
        t2, r2 = _in_thread(lambda: _issue(env, invoice))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La emisión no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    assert r2["value"].issuer_legal_name == "Razón nueva SA"


def test_fiscal_profile_edit_waits_for_an_issue_in_progress(env, unblocked):
    (invoice,) = _drafts(env, [DAY])
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _hold(env, lambda: services.issue_invoice(invoice, user=env.user), reached, release)

    def edit():
        with company_context(env.company):
            services.update_fiscal_profile(user=env.user, legal_name="Razón posterior SA")

    try:
        assert reached.wait(TIMEOUT), r1
        t2, r2 = _in_thread(edit)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La edición no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    (issued,) = _issued(env)
    assert issued.issuer_legal_name == "Empresa Emisora SA"


# ------------------------------------------------------- borrar mientras se emite


def test_delete_waits_for_issue_and_is_rejected(env, unblocked):
    (invoice,) = _drafts(env, [DAY])
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _hold(env, lambda: services.issue_invoice(invoice, user=env.user), reached, release)

    def delete():
        with company_context(env.company):
            services.delete_draft(invoice, user=env.user)

    try:
        assert reached.wait(TIMEOUT), r1
        t2, r2 = _in_thread(delete)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El borrado no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), InvoicingError) and "emitida" in str(r2["error"])
    assert [i.pk for i in _issued(env)] == [invoice.pk]


# ------------------------------------------------------------- libro registro


def test_book_snapshot_ignores_an_issue_committed_during_the_report(env, unblocked, monkeypatch):
    first, second, late = _drafts(env, [DAY, DAY, DAY])
    _issue(env, first)
    _issue(env, second)
    paused, go = threading.Event(), threading.Event()
    real_paginate = accounting_reports._paginate

    def slow_paginate(*args, **kwargs):
        paused.set()
        assert go.wait(TIMEOUT)
        return real_paginate(*args, **kwargs)

    monkeypatch.setattr(accounting_reports, "_paginate", slow_paginate)

    def book():
        with company_context(env.company):
            return reports.issued_invoices_book(
                user=env.user,
                date_from=datetime.date(2026, 3, 1),
                date_to=datetime.date(2026, 3, 31),
            )

    t1, r1 = _in_thread(book)
    try:
        assert paused.wait(TIMEOUT), r1
        t2, r2 = _in_thread(lambda: _issue(env, late))
        _join(t2)  # la emisión no espera al informe y se confirma
        assert "value" in r2, r2
    finally:
        go.set()
    _join(t1)
    assert "error" not in r1, r1
    report = r1["value"]
    assert report.count == 2 and report.total == 2000
    assert [row.number for row in report.results] == ["FV-2026-000001", "FV-2026-000002"]


# ----------------------------------------------------------------- moneda base


def test_draft_created_during_a_base_currency_change_never_leaves_mixed_currencies(env, unblocked):
    reached, release = threading.Event(), threading.Event()
    t1, r1 = _hold(
        env,
        lambda: accounting.change_base_currency(currency=Currency.EUR, user=env.user),
        reached,
        release,
    )

    def create():
        with company_context(env.company):
            return draft(env.scene)

    try:
        assert reached.wait(TIMEOUT), r1
        t2, r2 = _in_thread(create)
        _wait_until(lambda: _sessions_waiting_on_lock() >= 1, timeout=3)
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    with company_context(env.company):
        base = Company.objects.get().base_currency
        currencies = set(Invoice.objects.values_list("currency", flat=True))
    assert not currencies or currencies == {base}, (base, currencies)
