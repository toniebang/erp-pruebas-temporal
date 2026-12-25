"""Dashboard de Inicio: arreglos de la revisión de seguridad (función C).

- M1: caché de la respuesta de GET /api/dashboard/. Acierto con menos consultas; se
  invalida con un asiento, una reversión, un cambio de estado de periodo, un ejercicio
  nuevo, una factura (alta, cambio, borrado) y al cambiar de día; nunca se comparte
  entre empresas; los permisos se comprueban antes de leerla; los nombres de cuenta del
  gráfico 2 siempre al día.
- B1: las tareas del dashboard sin ``items``, ``page``, ``pages`` ni ``difference``.
"""

import dataclasses
import datetime

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting import dashboard, reports, services
from apps.accounting.dashboard_views import TASK_DETAIL_KEYS
from apps.accounting.models import AccountingPeriod, FiscalYear
from apps.core.models import Membership, Role
from apps.core.tenancy import company_context
from apps.invoicing import services as invoicing

from ..invoicing.helpers import build_scene, ln
from .helpers import reverse_entry
from .test_dashboard import URL, M, entry, get, kpi, make_accounts

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _empty_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def acc(company_a, admin_a):
    return make_accounts(company_a, admin_a)


@pytest.fixture
def today(company_a):
    with company_context(company_a):
        return services.today()


def _queries(client):
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(URL)
        assert response.status_code == 200, response.content
    return response.json(), len(ctx.captured_queries)


# ------------------------------------------------------------------------- M1: caché


def test_second_request_is_served_from_cache(client_for, company_a, admin_a, acc, today):
    client = client_for(admin_a, company_a)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 5 * M, today)
    entry(company_a, admin_a, acc["6011"], acc["5211"], 2 * M, today)
    first, computed = _queries(client)
    second, cached = _queries(client)
    assert second == first
    assert cached < computed - 5


def test_new_entry_and_reversal_invalidate(client_for, company_a, admin_a, acc, today):
    client = client_for(admin_a, company_a)
    original = entry(company_a, admin_a, acc["5211"], acc["7011"], 5 * M, today)
    before = get(client)
    assert kpi(before, "revenue") == 5 * M
    entry(company_a, admin_a, acc["5211"], acc["7011"], 3 * M, today)
    after = get(client)
    assert kpi(after, "revenue") == 8 * M
    assert after["last_posting_number"] == before["last_posting_number"] + 1
    assert after["latest_entries"][0]["id"] != before["latest_entries"][0]["id"]
    with company_context(company_a):
        reverse_entry(original, date=today, user=admin_a)
    assert kpi(get(client), "revenue") == 3 * M


def test_cache_is_never_shared_between_companies(
    client_for, company_a, admin_a, company_b, admin_b, acc, today
):
    acc_b = make_accounts(company_b, admin_b)
    entry(company_a, admin_a, acc["5211"], acc["7011"], 5 * M, today)
    entry(company_b, admin_b, acc_b["5211"], acc_b["7011"], 9 * M, today)
    client_a = client_for(admin_a, company_a)
    client_b = client_for(admin_b, company_b)
    # Misma moneda, mismo día y mismo last_posting_number en ambas empresas: solo la
    # empresa distingue las claves.
    a1, b1 = get(client_a), get(client_b)
    assert a1["last_posting_number"] == b1["last_posting_number"]
    for _ in range(2):  # con la caché ya caliente en las dos
        a, b = get(client_a), get(client_b)
        assert kpi(a, "revenue") == 5 * M
        assert kpi(b, "revenue") == 9 * M
        assert a["fiscal_year"]["id"] != b["fiscal_year"]["id"]
        assert {e["id"] for e in a["latest_entries"]}.isdisjoint(
            e["id"] for e in b["latest_entries"]
        )


def test_cache_key_contains_company_and_changes_with_today(company_a, admin_a, company_b, admin_b):
    with company_context(company_a):
        ctx_a = reports._start(admin_a)
        key_a = dashboard.cache_key(ctx_a)
        tomorrow = dataclasses.replace(ctx_a, today=ctx_a.today + datetime.timedelta(days=1))
        assert dashboard.cache_key(tomorrow) != key_a
        other_currency = dataclasses.replace(ctx_a, currency="EUR")
        assert dashboard.cache_key(other_currency) != key_a
    with company_context(company_b):
        key_b = dashboard.cache_key(reports._start(admin_b))
    assert key_a.split(":")[2] == str(company_a.pk)
    assert key_b.split(":")[2] == str(company_b.pk)
    assert key_a != key_b


def test_period_status_change_invalidates(client_for, company_a, admin_a, acc, today):
    client = client_for(admin_a, company_a)
    before = get(client)
    first = before["periods"]["items"][0]
    assert first["status"] == "open"
    with company_context(company_a):
        services.lock_period(AccountingPeriod.objects.get(pk=first["id"]), user=admin_a)
    after = get(client)
    assert after["periods"]["items"][0]["status"] == "locked"
    assert after["last_posting_number"] == before["last_posting_number"]


