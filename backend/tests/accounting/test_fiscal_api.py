"""API de ejercicios y periodos (función 4a): /api/accounting/fiscal-years/ y /periods/.

Lectura para todos los roles; crear ejercicios y bloquear, desbloquear o cerrar periodos,
solo el administrador. Parámetros y campos estrictos. Sin PUT, PATCH ni DELETE.
"""

import datetime

import pytest

from apps.accounting import services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.core.models import AuditAction, AuditLog, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import malabo_today, od_journal

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

BASE = "/api/accounting"
d = datetime.date


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


@pytest.fixture
def api(admin_a, company_a, client_for):
    return _client(client_for, admin_a, company_a)


@pytest.fixture
def as_role(company_a, admin_a, client_for, user_with_role):
    def _make(role):
        user = admin_a if role == Role.ADMIN else user_with_role(role)
        return _client(client_for, user, company_a)

    return _make


@pytest.fixture
def year_2023(company_a, admin_a):
    with company_context(company_a):
        return services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)


def _period(company, date):
    with company_context(company):
        return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


# --------------------------------------------------------------------------- ejercicios


def test_create_first_fiscal_year(api, company_a, admin_a):
    response = api.post(f"{BASE}/fiscal-years/", {"start_date": "2023-03-15"}, format="json")
    assert response.status_code == 201, response.content
    body = response.json()
    assert set(body) == {
        "id",
        "start_date",
        "end_date",
        "created_at",
        "created_by_email",
        "periods",
    }
    assert (body["start_date"], body["end_date"]) == ("2023-03-15", "2023-12-31")
    assert body["created_by_email"] == admin_a.email
    assert len(body["periods"]) == 10
    first = body["periods"][0]
    assert set(first) == {
        "id",
        "fiscal_year",
        "label",
        "start_date",
        "end_date",
        "status",
        "status_changed_at",
        "status_changed_by_email",
        "close_deadline",
        "close_overdue",
    }
    assert (first["label"], first["start_date"], first["end_date"], first["status"]) == (
        "2023-03",
        "2023-03-15",
        "2023-03-31",
        "open",
    )
    assert first["fiscal_year"] == body["id"]
    with company_context(company_a):
        log = AuditLog.objects.get(object_type="accounting.FiscalYear", object_id=str(body["id"]))
    assert (log.action, log.user) == (AuditAction.CREATE, admin_a)


def test_create_long_first_fiscal_year(api):
    response = api.post(
        f"{BASE}/fiscal-years/",
        {"start_date": "2023-07-01", "end_date": "2024-12-31"},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert len(response.json()["periods"]) == 18


def test_business_rule_errors_are_400_in_spanish(api, year_2023):
    response = api.post(f"{BASE}/fiscal-years/", {"start_date": "2024-02-01"}, format="json")
    assert response.status_code == 400
    assert "debe empezar el 2024-01-01" in response.json()["detail"]
    response = api.post(
        f"{BASE}/fiscal-years/", {"start_date": "2024-01-01", "end_date": "2025-12-31"},
        format="json",
    )  # fmt: skip
    assert response.status_code == 400
    assert "Solo el primer ejercicio" in response.json()["detail"]


def test_first_year_in_first_half_cannot_be_long_via_api(api, company_a):
    response = api.post(
        f"{BASE}/fiscal-years/", {"start_date": "2023-03-01", "end_date": "2024-12-31"},
        format="json",
    )  # fmt: skip
    assert response.status_code == 400
    assert "primer semestre" in response.json()["detail"]
    with company_context(company_a):
        assert FiscalYear.objects.count() == 0


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"start_date": 20230101},
        {"start_date": "2023-1-1"},
        {"start_date": "20230101"},
        {"start_date": "2023-02-30"},
        {"start_date": "2023-W01-1"},
        {"start_date": None},
        {"start_date": "2023-01-01", "end_date": None},
        {"start_date": "2023-01-01", "periods": 12},
        {"start_date": "2023-01-01", "company": 1},
        ["2023-01-01"],
    ],
)
def test_create_rejects_invalid_or_unknown_fields(api, company_a, body):
    response = api.post(f"{BASE}/fiscal-years/", body, format="json")
    assert response.status_code == 400, response.content
    with company_context(company_a):
        assert FiscalYear.objects.count() == 0


