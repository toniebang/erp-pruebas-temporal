"""Segunda vuelta de concurrencia de la función 6a: el cerrojo FOR SHARE de la empresa en
borradores y emisión frente a cambio de moneda base, datos fiscales, configuración de
facturación, asientos manuales, estado de los periodos y edición del cliente.

Cada prueba crea y CONFIRMA su propia empresa (nombre único), como
``test_adversarial_concurrency.py``. Marca ``exclusive``: varias transacciones esperan a
la vez dentro del ``lock_timeout``. ``company_context`` abre la transacción, así que el
hilo que "retiene" mantiene sus bloqueos hasta que se suelta.
"""

import threading
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, connection

from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod, JournalEntry
from apps.accounting.services import AccountingError
from apps.core.models import Company, Currency, Membership, Role, User
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import Invoice, InvoiceStatus
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services

from ..accounting.test_concurrency import (
    TIMEOUT,
    _in_thread,
    _join,
    _sessions_waiting_on_lock,
    _wait_until,
)
from .helpers import DAY, build_scene, draft, ln

pytestmark = pytest.mark.exclusive

D = Decimal
DEADLOCK = "40P01"


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def env(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company = Company.all_objects.create(name=f"Facturas 2a vuelta {tag}")
        user = User.objects.create_user(f"facturas-2v-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            scene = build_scene(company, user)
        yield SimpleNamespace(company=company, user=user, scene=scene)


@pytest.fixture
def unblocked(django_db_blocker):
    with django_db_blocker.unblock():
        yield


def _in(env, fn):
    def run():
        with company_context(env.company):
            return fn()

    return run


def _hold(env, fn):
    """Ejecuta fn en un hilo, en la transacción de company_context, y no confirma hasta
    que se suelta. Devuelve (hilo, resultado, alcanzado, soltar)."""
    reached, release = threading.Event(), threading.Event()

    def run():
        with company_context(env.company):
            value = fn()
            reached.set()
            assert release.wait(TIMEOUT)
            return value

    thread, outcome = _in_thread(run)
    assert reached.wait(TIMEOUT), outcome
    return thread, outcome, release


def _waiting_then_release(release, count=1, what="La operación no esperó."):
    try:
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= count), what
    finally:
        release.set()


def _no_deadlock(*outcomes):
    for outcome in outcomes:
        error = outcome.get("error")
        sqlstate = getattr(getattr(error, "__cause__", None), "sqlstate", None)
        assert sqlstate != DEADLOCK, outcome


def _issue(env, invoice):
    return _in(env, lambda: services.issue_invoice(invoice, user=env.user))


def _drafts(env, n, **kwargs):
    with company_context(env.company):
        return [draft(env.scene, **kwargs) for _ in range(n)]


def _march_period(env):
    with company_context(env.company):
        return AccountingPeriod.objects.get(start_date__lte=DAY, end_date__gte=DAY)


def _manual_entry(env, reference="MAN-1"):
    scene = env.scene
    return accounting.create_entry(
        journal=scene.journal,
        date=DAY,
        description="Manual",
        document_reference=reference,
        document_date=DAY,
        lines=[
            accounting.LineInput(
                account=scene.accounts["411"], debit=D("50"), party=scene.customer
            ),
            accounting.LineInput(account=scene.accounts["701"], credit=D("50")),
        ],
        user=env.user,
    )


# ======================================================= emisión en curso (retenida)


def test_issue_in_progress_does_not_block_creating_editing_or_deleting_other_drafts(env, unblocked):
    target, to_edit, to_delete = _drafts(env, 3)
    t1, r1, release = _hold(env, lambda: services.issue_invoice(target, user=env.user))
    try:

        def others():
            draft(env.scene)
            services.edit_draft(to_edit, user=env.user, notes="cambiada")
            services.delete_draft(to_delete, user=env.user)

        t2, r2 = _in_thread(_in(env, others))
        t2.join(10)
        assert not t2.is_alive(), "Los borradores esperaron a la emisión (FOR SHARE compatible)."
    finally:
        release.set()
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)


