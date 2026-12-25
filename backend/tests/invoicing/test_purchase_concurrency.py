"""Concurrencia real (varias conexiones) del registro de facturas de compra: numeración FC
sin huecos ni duplicados, doble registro de la misma factura, número del proveedor
repetido registrado a la vez (mismo ejercicio: lo para la serie; ejercicios distintos: lo
para el índice único parcial), registro deshecho que no deja hueco y borrador contra un
cambio de moneda base.

Mismo esquema que ``tests/invoicing/test_concurrency.py`` (empresa propia confirmada con
nombre único). Marca ``exclusive``.
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounting import services as accounting
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services as services
from apps.invoicing.models import PurchaseInvoice, PurchaseInvoiceStatus
from apps.invoicing.services import InvoicingError

from ..accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .purchase_helpers import build_purchase_scene, pdraft

pytestmark = pytest.mark.exclusive


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company = Company.all_objects.create(name=f"Concurrencia compras {tag}")
        user = User.objects.create_user(f"concurrencia-compras-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            scene = build_purchase_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _drafts(env, n, **extra):
    with company_context(env.company):
        return [pdraft(env.scene, number=f"N-{i}", **extra) for i in range(n)]


def _register(env, invoice):
    with company_context(env.company):
        return services.register_purchase_invoice(invoice, user=env.user).invoice.sequence_number


def test_concurrent_registrations_get_consecutive_numbers_without_gaps(env, unblocked):
    invoices = _drafts(env, 6)
    start = threading.Barrier(len(invoices))

    def run(invoice):
        start.wait(TIMEOUT)
        return _register(env, invoice)

    threads = [_in_thread(lambda inv=inv: run(inv)) for inv in invoices]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    assert all("value" in r for r in results), results
    assert sorted(r["value"] for r in results) == [1, 2, 3, 4, 5, 6]
    with company_context(env.company):
        numbers = sorted(
            PurchaseInvoice.objects.filter(status=PurchaseInvoiceStatus.REGISTERED).values_list(
                "number", flat=True
            )
        )
    assert numbers == [f"FC-2026-{n:06d}" for n in range(1, 7)]


def test_double_registration_of_the_same_invoice_lets_only_one_succeed(env, unblocked):
    (invoice,) = _drafts(env, 1)
    start = threading.Barrier(2)

    def run():
        start.wait(TIMEOUT)
        return _register(env, invoice)

    t1, r1 = _in_thread(run)
    t2, r2 = _in_thread(run)
    _join(t1, t2)
    outcomes = [r1, r2]
    assert sum("value" in r for r in outcomes) == 1, outcomes
    errors = [r["error"] for r in outcomes if "error" in r]
    assert isinstance(errors[0], InvoicingError) and "registrada" in str(errors[0])


def test_same_supplier_number_registered_at_once_in_the_same_year(env, unblocked):
    with company_context(env.company):
        first = pdraft(env.scene, number="DUP/1")
        second = pdraft(env.scene, number="dup 1")
    start = threading.Barrier(2)

    def run(invoice):
        start.wait(TIMEOUT)
        return _register(env, invoice)

    t1, r1 = _in_thread(lambda: run(first))
    t2, r2 = _in_thread(lambda: run(second))
    _join(t1, t2)
    outcomes = [r1, r2]
    assert sum("value" in r for r in outcomes) == 1, outcomes
    error = next(r["error"] for r in outcomes if "error" in r)
    assert isinstance(error, InvoicingError) and "ya tiene registrada" in str(error)
    with company_context(env.company):
        assert PurchaseInvoice.objects.filter(status="registered").count() == 1
        # Sin hueco: la siguiente recibe el 2.
        assert _register(env, pdraft(env.scene, number="otra")) == 2


def test_same_supplier_number_in_two_fiscal_years_is_stopped_by_the_index(env, unblocked):
    """Ejercicios distintos: las series no se esperan entre sí; la comprobación previa
    de la segunda no ve la primera (sin confirmar) y el índice único parcial la para al
    guardar, con el mismo error de negocio."""
    with company_context(env.company):
        old = pdraft(
            env.scene,
            number="X-9",
            supplier_invoice_date=datetime.date(2025, 6, 1),
            registration_date=datetime.date(2025, 6, 2),
        )
        new = pdraft(env.scene, number="x9")
    done, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company):
            services.register_purchase_invoice(old, user=env.user)
            done.set()
            assert release.wait(TIMEOUT)

    t1, r1 = _in_thread(holding)
    try:
        assert done.wait(TIMEOUT), r1
        t2, r2 = _in_thread(lambda: _register(env, new))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El segundo no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    error = r2.get("error")
    assert isinstance(error, InvoicingError) and "ya tiene registrada" in str(error), r2
    # Lo paró el índice único (no la comprobación previa).
    assert isinstance(error.__cause__, IntegrityError), error.__cause__
    with company_context(env.company):
        assert PurchaseInvoice.objects.get(pk=new.pk).status == PurchaseInvoiceStatus.DRAFT


def test_rolled_back_registration_while_another_waits_leaves_no_gap(env, unblocked):
    first, second = _drafts(env, 2)
    done, release = threading.Event(), threading.Event()

    class Abort(Exception):
        pass

    def holding():
        with company_context(env.company):
            services.register_purchase_invoice(first, user=env.user)
            done.set()
            assert release.wait(TIMEOUT)
            raise Abort

    t1, r1 = _in_thread(holding)
    try:
        assert done.wait(TIMEOUT), r1
        t2, r2 = _in_thread(lambda: _register(env, second))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El segundo no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert isinstance(r1.get("error"), Abort)
    assert r2.get("value") == 1, r2


def test_draft_waits_for_a_base_currency_change_and_is_rejected(env, unblocked):
    locked, release = threading.Event(), threading.Event()

    def change():
        with company_context(env.company), transaction.atomic():
            accounting.change_base_currency(currency="EUR", user=env.user)
            locked.set()
            assert release.wait(TIMEOUT)

    def create():
        with company_context(env.company):
            return pdraft(env.scene, number="M-1")

    t1, r1 = _in_thread(change)
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(create)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El borrador no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    error = r2.get("error")
    assert isinstance(error, InvoicingError) and "moneda base" in str(error), r2