def test_list_and_detail_with_nested_periods(api, admin_a, company_a, year_2023):
    with company_context(company_a):
        services.create_fiscal_year(start_date=d(2024, 1, 1), user=admin_a)
    data = api.get(f"{BASE}/fiscal-years/").json()
    assert [(y["start_date"], len(y["periods"])) for y in data["results"]] == [
        ("2023-01-01", 12),
        ("2024-01-01", 12),
    ]
    detail = api.get(f"{BASE}/fiscal-years/{year_2023.pk}/").json()
    assert [p["label"] for p in detail["periods"]] == [f"2023-{m:02d}" for m in range(1, 13)]


def test_fiscal_year_list_has_no_n_plus_one(api, admin_a, company_a, django_assert_max_num_queries):
    with company_context(company_a):
        for year in range(2015, 2025):
            services.create_fiscal_year(start_date=d(year, 1, 1), user=admin_a)
        services.lock_period(AccountingPeriod.objects.get(start_date=d(2016, 5, 1)), user=admin_a)
    with django_assert_max_num_queries(12):
        data = api.get(f"{BASE}/fiscal-years/").json()
    assert data["count"] == 10
    locked = [p for y in data["results"] for p in y["periods"] if p["status"] == "locked"]
    assert [p["status_changed_by_email"] for p in locked] == [admin_a.email]


@pytest.mark.parametrize(
    "query", ["?unknown=1", "?page=1&page=2", "?page=abc", "?page=0", "?fiscal_year=1"]
)
def test_fiscal_year_list_rejects_bad_parameters(api, year_2023, query):
    assert api.get(f"{BASE}/fiscal-years/{query}").status_code == 400


def test_fiscal_year_detail_rejects_parameters(api, year_2023):
    assert api.get(f"{BASE}/fiscal-years/{year_2023.pk}/?x=1").status_code == 400


def test_fiscal_year_of_another_company_is_404(api, company_b, admin_b):
    with company_context(company_b):
        other = services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)
    assert api.get(f"{BASE}/fiscal-years/{other.pk}/").status_code == 404
    assert api.get(f"{BASE}/fiscal-years/{other.pk}/close-status/").status_code == 404
    assert api.get(f"{BASE}/fiscal-years/").json()["results"] == []


@pytest.mark.parametrize("method", ["put", "patch", "delete", "options"])
def test_fiscal_years_cannot_be_edited_or_deleted(api, year_2023, method):
    response = getattr(api, method)(
        f"{BASE}/fiscal-years/{year_2023.pk}/", {"end_date": "2024-12-31"}, format="json"
    )
    assert response.status_code in (403, 405)


# --------------------------------------------------------------------------- periodos


def test_period_list_filters(api, admin_a, company_a, year_2023):
    with company_context(company_a):
        second = services.create_fiscal_year(start_date=d(2024, 1, 1), user=admin_a)
        services.lock_period(AccountingPeriod.objects.get(start_date=d(2024, 3, 1)), user=admin_a)
        services.close_period(AccountingPeriod.objects.get(start_date=d(2023, 1, 1)), user=admin_a)
    everything = api.get(f"{BASE}/periods/?page=1").json()
    assert everything["count"] == 24
    assert everything["results"][0]["start_date"] == "2023-01-01"
    by_year = api.get(f"{BASE}/periods/?fiscal_year={second.pk}").json()
    assert by_year["count"] == 12
    locked = api.get(f"{BASE}/periods/?status=locked").json()["results"]
    assert [p["label"] for p in locked] == ["2024-03"]
    closed = api.get(f"{BASE}/periods/?status=closed&fiscal_year={year_2023.pk}").json()
    assert [p["label"] for p in closed["results"]] == ["2023-01"]


