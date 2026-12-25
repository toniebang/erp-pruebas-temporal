"""Ataques de concurrencia real (varias conexiones) al control de versión de los
borradores. Completan ``test_draft_version_concurrency.py`` (ediciones simultáneas y
edición contra emisión con barrera) con:

- lectura concurrente con una edición sin confirmar: no espera y ve un estado coherente
  (versión, cabecera y líneas de la misma confirmación);
- edición y borrado de la misma versión a la vez (los dos órdenes y el borrado ya
  confirmado);
- emitir o registrar mientras otra sesión cambia las líneas: 409 sin asiento ni número
  consumido, y en el orden contrario la edición llega tarde (``already_issued``).

Mismo esquema que ``test_draft_version_concurrency.py`` (empresa propia confirmada con
nombre único en la base de PRUEBAS; marca ``exclusive``).
"""

import threading
import time
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import connection, transaction

from apps.accounting.models import JournalEntry
from apps.core.models import AuditAction, AuditLog, Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services, services
from apps.invoicing.models import Invoice, InvoiceStatus, PurchaseInvoice
from apps.invoicing.purchase_models import PurchaseInvoiceStatus
from apps.invoicing.services import InvoicingError, VersionConflictError

from ..accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .helpers import build_scene, draft, ln
from .purchase_helpers import build_purchase_scene, pdraft, pln

pytestmark = pytest.mark.exclusive


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