def test_base_currency_change_waits_for_an_issue_and_is_rejected(env, unblocked):
    (invoice,) = _drafts(env, 1)
    t1, r1, release = _hold(env, lambda: services.issue_invoice(invoice, user=env.user))
    t2, r2 = _in_thread(
        _in(env, lambda: accounting.change_base_currency(currency=Currency.EUR, user=env.user))
    )
    _waiting_then_release(release)
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError), r2
    with company_context(env.company):
        assert Company.objects.get().base_currency == Currency.XAF


def test_settings_edit_waits_for_an_issue_in_progress_without_deadlock(env, unblocked):
    (invoice,) = _drafts(env, 1)
    t1, r1, release = _hold(env, lambda: services.issue_invoice(invoice, user=env.user))
    t2, r2 = _in_thread(
        _in(
            env,
            lambda: services.update_invoicing_settings(
                user=env.user, extra_revenue_prefixes=["75"]
            ),
        )
    )
    _waiting_then_release(release, what="La configuración no esperó a la emisión.")
    _join(t1, t2)
    _no_deadlock(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)


def test_period_lock_waits_for_an_issue_in_progress_and_the_invoice_stays_issued(env, unblocked):
    (invoice,) = _drafts(env, 1)
    period = _march_period(env)
    t1, r1, release = _hold(env, lambda: services.issue_invoice(invoice, user=env.user))
    t2, r2 = _in_thread(_in(env, lambda: accounting.lock_period(period, user=env.user)))
    _waiting_then_release(release, what="El bloqueo del periodo no esperó a la emisión.")
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        assert Invoice.objects.get(pk=invoice.pk).status == InvoiceStatus.ISSUED


def test_manual_entry_waits_for_an_issue_in_progress_without_deadlock(env, unblocked):
    (invoice,) = _drafts(env, 1)
    t1, r1, release = _hold(env, lambda: services.issue_invoice(invoice, user=env.user))
    t2, r2 = _in_thread(_in(env, lambda: _manual_entry(env)))
    _waiting_then_release(release, what="El asiento no esperó al número de registro.")
    _join(t1, t2)
    _no_deadlock(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)


# ===================================================== otra operación retenida primero


def test_issue_waits_for_a_manual_entry_in_progress_without_deadlock(env, unblocked):
    (invoice,) = _drafts(env, 1)
    t1, r1, release = _hold(env, lambda: _manual_entry(env))
    t2, r2 = _in_thread(_issue(env, invoice))
    _waiting_then_release(release, what="La emisión no esperó al asiento.")
    _join(t1, t2)
    _no_deadlock(r1, r2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        registration = sorted(JournalEntry.objects.values_list("registration_number", flat=True))
    assert registration == [1, 2]


def test_issue_waits_for_a_settings_edit_and_rejects_a_line_whose_prefix_was_removed(
    env, unblocked
):
    with company_context(env.company):
        other = accounting.create_account(code="758", name="Otros", user=env.user)
        services.update_invoicing_settings(user=env.user, extra_revenue_prefixes=["75"])
        invoice = draft(env.scene, [ln(account=other)])
    t1, r1, release = _hold(
        env, lambda: services.update_invoicing_settings(user=env.user, extra_revenue_prefixes=[])
    )
    t2, r2 = _in_thread(_issue(env, invoice))
    _waiting_then_release(release, what="La emisión no esperó a la configuración.")
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), InvoicingError), r2
    assert "no está admitida" in str(r2["error"])