@pytest.mark.parametrize(
    "query",
    [
        "?status=draft",
        "?status=OPEN",
        "?fiscal_year=abc",
        "?fiscal_year=-1",
        "?fiscal_year=1&fiscal_year=2",
        "?year=2023",
        "?date=2023-01-01",
    ],
)
def test_period_list_rejects_bad_parameters(api, year_2023, query):
    assert api.get(f"{BASE}/periods/{query}").status_code == 400


def test_period_list_with_fiscal_year_of_another_company_is_empty(api, company_b, admin_b):
    with company_context(company_b):
        other = services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)
    assert api.get(f"{BASE}/periods/?fiscal_year={other.pk}").json()["results"] == []


def test_period_detail(api, company_a, year_2023):
    march = _period(company_a, d(2023, 3, 1))
    body = api.get(f"{BASE}/periods/{march.pk}/").json()
    assert (body["label"], body["status"], body["end_date"]) == ("2023-03", "open", "2023-03-31")
    assert api.get(f"{BASE}/periods/{march.pk}/?status=open").status_code == 400


def test_lock_unlock_and_close(api, admin_a, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    url = f"{BASE}/periods/{january.pk}"
    response = api.post(f"{url}/lock/", format="json")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "locked"
    assert body["status_changed_by_email"] == admin_a.email
    assert body["status_changed_at"] is not None
    assert api.post(f"{url}/unlock/", format="json").json()["status"] == "open"
    assert api.post(f"{url}/close/", format="json").json()["status"] == "closed"
    with company_context(company_a):
        statuses = [
            log.changes["status"]
            for log in AuditLog.objects.filter(
                object_type="accounting.AccountingPeriod", object_id=str(january.pk)
            ).order_by("id")
        ]
    assert statuses == [["open", "locked"], ["locked", "open"], ["open", "closed"]]
    # Un periodo cerrado no se reabre.
    response = api.post(f"{url}/unlock/", format="json")
    assert response.status_code == 400
    assert "cierre es definitivo" in response.json()["detail"]


def test_close_out_of_order_is_400(api, company_a, year_2023):
    march = _period(company_a, d(2023, 3, 1))
    response = api.post(f"{BASE}/periods/{march.pk}/close/", format="json")
    assert response.status_code == 400
    assert "orden cronológico" in response.json()["detail"]
    assert _period(company_a, d(2023, 3, 1)).status == PeriodStatus.OPEN


@pytest.mark.parametrize("body", [{"status": "closed"}, {"x": 1}, ["close"]])
def test_period_actions_reject_a_body(api, company_a, year_2023, body):
    january = _period(company_a, d(2023, 1, 1))
    response = api.post(f"{BASE}/periods/{january.pk}/lock/", body, format="json")
    assert response.status_code == 400
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.OPEN


def test_period_actions_reject_query_parameters(api, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    response = api.post(f"{BASE}/periods/{january.pk}/lock/?force=1", format="json")
    assert response.status_code == 400
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.OPEN


def test_period_of_another_company_is_404(api, company_b, admin_b):
    with company_context(company_b):
        services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)
    other = _period(company_b, d(2023, 1, 1))
    assert api.get(f"{BASE}/periods/{other.pk}/").status_code == 404
    assert api.post(f"{BASE}/periods/{other.pk}/lock/", format="json").status_code == 404
    assert _period(company_b, d(2023, 1, 1)).status == PeriodStatus.OPEN


@pytest.mark.parametrize("method", ["put", "patch", "delete", "options"])
def test_periods_cannot_be_edited_or_deleted(api, company_a, year_2023, method):
    january = _period(company_a, d(2023, 1, 1))
    response = getattr(api, method)(
        f"{BASE}/periods/{january.pk}/", {"status": "closed"}, format="json"
    )
    assert response.status_code in (403, 405)
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.OPEN


# --------------------------------------------------------------------------- roles


def _endpoints(company):
    jan = _period(company, d(2023, 1, 1)).pk
    feb = _period(company, d(2023, 2, 1)).pk
    return {
        "fy-list": ("get", f"{BASE}/fiscal-years/", None, 200),
        "fy-detail": ("get", f"{BASE}/fiscal-years/{_first_year(company)}/", None, 200),
        "fy-create": ("post", f"{BASE}/fiscal-years/", {"start_date": "2024-01-01"}, 201),
        "periods-list": ("get", f"{BASE}/periods/", None, 200),
        "periods-detail": ("get", f"{BASE}/periods/{jan}/", None, 200),
        "periods-lock": ("post", f"{BASE}/periods/{feb}/lock/", None, 200),
        "periods-close": ("post", f"{BASE}/periods/{jan}/close/", None, 200),
    }


def _first_year(company):
    with company_context(company):
        return FiscalYear.objects.order_by("start_date").first().pk


READS = {"fy-list", "fy-detail", "periods-list", "periods-detail"}


@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER])
def test_permission_matrix(company_a, year_2023, as_role, role):
    client = as_role(role)
    for name, (method, url, body, ok) in _endpoints(company_a).items():
        response = getattr(client, method)(url, body, format="json")
        expected = ok if role == Role.ADMIN or name in READS else 403
        assert response.status_code == expected, (role, name, response.content)
    with company_context(company_a):
        changed = AccountingPeriod.objects.exclude(status=PeriodStatus.OPEN).count()
        years = FiscalYear.objects.count()
    assert (changed, years) == ((2, 2) if role == Role.ADMIN else (0, 1))