def _company(tag, label):
    company = Company.all_objects.create(name=f"Ataque versión {label} {tag}")
    user = User.objects.create_user(f"ataque-version-{label}-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    return company, user


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company, user = _company(tag, "ventas")
        with company_context(company):
            scene = build_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def penv(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company, user = _company(tag, "compras")
        with company_context(company):
            scene = build_purchase_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _audits(env, model, pk, action):
    with company_context(env.company):
        return AuditLog.objects.filter(
            object_type=f"invoicing.{model}", object_id=str(pk), action=action
        ).count()


def _entries(env):
    with company_context(env.company):
        return JournalEntry.objects.count()


def _sale_state(env, pk):
    with company_context(env.company):
        invoice = Invoice.objects.filter(pk=pk).first()
        if invoice is None:
            return None
        return (
            invoice.version,
            invoice.notes,
            [line.description for line in invoice.lines.order_by("line_no")],
        )


def _hold(fn, locked, release):
    """En una transacción: aplica ``fn`` (que deja la factura bloqueada), avisa y espera
    a que la prueba la suelte antes de confirmar."""

    def run():
        with transaction.atomic():
            result = fn()
            locked.set()
            assert release.wait(TIMEOUT)
            return result

    return run


# ------------------------------------------------------ lectura concurrente con edición


def test_reader_is_not_blocked_and_sees_one_consistent_committed_state(env, unblocked):
    """Mientras una edición (versión 1 -> 2, cabecera y líneas) no se confirma, quien lee
    no espera y ve la versión 1 con su cabecera y sus líneas; nunca una mezcla. Tras
    confirmar, la versión 2 con todo lo nuevo."""
    with company_context(env.company):
        invoice = draft(env.scene)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(env.company):
            return services.edit_draft(
                invoice,
                user=env.user,
                notes="nuevo",
                lines=[ln(description="Nueva A"), ln(description="Nueva B")],
                expected_version=1,
            )

    t1, r1 = _in_thread(_hold(edit, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        started = time.monotonic()
        during = _sale_state(env, invoice.pk)
        assert time.monotonic() - started < 5, "La lectura esperó al bloqueo de la edición."
    finally:
        release.set()
    _join(t1)
    assert "error" not in r1, r1
    assert during == (1, "", ["Servicio"])
    assert _sale_state(env, invoice.pk) == (2, "nuevo", ["Nueva A", "Nueva B"])


def test_client_that_read_during_the_edit_gets_conflict_afterwards(env, unblocked):
    """Quien leyó la versión 1 durante la edición sin confirmar y guarda después recibe
    409 con la versión 2: lo que leyó ya no es lo guardado."""
    with company_context(env.company):
        invoice = draft(env.scene)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(env.company):
            return services.edit_draft(invoice, user=env.user, notes="A", expected_version=1)

    t1, r1 = _in_thread(_hold(edit, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        seen_version = _sale_state(env, invoice.pk)[0]
    finally:
        release.set()
    _join(t1)
    assert seen_version == 1
    with company_context(env.company), pytest.raises(VersionConflictError) as excinfo:
        services.edit_draft(invoice, user=env.user, notes="B", expected_version=seen_version)
    assert excinfo.value.extra == {"current_version": 2}
    assert _sale_state(env, invoice.pk)[:2] == (2, "A")


# ------------------------------------------------------- edición y borrado a la vez


def test_delete_waiting_on_an_edit_gets_conflict_and_deletes_nothing(env, unblocked):
    with company_context(env.company):
        invoice = draft(env.scene)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(env.company):
            return services.edit_draft(invoice, user=env.user, notes="A", expected_version=1)

    def delete():
        with company_context(env.company):
            services.delete_draft(invoice, user=env.user, expected_version=1)

    t1, r1 = _in_thread(_hold(edit, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(delete)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El borrado no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), VersionConflictError), r2
    assert r2["error"].extra == {"current_version": 2}
    assert _sale_state(env, invoice.pk) == (2, "A", ["Servicio"])
    assert _audits(env, "Invoice", invoice.pk, AuditAction.DELETE) == 0


def test_edit_waiting_on_a_delete_fails_without_resurrecting_lines(env, unblocked):
    with company_context(env.company):
        invoice = draft(env.scene)
    locked, release = threading.Event(), threading.Event()

    def delete():
        with company_context(env.company):
            services.delete_draft(invoice, user=env.user, expected_version=1)

    def edit():
        with company_context(env.company):
            services.edit_draft(
                invoice,
                user=env.user,
                notes="tarde",
                lines=[ln(description="Huérfana")],
                expected_version=1,
            )

    t1, r1 = _in_thread(_hold(delete, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(edit)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La edición no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    error = r2.get("error")
    assert isinstance(error, InvoicingError), r2
    assert error.code == "invoice_not_found"
    assert _sale_state(env, invoice.pk) is None
    with company_context(env.company):
        from apps.invoicing.models import InvoiceLine

        assert not InvoiceLine.objects.filter(invoice_id=invoice.pk).exists()
    assert _audits(env, "Invoice", invoice.pk, AuditAction.UPDATE) == 0
    assert _audits(env, "Invoice", invoice.pk, AuditAction.DELETE) == 1


def test_simultaneous_edit_and_delete_of_the_same_version_only_one_applies(env, unblocked):
    for _ in range(4):
        with company_context(env.company):
            invoice = draft(env.scene)
        start = threading.Barrier(2)

        def edit(inv=invoice, start=start):
            start.wait(TIMEOUT)
            with company_context(env.company):
                services.edit_draft(inv, user=env.user, notes="editada", expected_version=1)

        def delete(inv=invoice, start=start):
            start.wait(TIMEOUT)
            with company_context(env.company):
                services.delete_draft(inv, user=env.user, expected_version=1)

        (t1, r1), (t2, r2) = _in_thread(edit), _in_thread(delete)
        _join(t1, t2)
        assert ("error" in r1) != ("error" in r2), (r1, r2)
        state = _sale_state(env, invoice.pk)
        updates = _audits(env, "Invoice", invoice.pk, AuditAction.UPDATE)
        deletes = _audits(env, "Invoice", invoice.pk, AuditAction.DELETE)
        if "error" in r2:
            assert isinstance(r2["error"], VersionConflictError), r2
            assert state == (2, "editada", ["Servicio"])
            assert (updates, deletes) == (1, 0)
        else:
            assert r1["error"].code == "invoice_not_found", r1
            assert state is None
            assert (updates, deletes) == (0, 1)


def test_purchase_delete_waiting_on_an_edit_gets_conflict(penv, unblocked):
    with company_context(penv.company):
        invoice = pdraft(penv.scene)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(penv.company):
            return purchase_services.edit_purchase_draft(
                invoice, user=penv.user, lines=[pln(description="Otra")], expected_version=1
            )

    def delete():
        with company_context(penv.company):
            purchase_services.delete_purchase_draft(invoice, user=penv.user, expected_version=1)

    t1, r1 = _in_thread(_hold(edit, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(delete)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El borrado no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), VersionConflictError), r2
    with company_context(penv.company):
        fresh = PurchaseInvoice.objects.get(pk=invoice.pk)
        assert fresh.version == 2
        assert [line.description for line in fresh.lines.all()] == ["Otra"]
    assert _audits(penv, "PurchaseInvoice", invoice.pk, AuditAction.DELETE) == 0


# ------------------------------------------- emitir/registrar con otra sesión editando


def test_issue_waiting_on_a_lines_edit_gets_conflict_without_entry_or_number(env, unblocked):
    """Otra sesión cambia las líneas (sin confirmar); la emisión de la versión revisada
    (1) espera y, al confirmarse la edición, da 409: ni asiento, ni número, ni auditoría
    de emisión. La emisión posterior de la versión 2 toma el primer número (sin hueco) y
    contabiliza las líneas nuevas."""
    with company_context(env.company):
        invoice = draft(env.scene)
    entries = _entries(env)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(env.company):
            return services.edit_draft(
                invoice,
                user=env.user,
                lines=[ln(description="Cara", price="5000")],
                expected_version=1,
            )

    def emit():
        with company_context(env.company):
            return services.issue_invoice(invoice, user=env.user, expected_version=1)

    t1, r1 = _in_thread(_hold(edit, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(emit)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La emisión no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), VersionConflictError), r2
    assert r2["error"].extra == {"current_version": 2}
    with company_context(env.company):
        fresh = Invoice.objects.get(pk=invoice.pk)
        assert fresh.status == InvoiceStatus.DRAFT and fresh.number in (None, "")
        assert fresh.journal_entry_id is None
    assert _entries(env) == entries
    assert _audits(env, "Invoice", invoice.pk, AuditAction.ISSUE) == 0
    with company_context(env.company):
        issued = services.issue_invoice(invoice, user=env.user, expected_version=2).invoice
    assert issued.number == "FV-2026-000001"
    assert issued.total == 5000 and issued.version == 3


def test_lines_edit_waiting_on_an_issue_arrives_late_and_changes_nothing(env, unblocked):
    """En el orden contrario: la emisión de la versión 1 tiene la factura; la edición de
    líneas espera y, al confirmarse, recibe ``already_issued``. Lo emitido y su asiento
    son las líneas que el usuario revisó."""
    with company_context(env.company):
        invoice = draft(env.scene)
    locked, release = threading.Event(), threading.Event()

    def emit():
        with company_context(env.company):
            return services.issue_invoice(invoice, user=env.user, expected_version=1)

    def edit():
        with company_context(env.company):
            services.edit_draft(
                invoice,
                user=env.user,
                lines=[ln(description="Cara", price="5000")],
                expected_version=1,
            )

    t1, r1 = _in_thread(_hold(emit, locked, release))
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
    with company_context(env.company):
        fresh = Invoice.objects.get(pk=invoice.pk)
        assert fresh.status == InvoiceStatus.ISSUED and fresh.version == 2
        assert [line.description for line in fresh.lines.all()] == ["Servicio"]
        assert fresh.total == 1000
        entry = JournalEntry.objects.get(pk=fresh.journal_entry_id)
        assert sum(line.debit for line in entry.lines.all()) == 1000
    assert _audits(env, "Invoice", invoice.pk, AuditAction.UPDATE) == 0


def test_register_waiting_on_a_lines_edit_gets_conflict_without_entry_or_number(penv, unblocked):
    with company_context(penv.company):
        invoice = pdraft(penv.scene)
    entries = _entries(penv)
    locked, release = threading.Event(), threading.Event()

    def edit():
        with company_context(penv.company):
            return purchase_services.edit_purchase_draft(
                invoice,
                user=penv.user,
                lines=[pln(description="Más caro", price="2000")],
                supplier_total=Decimal("2000"),
                expected_version=1,
            )

    def reg():
        with company_context(penv.company):
            return purchase_services.register_purchase_invoice(
                invoice, user=penv.user, expected_version=1
            )

    t1, r1 = _in_thread(_hold(edit, locked, release))
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(reg)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "El registro no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), VersionConflictError), r2
    with company_context(penv.company):
        fresh = PurchaseInvoice.objects.get(pk=invoice.pk)
        assert fresh.status == PurchaseInvoiceStatus.DRAFT and fresh.journal_entry_id is None
    assert _entries(penv) == entries
    assert _audits(penv, "PurchaseInvoice", invoice.pk, AuditAction.REGISTER) == 0
    with company_context(penv.company):
        done = purchase_services.register_purchase_invoice(
            invoice, user=penv.user, expected_version=2
        ).invoice
    assert done.number == "FC-2026-000001" and done.total == 2000