def test_new_fiscal_year_changes_the_key(company_a, admin_a):
    with company_context(company_a):
        ctx = reports._start(admin_a)
        key = dashboard.cache_key(ctx)
        last = FiscalYear.objects.order_by("-start_date").first()
        services.create_fiscal_year(
            start_date=last.end_date + datetime.timedelta(days=1),
            end_date=last.end_date.replace(year=last.end_date.year + 1),
            user=admin_a,
        )
        assert dashboard.cache_key(ctx) != key


def _sales_task(body):
    return next(t for t in body["tasks"]["tasks"] if t["key"] == "sales")


def test_draft_invoices_invalidate(client_for, company_a, admin_a, today):
    with company_context(company_a):
        scene = build_scene(company_a, admin_a)
    client = client_for(admin_a, company_a)
    assert _sales_task(get(client))["count"] == 0
    with company_context(company_a):
        invoice = invoicing.create_draft(
            user=admin_a, customer=scene.customer, lines=[ln()], issue_date=today
        )
    assert _sales_task(get(client))["count"] == 1
    # Cambio de fecha fuera del ejercicio en curso: deja de contar (sin asiento nuevo).
    with company_context(company_a):
        outside = FiscalYear.objects.order_by("start_date").first().start_date
        invoicing.edit_draft(
            invoice, user=admin_a, issue_date=outside, expected_version=invoice.version
        )
    assert _sales_task(get(client))["count"] == 0
    with company_context(company_a):
        again = invoicing.create_draft(
            user=admin_a, customer=scene.customer, lines=[ln()], issue_date=today
        )
    assert _sales_task(get(client))["count"] == 1
    with company_context(company_a):
        invoicing.delete_draft(again, user=admin_a)
    assert _sales_task(get(client))["count"] == 0


def test_account_rename_shows_on_cached_response(client_for, company_a, admin_a, today):
    with company_context(company_a):
        group = services.create_account(code="60", name="Compras", user=admin_a)
        purchases = services.create_account(code="601", name="Mercancías", user=admin_a)
        bank = services.create_account(code="521", name="Banco", user=admin_a)
    entry(company_a, admin_a, purchases, bank, 2 * M, today)
    client = client_for(admin_a, company_a)
    first, _ = _queries(client)
    assert first["expenses_by_nature"]["groups"][0]["name"] == "Compras"
    with company_context(company_a):
        services.rename_account(group, name="Compras de mercancías", user=admin_a)
    second, _ = _queries(client)
    assert second["expenses_by_nature"]["groups"][0]["name"] == "Compras de mercancías"
    assert second["generated_at"] == first["generated_at"]  # servida de la caché


def test_permissions_are_checked_before_the_cache(
    client_for, company_a, admin_a, make_user, acc, today
):
    viewer = make_user("viewer@example.com")
    membership = Membership.objects.create(
        user=viewer, company=company_a, role=Role.VIEWER, can_view_dashboard=True
    )
    entry(company_a, admin_a, acc["5211"], acc["7011"], 5 * M, today)
    client = client_for(viewer, company_a)
    assert client.get(URL).status_code == 200  # caché caliente
    membership.can_view_dashboard = False
    membership.save(update_fields=["can_view_dashboard"])
    response = client.get(URL)
    assert response.status_code == 403
    assert b"5000000" not in response.content


# ------------------------------------------------------------------------- B1: tareas


def test_tasks_carry_no_lists_or_differences(client_for, company_a, admin_a, today):
    with company_context(company_a):
        scene = build_scene(company_a, admin_a)
        invoicing.create_draft(
            user=admin_a, customer=scene.customer, lines=[ln()], issue_date=today
        )
    client = client_for(admin_a, company_a)
    response = client.get(URL)
    assert response.status_code == 200
    tasks = response.json()["tasks"]["tasks"]
    for task in tasks:
        assert not set(TASK_DETAIL_KEYS) & set(task), task
    assert _sales_task(response.json()) == {"key": "sales", "status": "pending", "count": 1}
    issued = next(t for t in tasks if t["key"] == "issued")
    assert set(issued) == {"key", "status", "count"}
    periods = next(t for t in tasks if t["key"] == "periods")
    assert set(periods) == {"key", "status", "count", "available"}
    assert b"Cliente Uno" not in response.content
    # La vista close-status no cambia: sigue con la lista y la diferencia.
    year = response.json()["fiscal_year"]["id"]
    close = client.get(f"/api/accounting/fiscal-years/{year}/close-status/").json()
    close_sales = next(t for t in close["tasks"] if t["key"] == "sales")
    assert close_sales["items"][0]["label"] == "Cliente Uno SL"
    assert "difference" in next(t for t in close["tasks"] if t["key"] == "issued")
