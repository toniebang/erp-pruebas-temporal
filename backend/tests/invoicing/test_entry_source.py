"""Campo ``source`` de ``GET /api/accounting/entries/``: asiento de una factura de venta
emitida (``sales_invoice``), de una factura de compra registrada (``purchase_invoice``)
o manual / reversión (null). Sin consultas por asiento y aislado por empresa."""

from decimal import Decimal as D

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting import services as accounting
from apps.core.tenancy import company_context

from .helpers import draft, issue, ln
from .purchase_helpers import pdraft, pln, register

pytestmark = pytest.mark.django_db

ENTRIES = "/api/accounting/entries/"


def _by_id(client):
    response = client.get(ENTRIES)
    assert response.status_code == 200, response.data
    return {e["id"]: e for e in response.json()["results"]}


def test_sales_invoice_entry_is_marked(scene, company_a, admin_a, client_for):
    with company_context(company_a):
        invoice = issue(scene, draft(scene, [ln(price="1000")])).invoice
        manual = accounting.create_entry(
            journal=scene.journal,
            date=invoice.journal_entry.date,
            description="Manual",
            document_reference="M-1",
            lines=[
                accounting.LineInput(account=scene.accounts["571"], debit=D("1000")),
                accounting.LineInput(account=scene.accounts["701"], credit=D("1000")),
            ],
            user=admin_a,
        )
    entries = _by_id(client_for(admin_a, company_a))
    entry = entries[invoice.journal_entry_id]
    assert entry["source"] == "sales_invoice"
    assert entry["total_debit"] == entry["total_credit"]
    assert entries[manual.pk]["source"] is None
    detail = client_for(admin_a, company_a).get(f"{ENTRIES}{invoice.journal_entry_id}/").json()
    assert detail["source"] == "sales_invoice"


def test_purchase_invoice_entry_is_marked(pscene, company_a, admin_a, client_for):
    with company_context(company_a):
        invoice = register(pscene, pdraft(pscene, [pln(price="2500")])).invoice
    entry = _by_id(client_for(admin_a, company_a))[invoice.journal_entry_id]
    assert entry["source"] == "purchase_invoice"
    assert entry["total_debit"] == entry["total_credit"]


def test_entry_source_without_extra_queries_per_entry(scene, company_a, admin_a, client_for):
    client = client_for(admin_a, company_a)

    def count():
        with CaptureQueriesContext(connection) as ctx:
            assert client.get(ENTRIES).status_code == 200
        return len(ctx.captured_queries)

    with company_context(company_a):
        issue(scene, draft(scene, [ln(price="1000")]))
    before = count()
    with company_context(company_a):
        for _ in range(3):
            issue(scene, draft(scene, [ln(price="1000")]))
    assert count() == before


def test_entry_source_is_isolated_by_company(
    scene, scene_b, company_a, company_b, admin_a, admin_b, client_for
):
    with company_context(company_b):
        foreign = issue(scene_b, draft(scene_b, [ln(price="9000")])).invoice
    with company_context(company_a):
        own = issue(scene, draft(scene, [ln(price="1000")])).invoice
    entries = _by_id(client_for(admin_a, company_a))
    assert foreign.journal_entry_id not in entries
    assert entries[own.journal_entry_id]["source"] == "sales_invoice"
    response = client_for(admin_a, company_a).get(f"{ENTRIES}{foreign.journal_entry_id}/")
    assert response.status_code == 404
