"""4a-bis: borradores de venta con fecha de emisión en un periodo cerrado.

La factura no se emite con la fecha cerrada ni se traslada en silencio: el usuario
confirma emitir con la fecha de hoy (``confirmed_issue_date``) dentro del mismo
ejercicio. Tratamiento provisional, POR VERIFICAR con asesor."""

import datetime

import pytest

from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod, PeriodStatus
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import InvoiceSequence, InvoiceStatus
from apps.invoicing.services import InvoicingError
from tests.conftest import company_host

from .helpers import draft, issue
from .test_api import INVOICES, _payload

pytestmark = pytest.mark.django_db

TODAY = datetime.date(2026, 3, 20)
JAN = datetime.date(2026, 1, 15)


@pytest.fixture
def api(client_for, company_a):
    def _api(user):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company_a),
        )
        return client

    return _api


@pytest.fixture
def ctx(company_a, scene, monkeypatch):
    monkeypatch.setattr(accounting, "today", lambda: TODAY)
    with company_context(company_a):
        yield scene


def _close_until(day, user):
    for period in AccountingPeriod.objects.filter(start_date__lte=day).order_by("start_date"):
        if period.status != PeriodStatus.CLOSED:
            accounting.close_period(period, user=user)


def _confirmed(scene, invoice, value):
    return services.issue_invoice(invoice, user=scene.admin, confirmed_issue_date=value)


def test_closed_draft_date_requires_confirmation(ctx, admin_a):
    _close_until(JAN, admin_a)
    invoice = draft(ctx, issue_date=JAN)
    with pytest.raises(InvoicingError) as exc:
        issue(ctx, invoice)
    assert exc.value.code == "issue_period_closed"
    assert exc.value.field == "issue_date"
    assert not InvoiceSequence.objects.exists()
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.DRAFT
    assert invoice.issue_date == JAN


def test_confirmed_today_issues_with_todays_date(ctx, admin_a):
    _close_until(JAN, admin_a)
    invoice = draft(ctx, issue_date=JAN)
    result = _confirmed(ctx, invoice, TODAY).invoice
    assert result.status == InvoiceStatus.ISSUED
    assert result.issue_date == TODAY
    assert result.number == "FV-2026-000001"
    entry = result.journal_entry
    assert entry.date == TODAY
    assert entry.document_date == TODAY
    assert entry.operation_date is None  # la fecha de entrega no se lleva al asiento
    log = AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(result.pk), action=AuditAction.ISSUE
    )
    assert log.changes["issue_date"] == TODAY.isoformat()
    assert log.changes["draft_issue_date"] == JAN.isoformat()


@pytest.mark.parametrize("value", [datetime.date(2026, 2, 1), datetime.date(2026, 3, 19)])
def test_confirmation_must_be_today(ctx, admin_a, value):
    _close_until(JAN, admin_a)
    invoice = draft(ctx, issue_date=JAN)
    with pytest.raises(InvoicingError) as exc:
        _confirmed(ctx, invoice, value)
    assert exc.value.code == "invalid_date"
    assert not InvoiceSequence.objects.exists()


def test_confirmation_without_closed_period_is_rejected(ctx):
    invoice = draft(ctx, issue_date=datetime.date(2026, 3, 10))
    with pytest.raises(InvoicingError) as exc:
        _confirmed(ctx, invoice, TODAY)
    assert exc.value.code == "invalid_date"
    assert issue(ctx, invoice).invoice.issue_date == datetime.date(2026, 3, 10)


def test_draft_without_date_ignores_closed_periods(ctx, admin_a):
    _close_until(JAN, admin_a)
    assert issue(ctx, draft(ctx, issue_date=None)).invoice.issue_date == TODAY


def test_locked_period_is_not_moved(ctx, admin_a):
    _close_until(datetime.date(2025, 12, 1), admin_a)
    january = AccountingPeriod.objects.get(start_date=datetime.date(2026, 1, 1))
    accounting.lock_period(january, user=admin_a)
    invoice = draft(ctx, issue_date=JAN)
    with pytest.raises(InvoicingError) as exc:
        issue(ctx, invoice)
    assert exc.value.code == "period_unavailable"
    with pytest.raises(InvoicingError) as exc:
        _confirmed(ctx, invoice, TODAY)
    assert exc.value.code == "invalid_date"


def test_closed_date_of_previous_fiscal_year_is_not_moved(ctx, admin_a):
    _close_until(datetime.date(2025, 12, 1), admin_a)
    invoice = draft(ctx, issue_date=datetime.date(2025, 12, 15))
    with pytest.raises(InvoicingError) as exc:
        _confirmed(ctx, invoice, TODAY)
    assert exc.value.code == "period_unavailable"
    assert "ejercicio" in str(exc.value)
    assert not InvoiceSequence.objects.exists()


def test_due_date_before_today_still_blocks(ctx, admin_a):
    _close_until(JAN, admin_a)
    invoice = draft(ctx, issue_date=JAN, due_date=datetime.date(2026, 2, 15))
    with pytest.raises(InvoicingError) as exc:
        _confirmed(ctx, invoice, TODAY)
    assert exc.value.code == "before_issue"
    assert not InvoiceSequence.objects.exists()


def test_api_confirmation_and_idempotent_replay(api, scene, admin_a, company_a, monkeypatch):
    monkeypatch.setattr(accounting, "today", lambda: TODAY)
    client = api(admin_a)
    pk = client.post(INVOICES, _payload(scene, issue_date=JAN.isoformat()), format="json").data[
        "id"
    ]
    with company_context(company_a):
        _close_until(JAN, admin_a)
    url = f"{INVOICES}{pk}/issue/"
    refused = client.post(url, {"expected_version": 1}, format="json")
    assert refused.status_code == 400
    assert refused.data["code"] == "issue_period_closed"
    body = {"expected_version": 1, "confirmed_issue_date": TODAY.isoformat()}
    result = client.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="late-sale")
    assert result.status_code == 200, result.data
    assert result.data["issue_date"] == TODAY.isoformat()
    assert result.data["number"] == "FV-2026-000001"
    replay = client.post(url, body, format="json", HTTP_IDEMPOTENCY_KEY="late-sale")
    assert replay["Idempotent-Replayed"] == "true"
    bad = client.post(
        url, {"expected_version": 2, "confirmed_issue_date": "2026-03-20T00:00"}, format="json"
    )
    assert bad.status_code == 400