def test_issue_waits_for_a_journal_change_and_posts_to_the_new_journal(env, unblocked):
    (invoice,) = _drafts(env, 1)
    with company_context(env.company):
        other = accounting.create_journal(code="VE2", name="Ventas 2", user=env.user)
    t1, r1, release = _hold(
        env, lambda: services.update_invoicing_settings(user=env.user, sales_journal=other)
    )
    t2, r2 = _in_thread(_issue(env, invoice))
    _waiting_then_release(release)
    _join(t1, t2)
    assert "error" not in r1 and "error" not in r2, (r1, r2)
    with company_context(env.company):
        entry = JournalEntry.objects.get(pk=r2["value"].invoice.journal_entry_id)
    assert entry.journal_id == other.pk


def test_issue_waits_for_a_period_lock_and_is_rejected_with_a_business_error(env, unblocked):
    (invoice,) = _drafts(env, 1)
    period = _march_period(env)
    t1, r1, release = _hold(env, lambda: accounting.lock_period(period, user=env.user))
    try:
        # Crear un borrador no toca el periodo: no espera.
        t3, r3 = _in_thread(_in(env, lambda: draft(env.scene)))
        t3.join(10)
        assert not t3.is_alive() and "error" not in r3, r3
    except BaseException:
        release.set()
        raise
    t2, r2 = _in_thread(_issue(env, invoice))
    _waiting_then_release(release)
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), InvoicingError), r2
    assert "bloqueado" in str(r2["error"])


def test_draft_create_edit_and_delete_wait_for_a_fiscal_profile_edit(env, unblocked):
    to_edit, to_delete = _drafts(env, 2)
    t1, r1, release = _hold(
        env, lambda: services.update_fiscal_profile(user=env.user, region="Litoral")
    )
    threads = [
        _in_thread(_in(env, lambda: draft(env.scene))),
        _in_thread(_in(env, lambda: services.edit_draft(to_edit, user=env.user, notes="x"))),
        _in_thread(_in(env, lambda: services.delete_draft(to_delete, user=env.user))),
    ]
    _waiting_then_release(release, count=3, what="Los borradores no esperaron a la empresa.")
    _join(t1, *(t for t, _ in threads))
    outcomes = [r for _, r in threads]
    _no_deadlock(r1, *outcomes)
    assert "error" not in r1 and all("error" not in r for r in outcomes), (r1, outcomes)


def test_draft_created_during_a_base_currency_change_gets_a_business_error(env, unblocked):
    t1, r1, release = _hold(
        env, lambda: accounting.change_base_currency(currency=Currency.EUR, user=env.user)
    )
    t2, r2 = _in_thread(_in(env, lambda: draft(env.scene)))
    _waiting_then_release(release)
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), InvoicingError), r2
    assert "XAF" in str(r2["error"])


def test_base_currency_change_waits_for_a_capital_edit_and_sees_the_new_capital(env, unblocked):
    with company_context(env.company):
        accounting.change_base_currency(currency=Currency.EUR, user=env.user)
    t1, r1, release = _hold(
        env, lambda: services.update_fiscal_profile(user=env.user, share_capital=D("1000.50"))
    )
    t2, r2 = _in_thread(
        _in(env, lambda: accounting.change_base_currency(currency=Currency.XAF, user=env.user))
    )
    _waiting_then_release(release)
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), AccountingError) and "capital" in str(r2["error"]), r2


def test_capital_edit_waits_for_a_base_currency_change_and_checks_the_new_currency(env, unblocked):
    with company_context(env.company):
        accounting.change_base_currency(currency=Currency.EUR, user=env.user)
        services.update_fiscal_profile(user=env.user, share_capital=D("1000"))
    t1, r1, release = _hold(
        env, lambda: accounting.change_base_currency(currency=Currency.XAF, user=env.user)
    )
    t2, r2 = _in_thread(
        _in(env, lambda: services.update_fiscal_profile(user=env.user, share_capital=D("1000.50")))
    )
    _waiting_then_release(release)
    _join(t1, t2)
    assert "error" not in r1, r1
    assert isinstance(r2.get("error"), InvoicingError) and "decimales" in str(r2["error"]), r2


# ============================================================ cliente editado a la vez