def test_unlock_requires_admin(company_a, admin_a, year_2023, as_role):
    with company_context(company_a):
        services.lock_period(AccountingPeriod.objects.get(start_date=d(2023, 1, 1)), user=admin_a)
    january = _period(company_a, d(2023, 1, 1))
    for role in (Role.ACCOUNTANT, Role.VIEWER):
        response = as_role(role).post(f"{BASE}/periods/{january.pk}/unlock/", format="json")
        assert response.status_code == 403
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.LOCKED


def test_user_without_membership_gets_403(company_a, year_2023, admin_b, client_for):
    client = _client(client_for, admin_b, company_a)
    assert client.get(f"{BASE}/fiscal-years/").status_code == 403
    january = _period(company_a, d(2023, 1, 1))
    assert client.post(f"{BASE}/periods/{january.pk}/lock/", format="json").status_code == 403


# --------------------------------------------------------------------------- asientos


def _entry_body(ledger, date):
    return {
        "journal": None,
        "date": date,
        "description": "Compra",
        "document_reference": "FAC-1",
        "lines": [
            {"account": ledger["601"].pk, "debit": "500"},
            {"account": ledger["571"].pk, "credit": "500"},
        ],
    }


def test_late_manual_post_keeps_operation_date(api, company_a, admin_a, ledger_a, year_2023):
    with company_context(company_a):
        journal = od_journal().pk
    january = _period(company_a, d(2023, 1, 1))
    api.post(f"{BASE}/periods/{january.pk}/close/", format="json")
    body = _entry_body(ledger_a, "2023-02-01") | {
        "journal": journal,
        "operation_date": "2023-01-12",
        "document_date": "2023-01-11",
    }
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 201, response.content
    entry = response.json()
    for key in ("date", "operation_date", "document_date"):
        assert entry[key] == body[key]
    detail = api.get(f"{BASE}/entries/{entry['id']}/").json()
    assert detail["operation_date"] == body["operation_date"]


