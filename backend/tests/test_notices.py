"""Campana de avisos (D-296, D-297): qué avisa, a quién y cuándo deja de avisar."""

import datetime

import pytest

from apps.accounting.models import AccountingPeriod, PeriodStatus
from apps.core.models import Membership, Role
from apps.core.tenancy import company_context
from tests.test_payroll_separation import MONTH, MONTHLY, _approve, _employee, _review, _slips

pytestmark = pytest.mark.django_db
URL = "/api/notices/"


@pytest.fixture
def on(monkeypatch):
    """El último año se cuenta desde hoy: la fecha no puede ser la del reloj."""

    def set_today(*day):
        today = datetime.date(*day)
        monkeypatch.setattr("django.utils.timezone.localdate", lambda *args, **kwargs: today)

    set_today(2026, 4, 10)
    return set_today


@pytest.fixture
def api(client_for, admin_a, company_a, on):
    return client_for(admin_a, company_a)


@pytest.fixture
def second(client_for, second_admin_a, company_a):
    return client_for(second_admin_a, company_a)


def _get(client, kind):
    response = client.get(URL)
    assert response.status_code == 200, response.data
    return [n for n in response.json()["notices"] if n["kind"] == kind]


@pytest.mark.usefixtures("any_code")
def test_payroll_ready_until_approved(api, second, client_for, admin_b, company_b, on):
    for code in ("EMP-1", "EMP-2"):
        _employee(api, code)
    api.post(MONTHLY + "generate/", MONTH, format="json")
    one, two = _slips(api)["results"]
    _review(api, one)
    assert _get(second, "payroll_ready") == []  # falta una por revisar
    _review(api, two)
    ready = {"kind": "payroll_ready", "count": 2, "month": MONTH["month"]}
    assert _get(second, "payroll_ready") == [ready]
    # Quien revisó no puede aprobar (D-252): no se le pide.
    assert _get(api, "payroll_ready") == []
    assert _get(client_for(admin_b, company_b), "payroll_ready") == []

    on(2027, 4, 10)
    assert _get(second, "payroll_ready") == []  # hace más de un año
    on(2026, 4, 10)
    assert _approve(second).status_code == 204
    assert _get(second, "payroll_ready") == []


def test_a_recalculated_slip_takes_the_notice_away(api, second):
    _employee(api)
    api.post(MONTHLY + "generate/", MONTH, format="json")
    _review(api, _slips(api)["results"][0])
    assert len(_get(second, "payroll_ready")) == 1
    _employee(api, "EMP-2")
    api.post(MONTHLY + "generate/", MONTH, format="json")
    assert _get(second, "payroll_ready") == []


def test_overdue_periods_until_closed(api, client_for, admin_b, company_a, company_b, on):
    with company_context(company_a):
        first = AccountingPeriod.objects.order_by("start_date").first()
        total = AccountingPeriod.objects.filter(end_date__lt="2026-01-01").count()
        late = AccountingPeriod.objects.filter(end_date__lt="2025-10-01").count()
    # 31 de diciembre: el plazo del tercer trimestre aún no ha pasado. 1 de enero: sí.
    on(2025, 12, 31)
    before = _get(api, "periods_overdue")
    on(2026, 1, 1)
    [notice] = _get(api, "periods_overdue")
    assert notice == {
        "kind": "periods_overdue",
        "count": late,
        "month": first.start_date.replace(day=1).isoformat(),
        "fiscal_year": first.fiscal_year_id,
    }
    assert (before[0]["count"] if before else 0) == late - 3
    on(2026, 4, 1)
    assert _get(api, "periods_overdue")[0]["count"] == total

    # Un periodo bloqueado sigue sin cerrar; al cerrarlo pasa al siguiente.
    for status, left in ((PeriodStatus.LOCKED, total), (PeriodStatus.CLOSED, total - 1)):
        response = api.post(f"/api/accounting/periods/{first.pk}/{_verb(status)}/", format="json")
        assert response.status_code == 200, response.data
        assert _get(api, "periods_overdue")[0]["count"] == left
    assert _get(client_for(admin_b, company_b), "periods_overdue")[0]["count"] == total


def _verb(status):
    return {PeriodStatus.LOCKED: "lock", PeriodStatus.CLOSED: "close"}[status]


@pytest.mark.parametrize("role", [Role.HR, Role.ACCOUNTANT, Role.VIEWER])
def test_only_administrators(role, make_user, client_for, company_a):
    user = make_user("otra@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    assert client_for(user, company_a).get(URL).status_code == 403


def test_it_takes_no_parameters_and_needs_a_session(api, client):
    assert api.get(URL, {"x": "1"}).status_code == 400
    assert client.get(URL).status_code in (401, 403)


def test_asking_alone_is_not_being_online(api, admin_a, company_a, settings):
    """La campana se consulta sola: no puede dejar «en línea» a quien se ha ido (D-195)."""
    settings.MEMBER_ACTIVITY_TRACKING = True
    membership = Membership.objects.filter(user=admin_a, company=company_a)
    membership.update(last_seen_at=None)
    assert api.get(URL).status_code == 200
    assert membership.get().last_seen_at is None
    assert api.get("/api/payroll/employees/").status_code == 200
    assert membership.get().last_seen_at is not None


@pytest.mark.parametrize("month", ["9999-12-01", "1999-12-01", "2101-01-01"])
def test_payroll_month_out_of_range(api, month):
    assert api.post(MONTHLY + "generate/", {"month": month}, format="json").status_code == 400