def _issue_during_party_change(env, change):
    (invoice,) = _drafts(env, 1)
    customer = env.scene.customer
    t1, r1, release = _hold(env, lambda: change(customer))
    t2, r2 = _in_thread(_issue(env, invoice))
    _waiting_then_release(release, what="La emisión no esperó a la edición del cliente.")
    _join(t1, t2)
    assert "error" not in r1, r1
    return r2


def test_issue_waits_for_a_customer_edit_and_snapshots_the_new_data(env, unblocked):
    r2 = _issue_during_party_change(
        env,
        lambda party: party_services.edit_party(
            party, user=env.user, name="Cliente Renombrado SL", tax_id="c-999"
        ),
    )
    assert "error" not in r2, r2
    invoice = r2["value"].invoice
    assert invoice.customer_name == "Cliente Renombrado SL"
    assert invoice.customer_tax_id == "C-999"


def test_entry_description_uses_the_same_customer_name_as_the_snapshot(env, unblocked):
    r2 = _issue_during_party_change(
        env,
        lambda party: party_services.edit_party(party, user=env.user, name="Cliente Nuevo SL"),
    )
    invoice = r2["value"].invoice
    with company_context(env.company):
        entry = JournalEntry.objects.get(pk=invoice.journal_entry_id)
    assert invoice.customer_name in entry.description


def test_customer_unmarked_during_issue_gives_a_business_error(env, unblocked):
    r2 = _issue_during_party_change(
        env, lambda party: party_services.edit_party(party, user=env.user, is_customer=False)
    )
    assert isinstance(r2.get("error"), InvoicingError), r2


def test_customer_deactivated_during_issue_is_rejected_with_a_domain_error(env, unblocked):
    r2 = _issue_during_party_change(
        env, lambda party: party_services.set_party_active(party, is_active=False, user=env.user)
    )
    error = r2.get("error")
    assert error is not None, r2
    assert not isinstance(error, DatabaseError), error


# ================================================================ mezcla simultánea


def test_mixed_concurrent_operations_never_deadlock_and_keep_numbers_consecutive(env, unblocked):
    issues = _drafts(env, 4)
    (to_edit,) = _drafts(env, 1)
    with company_context(env.company):
        may = AccountingPeriod.objects.filter(start_date__month=5, start_date__year=2026).get()
    ops = [
        *[lambda inv=inv: services.issue_invoice(inv, user=env.user) for inv in issues],
        lambda: _manual_entry(env, "MAN-1"),
        lambda: _manual_entry(env, "MAN-2"),
        lambda: services.update_invoicing_settings(user=env.user, extra_revenue_prefixes=["75"]),
        lambda: services.update_fiscal_profile(user=env.user, region="Centro Sur"),
        lambda: draft(env.scene),
        lambda: draft(env.scene),
        lambda: services.edit_draft(to_edit, user=env.user, lines=[ln(price="2")]),
        lambda: accounting.lock_period(may, user=env.user),
        lambda: party_services.edit_party(env.scene.customer, user=env.user, city="Ebebiyín"),
    ]
    barrier = threading.Barrier(len(ops))

    def run(op):
        barrier.wait(TIMEOUT)
        return op()

    threads = [_in_thread(_in(env, lambda op=op: run(op))) for op in ops]
    _join(*(t for t, _ in threads))
    outcomes = [r for _, r in threads]
    _no_deadlock(*outcomes)
    assert all("error" not in r for r in outcomes), [r.get("error") for r in outcomes]
    with company_context(env.company):
        numbers = sorted(
            Invoice.objects.filter(status=InvoiceStatus.ISSUED).values_list(
                "sequence_number", flat=True
            )
        )
        cities = set(
            Invoice.objects.filter(status=InvoiceStatus.ISSUED).values_list(
                "customer_city", flat=True
            )
        )
    assert numbers == [1, 2, 3, 4]
    assert cities <= {"Bata", "Ebebiyín"}