def test_posting_via_api_respects_the_period_status(api, company_a, admin_a, ledger_a, year_2023):
    with company_context(company_a):
        journal = od_journal().pk
    body = _entry_body(ledger_a, "2023-03-10") | {"journal": journal}

    without_year = _entry_body(ledger_a, "2024-01-05") | {"journal": journal}
    response = api.post(f"{BASE}/entries/", without_year, format="json")
    assert response.status_code == 400
    assert "ningún ejercicio contable" in response.json()["detail"]

    march = _period(company_a, d(2023, 3, 1))
    api.post(f"{BASE}/periods/{march.pk}/lock/", format="json")
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert "está bloqueado" in response.json()["detail"]

    api.post(f"{BASE}/periods/{march.pk}/unlock/", format="json")
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 201, response.content
    entry_id = response.json()["id"]

    # Reversión a un periodo bloqueado: rechazada.
    april = _period(company_a, d(2023, 4, 1))
    api.post(f"{BASE}/periods/{april.pk}/lock/", format="json")
    response = api.post(
        f"{BASE}/entries/{entry_id}/reverse/",
        {"date": "2023-04-03", "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 400
    assert "está bloqueado" in response.json()["detail"]
    with company_context(company_a):
        assert JournalEntry.objects.count() == 1


@pytest.mark.parametrize("action", ["lock", "unlock", "close", "create"])
def test_writes_are_throttled(api, company_a, year_2023, monkeypatch, action):
    from django.conf import settings
    from django.core.cache import cache

    monkeypatch.setattr(settings, "ACCOUNTING_WRITE_THROTTLE_RATE", "2/min")
    cache.clear()
    january = _period(company_a, d(2023, 1, 1))
    api.post(f"{BASE}/periods/{january.pk}/lock/", format="json")
    api.post(f"{BASE}/periods/{january.pk}/unlock/", format="json")
    if action == "create":
        response = api.post(f"{BASE}/fiscal-years/", {"start_date": "2024-01-01"}, format="json")
    else:
        response = api.post(f"{BASE}/periods/{january.pk}/{action}/", format="json")
    assert response.status_code == 429
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.OPEN
    with company_context(company_a):
        assert FiscalYear.objects.count() == 1
    # La lectura no tiene límite.
    assert api.get(f"{BASE}/periods/").status_code == 200


def test_today_year_plus_two_is_rejected_via_api(api):
    year = malabo_today().year + 2
    response = api.post(f"{BASE}/fiscal-years/", {"start_date": f"{year}-01-01"}, format="json")
    assert response.status_code == 400
    assert "año siguiente" in response.json()["detail"]


@pytest.mark.parametrize("start", ["9999-07-01", "9999-12-31", "0001-01-01"])
def test_extreme_dates_do_not_break_the_api(api, start):
    response = api.post(f"{BASE}/fiscal-years/", {"start_date": start}, format="json")
    if start.startswith("9999"):
        assert response.status_code == 400
        assert "año siguiente" in response.json()["detail"]
    else:
        # Un ejercicio muy antiguo es válido (migrar historia).
        assert response.status_code == 201, response.content


def test_closing_the_current_month_is_400(api, company_a, admin_a):
    today = malabo_today()
    with company_context(company_a):
        services.create_fiscal_year(start_date=today.replace(day=1), user=admin_a)
    current = _period(company_a, today)
    response = api.post(f"{BASE}/periods/{current.pk}/close/", format="json")
    assert response.status_code == 400
    assert "aún no ha terminado" in response.json()["detail"]
    assert _period(company_a, today).status == PeriodStatus.OPEN
    assert api.post(f"{BASE}/periods/{current.pk}/lock/", format="json").status_code == 200


@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER])
def test_close_status(as_role, year_2023, role):
    client = as_role(role)
    url = f"{BASE}/fiscal-years/{year_2023.pk}/close-status/"
    response = client.get(url)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["fiscal_year"] == year_2023.pk
    tasks = {t["key"]: t for t in body["tasks"]}
    assert len(tasks) == 11
    assert tasks["periods"] == {"key": "periods", "status": "pending", "count": 12, "available": 12}
    assert {k for k, t in tasks.items() if t["status"] == "done"} == {
        "sales",
        "purchases",
        "issued",
        "received",
        "chronology",
        "parties",
    }
    assert sum(t["status"] == "manual" for t in tasks.values()) == 4
    assert client.get(url, {"company": 1}).status_code == 400
    assert client.get(url, {"page": 2}).status_code == 400
    assert client.get(url, {"task": "sales", "page": 2}).status_code == 404
    assert client.get(f"{BASE}/fiscal-years/999999999999999999999/close-status/").status_code == 404
    assert client.post(url, {}, format="json").status_code == 403
