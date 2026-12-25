"""Concurrencia real (varias conexiones) del control de versión de los borradores
(hallazgo menor 5 de la F6): dos o más ediciones con la misma ``expected_version`` sobre
la misma factura; solo una gana y las demás reciben ``version_conflict`` sin cambiar
nada (ni la fila ni las líneas ni la auditoría).

Mismo esquema que ``test_delivery_date_concurrency.py`` (empresa propia confirmada con
nombre único en la base de PRUEBAS; marca ``exclusive``).
"""

import threading
import uuid
from types import SimpleNamespace

import pytest
from django.db import connection, transaction

from apps.core.models import AuditAction, AuditLog, Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services, services
from apps.invoicing.models import Invoice, InvoiceStatus, PurchaseInvoice
from apps.invoicing.services import VersionConflictError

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
    company = Company.all_objects.create(name=f"Concurrencia versión {label} {tag}")
    user = User.objects.create_user(f"concurrencia-version-{label}-{tag}@example.com", "x")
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


def _updates(env, model, pk):
    with company_context(env.company):
        return AuditLog.objects.filter(
            object_type=f"invoicing.{model}", object_id=str(pk), action=AuditAction.UPDATE
        ).count()


def test_waiting_edit_with_same_version_gets_conflict_after_the_first_commits(env, unblocked):
    """La primera edición (versión 1) tiene la factura bloqueada sin confirmar; la
    segunda, también con la versión 1, espera al bloqueo y, al confirmarse la primera,
    lee la versión 2 y se rechaza sin pisar nada."""
    with company_context(env.company):
        invoice = draft(env.scene)
    locked, release = threading.Event(), threading.Event()

    def first():
        with company_context(env.company), transaction.atomic():
            services.edit_draft(invoice, user=env.user, notes="Ana", expected_version=1)
            locked.set()
            assert release.wait(TIMEOUT)

    def second():
        with company_context(env.company):
            services.edit_draft(
                invoice,
                user=env.user,
                notes="Luis",
                lines=[ln(description="Pisada", price="9")],
                expected_version=1,
            )

    t1, r1 = _in_thread(first)
    try:
        assert locked.wait(TIMEOUT), r1
        t2, r2 = _in_thread(second)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), "La segunda no esperó."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1, r1
    error = r2.get("error")
    assert isinstance(error, VersionConflictError), r2
    assert error.extra == {"current_version": 2}
    with company_context(env.company):
        fresh = Invoice.objects.get(pk=invoice.pk)
        assert fresh.notes == "Ana" and fresh.version == 2
        assert [line.description for line in fresh.lines.all()] == ["Servicio"]
    assert _updates(env, "Invoice", invoice.pk) == 1


def test_only_one_tab_can_reserve_a_draft(env, unblocked, client_for):
    with company_context(env.company):
        invoice = draft(env.scene)
    start = threading.Barrier(2)

    def reserve():
        client = client_for(env.user, env.company)
        start.wait(TIMEOUT)
        response = client.post(
            f"/api/invoicing/invoices/{invoice.pk}/edit-lock/",
            {"operation": "acquire", "token": str(uuid.uuid4())},
            format="json",
        )
        return response.status_code, response.data.get("code")

    threads = [_in_thread(reserve) for _ in range(2)]
    _join(*(t for t, _ in threads))
    assert sorted(r["value"] for _, r in threads) == [(200, None), (409, "invoice_locked")]


@pytest.mark.parametrize("contenders", [2, 6])
def test_simultaneous_edits_with_same_version_only_one_wins(env, unblocked, contenders):
    with company_context(env.company):
        invoice = draft(env.scene)
    start = threading.Barrier(contenders)

    def edit(n):
        start.wait(TIMEOUT)
        with company_context(env.company):
            services.edit_draft(
                invoice,
                user=env.user,
                notes=f"edición {n}",
                lines=[ln(description=f"Línea {n}", price=str(100 + n))],
                expected_version=1,
            )
            return n

    threads = [_in_thread(lambda n=n: edit(n)) for n in range(contenders)]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    winners = [r["value"] for r in results if "value" in r]
    losers = [r["error"] for r in results if "error" in r]
    assert len(winners) == 1, results
    assert len(losers) == contenders - 1
    assert all(
        isinstance(e, VersionConflictError) and e.extra == {"current_version": 2} for e in losers
    ), losers
    (winner,) = winners
    with company_context(env.company):
        fresh = Invoice.objects.get(pk=invoice.pk)
        assert fresh.version == 2 and fresh.notes == f"edición {winner}"
        assert [line.description for line in fresh.lines.all()] == [f"Línea {winner}"]
        assert fresh.total == 100 + winner
    assert _updates(env, "Invoice", invoice.pk) == 1


def test_edit_and_issue_with_same_version_only_one_applies(env, unblocked):
    """Edición y emisión simultáneas con la versión revisada (1): o se emite la versión
    revisada (y la edición falla) o se edita (y la emisión da 409). Nunca se emite una
    versión distinta de la que el usuario revisó."""
    for _ in range(3):
        with company_context(env.company):
            invoice = draft(env.scene)
        start = threading.Barrier(2)

        def edit(inv=invoice, start=start):
            start.wait(TIMEOUT)
            with company_context(env.company):
                services.edit_draft(inv, user=env.user, notes="cambio", expected_version=1)

        def emit(inv=invoice, start=start):
            start.wait(TIMEOUT)
            with company_context(env.company):
                services.issue_invoice(inv, user=env.user, expected_version=1)

        (t1, r1), (t2, r2) = _in_thread(edit), _in_thread(emit)
        _join(t1, t2)
        assert ("error" in r1) != ("error" in r2), (r1, r2)
        with company_context(env.company):
            fresh = Invoice.objects.get(pk=invoice.pk)
        if "error" in r2:
            assert isinstance(r2["error"], VersionConflictError), r2
            assert fresh.status == InvoiceStatus.DRAFT and fresh.notes == "cambio"
            assert fresh.version == 2
        else:
            assert r1["error"].code == "already_issued", r1
            assert fresh.status == InvoiceStatus.ISSUED and fresh.notes == ""
            assert fresh.version == 2


def test_simultaneous_purchase_edits_with_same_version_only_one_wins(penv, unblocked):
    with company_context(penv.company):
        invoice = pdraft(penv.scene)
    contenders = 4
    start = threading.Barrier(contenders)

    def edit(n):
        start.wait(TIMEOUT)
        with company_context(penv.company):
            purchase_services.edit_purchase_draft(
                invoice,
                user=penv.user,
                notes=f"compra {n}",
                lines=[pln(description=f"Material {n}")],
                expected_version=1,
            )
            return n

    threads = [_in_thread(lambda n=n: edit(n)) for n in range(contenders)]
    _join(*(t for t, _ in threads))
    results = [r for _, r in threads]
    winners = [r["value"] for r in results if "value" in r]
    assert len(winners) == 1, results
    assert all(isinstance(r.get("error"), VersionConflictError) for r in results if "error" in r), (
        results
    )
    (winner,) = winners
    with company_context(penv.company):
        fresh = PurchaseInvoice.objects.get(pk=invoice.pk)
        assert fresh.version == 2 and fresh.notes == f"compra {winner}"
        assert [line.description for line in fresh.lines.all()] == [f"Material {winner}"]
    assert _updates(penv, "PurchaseInvoice", invoice.pk) == 1
