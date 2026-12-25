"""Concurrencia adversarial del registro de facturas de compra (función 6b), con varias
conexiones reales: edición y borrado contra un registro en curso, dos ejercicios a la vez
(series independientes, sin huecos ni bloqueos mutuos), cambio de configuración, de
proveedor y de periodo mientras se registra, y registro contra asientos manuales en el
mismo diario.

Mismo esquema que ``test_purchase_concurrency.py`` (empresa propia confirmada con nombre
único). Solo llevan la marca ``exclusive`` las dos pruebas en las que varias transacciones
compiten a la vez por los mismos bloqueos (dependen de DB_LOCK_TIMEOUT). Las demás
esperan a UNA transacción que se suelta en cuanto se detecta la espera (la cuenta de
sesiones en espera es de la base de pruebas de este proceso): no dependen de la carga y
no alargan la cadena de pruebas exclusivas, durante la cual las demás conexiones de
pruebas quedan "idle in transaction" (DB_IDLE_IN_TRANSACTION_TIMEOUT, 60 s).
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection

from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services as services
from apps.invoicing.models import PurchaseInvoice, PurchaseInvoiceStatus
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services
from apps.parties.services import PartyError

from ..accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .purchase_helpers import DAY, D, build_purchase_scene, pdraft, pln


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company = Company.all_objects.create(name=f"Concurrencia compras adv {tag}")
        user = User.objects.create_user(f"concurrencia-compras-adv-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            scene = build_purchase_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _hold_registration(env, invoice):
    """Registra ``invoice`` en un hilo y deja la transacción abierta hasta ``release``."""
    done, release = threading.Event(), threading.Event()

    def holding():
        from django.db import transaction

        with company_context(env.company), transaction.atomic():
            result = services.register_purchase_invoice(invoice, user=env.user)
            done.set()
            assert release.wait(TIMEOUT)
            return result.invoice.number

    thread, outcome = _in_thread(holding)
    assert done.wait(TIMEOUT), outcome
    return thread, outcome, release


def _while_registering(env, invoice, action):
    """Ejecuta ``action`` en otro hilo mientras el registro de ``invoice`` está abierto;
    comprueba que ``action`` espera al registro. Devuelve (resultado del registro,
    resultado de ``action``)."""
    t1, r1, release = _hold_registration(env, invoice)
    try:

        def run():
            with company_context(env.company):
                return action()

        t2, r2 = _in_thread(run)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "No esperó al registro."
    finally:
        release.set()
    _join(t1, t2)
    return r1, r2


def test_edit_waits_for_a_registration_in_progress_and_is_rejected(env, unblocked):
    with company_context(env.company):
        invoice = pdraft(env.scene, number="E-1")
    r1, r2 = _while_registering(
        env, invoice, lambda: services.edit_purchase_draft(invoice, user=env.user, notes="tarde")
    )
    assert r1.get("value") == "FC-2026-000001", r1
    error = r2.get("error")
    assert isinstance(error, InvoicingError) and "registrada" in str(error), r2
    with company_context(env.company):
        assert PurchaseInvoice.objects.get(pk=invoice.pk).notes == ""


def test_delete_waits_for_a_registration_in_progress_and_is_rejected(env, unblocked):
    with company_context(env.company):
        invoice = pdraft(env.scene, number="D-1")
    r1, r2 = _while_registering(
        env, invoice, lambda: services.delete_purchase_draft(invoice, user=env.user)
    )
    assert "value" in r1, r1
    error = r2.get("error")
    assert isinstance(error, InvoicingError) and "registrada" in str(error), r2
    with company_context(env.company):
        assert PurchaseInvoice.objects.get(pk=invoice.pk).status == PurchaseInvoiceStatus.REGISTERED


def test_removing_a_prefix_waits_for_a_registration_that_uses_it(env, unblocked):
    with company_context(env.company):
        services.update_purchasing_settings(user=env.user, extra_expense_prefixes=["64"])
        invoice = pdraft(env.scene, [pln(account=env.scene.accounts["641"])], number="P-1")
        later = pdraft(env.scene, [pln(account=env.scene.accounts["641"])], number="P-2")
    r1, r2 = _while_registering(
        env,
        invoice,
        lambda: services.update_purchasing_settings(user=env.user, extra_expense_prefixes=[]),
    )
    assert "value" in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company), pytest.raises(InvoicingError, match="no está admitida"):
        services.register_purchase_invoice(later, user=env.user)


def test_supplier_deactivation_waits_and_then_sees_the_new_balance(env, unblocked):
    with company_context(env.company):
        invoice = pdraft(env.scene, number="S-1")
    r1, r2 = _while_registering(
        env,
        invoice,
        lambda: party_services.set_party_active(env.scene.supplier, is_active=False, user=env.user),
    )
    assert "value" in r1, r1
    error = r2.get("error")
    assert isinstance(error, PartyError) and "saldo" in str(error), r2


def test_period_lock_waits_for_a_registration_in_progress(env, unblocked):
    with company_context(env.company):
        invoice = pdraft(env.scene, number="L-1")
        period = AccountingPeriod.objects.get(start_date=datetime.date(2026, 3, 1))
        later = pdraft(env.scene, number="L-2")
    r1, r2 = _while_registering(
        env,
        invoice,
        lambda: accounting.change_period_status(period, status="locked", user=env.user),
    )
    assert "value" in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company), pytest.raises(InvoicingError, match="bloqueado"):
        services.register_purchase_invoice(later, user=env.user)


@pytest.mark.exclusive
def test_two_fiscal_years_register_at_once_without_gaps_or_deadlocks(env, unblocked):
    dec = datetime.date(2025, 12, 15)
    with company_context(env.company):
        old = [
            pdraft(env.scene, number=f"O-{n}", supplier_invoice_date=dec, registration_date=dec)
            for n in range(3)
        ]
        new = [pdraft(env.scene, number=f"N-{n}") for n in range(3)]
    invoices = old + new
    start = threading.Barrier(len(invoices))

    def run(invoice):
        start.wait(TIMEOUT)
        with company_context(env.company):
            return services.register_purchase_invoice(invoice, user=env.user).invoice.number

    threads = [_in_thread(lambda inv=inv: run(inv)) for inv in invoices]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    assert all("value" in r for r in results), results
    assert sorted(r["value"] for r in results) == [
        *(f"FC-2025-{n:06d}" for n in range(1, 4)),
        *(f"FC-2026-{n:06d}" for n in range(1, 4)),
    ]


@pytest.mark.exclusive
def test_registrations_and_manual_entries_in_the_same_journal_do_not_deadlock(env, unblocked):
    with company_context(env.company):
        invoices = [pdraft(env.scene, number=f"M-{n}") for n in range(3)]
    start = threading.Barrier(6)

    def register(invoice):
        start.wait(TIMEOUT)
        with company_context(env.company):
            result = services.register_purchase_invoice(invoice, user=env.user)
            return result.invoice.journal_entry.number

    def manual(n):
        start.wait(TIMEOUT)
        with company_context(env.company):
            return accounting.create_entry(
                journal=env.scene.journal,
                date=DAY,
                description="Pago",
                document_reference=f"PAGO-{n}",
                lines=[
                    accounting.LineInput(
                        account=env.scene.accounts["401"], debit=D("10"), party=env.scene.supplier
                    ),
                    accounting.LineInput(account=env.scene.accounts["571"], credit=D("10")),
                ],
                user=env.user,
            ).number

    threads = [_in_thread(lambda inv=inv: register(inv)) for inv in invoices]
    threads += [_in_thread(lambda n=n: manual(n)) for n in range(3)]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    assert all("value" in r for r in results), results
    entry_numbers = sorted(r["value"] for r in results)
    assert entry_numbers == [f"ACH-2026-{n:06d}" for n in range(1, 7)]
