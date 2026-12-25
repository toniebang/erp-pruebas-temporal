"""Concurrencia real (varias conexiones) de la emisión de facturas: numeración sin huecos
ni duplicados bajo emisiones simultáneas, doble emisión de la misma factura, emisión
contra edición del borrador y emisión deshecha que no deja hueco.

Mismo esquema que ``tests/accounting/test_concurrency.py``: empresa propia confirmada con
nombre único. Marca ``exclusive``: varias transacciones esperan a la vez dentro del
``lock_timeout``.
"""

import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection, transaction

from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import Invoice, InvoiceStatus
from apps.invoicing.services import InvoicingError

from ..accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .helpers import build_scene, draft, ln

pytestmark = pytest.mark.exclusive


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company = Company.all_objects.create(name=f"Concurrencia facturas {tag}")
        user = User.objects.create_user(f"concurrencia-facturas-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            scene = build_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def test_raw_invoice_insert_waits_for_a_base_currency_change(env, unblocked):
    """Dos conexiones con SQL directo (sin servicios): A cambia la moneda base sin
    confirmar; el INSERT de B (trigger de la factura, empresa FOR SHARE) espera y, al
    confirmarse A, ve EUR y se rechaza. Con FOR KEY SHARE (la comprobación de la clave
    foránea) no esperaría y dejaría una factura XAF en una empresa EUR."""
    locked, release = threading.Event(), threading.Event()

    def change():
        with company_context(env.company), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE core_company SET base_currency = 'EUR' WHERE id = %s",
                    [env.company.pk],
                )
            locked.set()
            release.wait(TIMEOUT)

    def insert():
        with company_context(env.company), transaction.atomic():
            Invoice.objects.create(customer=env.scene.customer, currency="XAF", created_by=env.user)

    t1, r1 = _in_thread(change)
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(insert)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1, timeout=5)
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    error = r2.get("error")
    assert error is not None, r2
    assert getattr(error.__cause__, "sqlstate", None) == "23514", error
    with company_context(env.company):
        assert Company.objects.get().base_currency == "EUR"
        assert not Invoice.objects.exists()


def _drafts(env, n):
    with company_context(env.company):
        return [draft(env.scene) for _ in range(n)]


def _issue(env, invoice):
    with company_context(env.company):
        return services.issue_invoice(invoice, user=env.user).invoice.sequence_number


def test_concurrent_issues_get_consecutive_numbers_without_gaps(env, unblocked):
    invoices = _drafts(env, 6)
    start = threading.Barrier(len(invoices))

    def run(invoice):
        start.wait(TIMEOUT)
        return _issue(env, invoice)

    threads = [_in_thread(lambda inv=inv: run(inv)) for inv in invoices]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    assert all("value" in r for r in results), results
    assert sorted(r["value"] for r in results) == [1, 2, 3, 4, 5, 6]
    with company_context(env.company):
        numbers = sorted(
            Invoice.objects.filter(status=InvoiceStatus.ISSUED).values_list("number", flat=True)
        )
    assert numbers == [f"FV-2026-{n:06d}" for n in range(1, 7)]


def test_double_issue_of_the_same_invoice_lets_only_one_succeed(env, unblocked):
    (invoice,) = _drafts(env, 1)
    start = threading.Barrier(2)

    def run():
        start.wait(TIMEOUT)
        return _issue(env, invoice)

    t1, r1 = _in_thread(run)
    t2, r2 = _in_thread(run)
    _join(t1, t2)
    outcomes = [r1, r2]
    assert sum("value" in r for r in outcomes) == 1, outcomes
    errors = [r["error"] for r in outcomes if "error" in r]
    assert isinstance(errors[0], InvoicingError) and "emitida" in str(errors[0])
    with company_context(env.company):
        assert Invoice.objects.get(pk=invoice.pk).sequence_number == 1


def test_rolled_back_issue_while_another_waits_leaves_no_gap(env, unblocked):
    first, second = _drafts(env, 2)
    done, release = threading.Event(), threading.Event()

    class Abort(Exception):
        pass

    def holding():
        with company_context(env.company):
            services.issue_invoice(first, user=env.user)
            done.set()
            assert release.wait(TIMEOUT)
            raise Abort  # deshace la emisión (y su número)

    t1, r1 = _in_thread(holding)
    try:
        assert done.wait(TIMEOUT), r1
        t2, r2 = _in_thread(lambda: _issue(env, second))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La segunda no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert isinstance(r1.get("error"), Abort)
    assert r2.get("value") == 1, r2  # recibe el número que quedó libre


def test_edit_waits_for_issue_and_then_is_rejected(env, unblocked):
    (invoice,) = _drafts(env, 1)
    done, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company):
            services.issue_invoice(invoice, user=env.user)
            done.set()
            assert release.wait(TIMEOUT)

    def edit():
        with company_context(env.company):
            return services.edit_draft(invoice, user=env.user, lines=[ln(price="5")])

    t1, r1 = _in_thread(holding)
    try:
        assert done.wait(TIMEOUT), r1
        t2, r2 = _in_thread(edit)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La edición no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), InvoicingError), r2
    with company_context(env.company):
        assert Invoice.objects.get(pk=invoice.pk).total == 1000
