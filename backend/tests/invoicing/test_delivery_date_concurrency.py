"""Concurrencia real (varias conexiones) de la fecha de entrega: edición y emisión
simultáneas de la misma factura.

Invariante: la fecha de entrega de una factura emitida es la que registra la auditoría
de la emisión y la que mide su aviso; una edición que llega tarde se rechaza
(``already_issued``) sin cambiar nada.

Mismo esquema que ``test_concurrency.py`` (empresa propia confirmada con nombre único en
la base de PRUEBAS; marca ``exclusive``).
"""

import datetime
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection, transaction

from apps.core.models import AuditAction, AuditLog, Company, Membership, Role, User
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
from .helpers import DAY, build_scene, draft

pytestmark = pytest.mark.exclusive

ON_TIME = DAY - datetime.timedelta(days=1)
LATE = DAY - datetime.timedelta(days=40)


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company = Company.all_objects.create(name=f"Concurrencia entrega {tag}")
        user = User.objects.create_user(f"concurrencia-entrega-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            scene = build_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _draft(env, delivery=ON_TIME):
    with company_context(env.company):
        return draft(env.scene, delivery_date=delivery)


def _issue_log(env, invoice):
    with company_context(env.company):
        return AuditLog.objects.get(
            object_type="invoicing.Invoice", object_id=str(invoice.pk), action=AuditAction.ISSUE
        )


def _assert_issued_consistent(env, invoice):
    with company_context(env.company):
        fresh = Invoice.objects.get(pk=invoice.pk)
        notice = services.delivery_notice(fresh)
    log = _issue_log(env, fresh)
    assert fresh.status == InvoiceStatus.ISSUED
    expected = fresh.delivery_date.isoformat() if fresh.delivery_date else None
    assert log.changes["delivery_date"] == expected
    codes = log.changes["warning_codes"]
    assert codes[0] == "vat_not_included"
    assert codes[1:] == ([notice.code] if notice else [])
    return fresh


def test_issue_waits_for_pending_delivery_date_edit_and_uses_the_new_date(env, unblocked):
    """La edición (sin confirmar) pone una entrega tardía; la emisión espera y, al
    confirmarse, emite con esa fecha, la audita y avisa ``late_invoice``."""
    invoice = _draft(env)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(env.company), transaction.atomic():
            services.edit_draft(invoice, user=env.user, delivery_date=LATE)
            locked.set()
            assert release.wait(TIMEOUT)

    def issue():
        with company_context(env.company):
            return [n.code for n in services.issue_invoice(invoice, user=env.user).notices]

    t1, r1 = _in_thread(edit)
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(issue)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La emisión no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert r2.get("value") == ["vat_not_included", "late_invoice"], r2
    fresh = _assert_issued_consistent(env, invoice)
    assert fresh.delivery_date == LATE


def test_edit_waits_for_pending_issue_and_is_rejected_without_changes(env, unblocked):
    invoice = _draft(env)
    locked, release = threading.Event(), threading.Event()

    def holding():
        with company_context(env.company), transaction.atomic():
            services.issue_invoice(invoice, user=env.user)
            locked.set()
            assert release.wait(TIMEOUT)

    def edit():
        with company_context(env.company):
            return services.edit_draft(invoice, user=env.user, delivery_date=None)

    t1, r1 = _in_thread(holding)
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(edit)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La edición no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    error = r2.get("error")
    assert isinstance(error, InvoicingError) and error.code == "already_issued", r2
    fresh = _assert_issued_consistent(env, invoice)
    assert fresh.delivery_date == ON_TIME
    with company_context(env.company):
        assert not AuditLog.objects.filter(
            object_type="invoicing.Invoice", object_id=str(invoice.pk), action=AuditAction.UPDATE
        ).exists()


@pytest.mark.parametrize("new_value", [LATE, None])
def test_simultaneous_edit_and_issue_never_leave_audit_and_row_out_of_sync(
    env, unblocked, new_value
):
    """Varias carreras a la vez (edición contra emisión, salida simultánea): gane quien
    gane, la fila emitida y su auditoría dicen la misma fecha y el aviso cuadra."""
    invoices = [_draft(env) for _ in range(4)]
    start = threading.Barrier(2 * len(invoices))

    def edit(invoice):
        start.wait(TIMEOUT)
        with company_context(env.company):
            services.edit_draft(invoice, user=env.user, delivery_date=new_value)
            return "edited"

    def issue(invoice):
        start.wait(TIMEOUT)
        with company_context(env.company):
            return services.issue_invoice(invoice, user=env.user).invoice.sequence_number

    threads = []
    for invoice in invoices:
        threads.append(_in_thread(lambda inv=invoice: edit(inv)))
        threads.append(_in_thread(lambda inv=invoice: issue(inv)))
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    for edit_result, issue_result in zip(results[::2], results[1::2], strict=True):
        assert "value" in issue_result, issue_result
        if "error" in edit_result:
            error = edit_result["error"]
            assert isinstance(error, InvoicingError) and error.code == "already_issued"
    numbers = sorted(r["value"] for r in results[1::2])
    assert numbers == list(range(1, len(invoices) + 1))
    for invoice, edit_result in zip(invoices, results[::2], strict=True):
        fresh = _assert_issued_consistent(env, invoice)
        expected = new_value if "value" in edit_result else ON_TIME
        assert fresh.delivery_date == expected


def test_two_simultaneous_delivery_date_edits_serialize_and_audit_a_chain(env, unblocked):
    invoice = _draft(env)
    values = [datetime.date(2026, 1, 1), datetime.date(2026, 2, 2)]
    start = threading.Barrier(len(values))

    def edit(value):
        start.wait(TIMEOUT)
        with company_context(env.company):
            services.edit_draft(invoice, user=env.user, delivery_date=value)

    threads = [_in_thread(lambda v=v: edit(v)) for v in values]
    _join(*(t for t, _ in threads))
    assert all("error" not in r for _, r in threads), [r for _, r in threads]
    with company_context(env.company):
        final = Invoice.objects.get(pk=invoice.pk).delivery_date
        logs = list(
            AuditLog.objects.filter(
                object_type="invoicing.Invoice",
                object_id=str(invoice.pk),
                action=AuditAction.UPDATE,
            ).order_by("id")
        )
    assert final in values
    assert len(logs) == 2
    chain = [log.changes["delivery_date"] for log in logs]
    # Cada cambio parte del valor que dejó el anterior: sin actualizaciones perdidas.
    assert chain[0][0] == ON_TIME.isoformat()
    assert chain[1][0] == chain[0][1]
    assert chain[1][1] == final.isoformat()
