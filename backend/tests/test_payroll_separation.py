"""Quien prepara una nómina o una incidencia no la aprueba, sin excepciones (D-252)."""

import datetime
import uuid

import pytest

from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.payroll.models import IncidentRevision, PayrollApproval, VacationMovement
from apps.payroll.monthly import MANUAL

pytestmark = pytest.mark.django_db
EMPLOYEES = "/api/payroll/employees/"
INC = "/api/payroll/incidents/"
MONTHLY = "/api/payroll/monthly/"
MONTH = {"month": "2026-03-01"}
EMPLOYEE = dict(
    name="Persona Ficticia",
    code="EMP-1",
    department="Ventas",
    position="Analista",
    schedule="day",
    base_salary="300000",
    effective_from="2025-01-01",
)
OVERTIME = dict(kind="day_overtime", hours="2", start="2026-03-02")


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def second(client_for, second_admin_a, company_a):
    return client_for(second_admin_a, company_a)


@pytest.fixture
def hr(make_user, client_for, company_a):
    user = make_user("hr@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.HR)
    return client_for(user, company_a)


def _employee(client, code="EMP-1"):
    response = client.post(EMPLOYEES, dict(EMPLOYEE, code=code), format="json")
    assert response.status_code == 201, response.data
    return response.json()["employee_id"]


def _incident(client, employee, **data):
    body = dict(data or OVERTIME, employee_id=employee)
    response = client.post(INC, body, format="json")
    assert response.status_code == 201, response.data
    return response.json()


def _decide(client, row, status="approved", **extra):
    body = dict(status=status, version=row["version"], **extra)
    return client.post(f"{INC}{row['incident_id']}/decide/", body, format="json")


def _refused(response):
    assert response.status_code == 400, response.data
    assert response.json()["code"] == "self_approval"


def _slips(client):
    return client.get(MONTHLY, MONTH).json()


def _review(client, slip):
    body = dict(dict.fromkeys(MANUAL, "0"), method="cash")
    response = client.post(f"{MONTHLY}{slip['id']}/review/", body, format="json")
    assert response.status_code == 200, response.data


def _pay(client, slip, amount=None):
    body = dict(
        MONTH,
        date="2026-04-01",
        method="cash",
        reference=uuid.uuid4().hex,
        request_key=uuid.uuid4().hex,
        lines=[dict(id=slip["id"], version=slip["payment_version"], amount=amount or slip["net"])],
    )
    response = client.post(f"{MONTHLY}pay/", body, format="json")
    assert response.status_code in (200, 201, 204), response.data


def _approve(client):
    body = dict(MONTH, version=_slips(client)["version"])
    return client.post(MONTHLY + "approve/", body, format="json")


def test_author_cannot_approve_own_incident(api, second, company_a):
    row = _incident(api, _employee(api))
    assert row["own"] is True
    with company_context(company_a):
        logs = AuditLog.objects.count()
    _refused(_decide(api, row))
    with company_context(company_a):
        assert IncidentRevision.objects.count() == 1
        assert AuditLog.objects.count() == logs
    assert second.get(INC).json()["results"][0]["own"] is False
    assert _decide(second, row).json()["status"] == "approved"


def test_only_admin_of_the_company_is_blocked_too(api):
    """Sin otra persona con acceso no hay excepción (decisión del usuario)."""
    employee = _employee(api)
    _refused(_decide(api, _incident(api, employee)))
    api.post(MONTHLY + "generate/", MONTH, format="json")
    _review(api, _slips(api)["results"][0])
    _refused(_approve(api))


def test_whoever_edits_an_incident_cannot_approve_it(api, second, hr):
    row = _incident(api, _employee(api))
    path = f"{INC}{row['incident_id']}/revise/"
    edited = second.post(path, dict(OVERTIME, version=row["version"], hours="5"), format="json")
    assert edited.status_code == 200, edited.data
    row = edited.json()
    _refused(_decide(api, row))  # la registró
    _refused(_decide(second, row))  # la editó
    assert _decide(hr, row).status_code == 200


def test_author_can_reject_or_cancel_own_incident(api, second):
    employee = _employee(api)
    row = _incident(api, employee)
    assert _decide(api, row, "rejected", reason="Error").status_code == 200
    row = _incident(api, employee)
    assert _decide(api, row, "cancelled", reason="Error").status_code == 200
    row = _decide(second, _incident(api, employee)).json()
    assert _decide(api, row, "cancelled", reason="Error").status_code == 200


def test_blocked_vacation_does_not_touch_the_balance(api, second, company_a):
    employee = _employee(api)
    adjust = dict(version=0, days=10, reason="Saldo inicial")
    path = f"{EMPLOYEES}{employee}/vacations/adjust/"
    assert api.post(path, adjust, format="json").status_code == 200
    row = _incident(api, employee, kind="vacation", start="2026-03-02", end="2026-03-04")
    _refused(_decide(api, row, days=3))
    with company_context(company_a):
        assert not VacationMovement.objects.filter(kind="debit").exists()
    assert _decide(second, row, days=3).status_code == 200


def test_reviewing_a_single_payslip_blocks_the_approval(api, second, hr, company_a):
    for code in ("EMP-1", "EMP-2"):
        _employee(hr, code)
    assert hr.post(MONTHLY + "generate/", MONTH, format="json").status_code == 200
    one, two = _slips(hr)["results"]
    _review(hr, one)
    _review(api, two)
    assert (_slips(api)["own_reviews"], _slips(second)["own_reviews"]) == (1, 0)
    _refused(_approve(api))
    with company_context(company_a):
        assert not PayrollApproval.objects.exists()
    assert _approve(second).status_code == 204


def test_a_new_review_by_someone_else_unblocks_the_month(api, hr):
    """Cuenta quien hizo la última revisión de cada recibo: así un mes que tocaron todos
    los administradores no queda bloqueado para siempre."""
    _employee(api)
    api.post(MONTHLY + "generate/", MONTH, format="json")
    _review(api, _slips(api)["results"][0])
    _refused(_approve(api))
    _review(hr, _slips(hr)["results"][0])
    assert _slips(api)["own_reviews"] == 0
    assert _approve(api).status_code == 204


def test_calculating_the_month_does_not_block_the_approval(api, hr):
    """Calcular no decide importes: los fija el servidor y otra persona revisa cada recibo."""
    _employee(api)
    api.post(MONTHLY + "generate/", MONTH, format="json")
    _review(hr, _slips(hr)["results"][0])
    assert _approve(api).status_code == 204


def test_recalculated_amounts_need_a_review_by_someone_else(api, second, hr):
    """Al recalcular se conservan los importes manuales, pero otra persona debe revisarlos."""
    employee = _employee(api)
    api.post(MONTHLY + "generate/", MONTH, format="json")
    slip = _slips(api)["results"][0]
    body = dict(dict.fromkeys(MANUAL, "0"), method="cash", extra="500")
    assert api.post(f"{MONTHLY}{slip['id']}/review/", body, format="json").status_code == 200
    assert _decide(second, _incident(api, employee)).status_code == 200
    assert hr.post(MONTHLY + "generate/", MONTH, format="json").json()["changed"] == 1
    slip = _slips(hr)["results"][0]
    assert slip["inputs"]["extra"] == "500" and slip["reviewed"] is False
    pending = _approve(api)
    assert pending.status_code == 400 and "Revisa todas" in str(pending.json())
    assert hr.post(f"{MONTHLY}{slip['id']}/review/", body, format="json").status_code == 200
    assert _approve(api).status_code == 204


def test_own_marks_do_not_cross_companies(api, client_for, admin_a, admin_b, company_b):
    """El mismo usuario en dos empresas: lo hecho en una no cuenta en la otra."""
    _incident(api, _employee(api))
    api.post(MONTHLY + "generate/", MONTH, format="json")
    _review(api, _slips(api)["results"][0])
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    there, other = client_for(admin_a, company_b), client_for(admin_b, company_b)
    row = _incident(other, _employee(other))
    other.post(MONTHLY + "generate/", MONTH, format="json")
    _review(other, _slips(other)["results"][0])
    assert there.get(INC).json()["results"][0]["own"] is False
    assert _slips(there)["own_reviews"] == 0
    assert _approve(there).status_code == 204
    assert _decide(there, row).status_code == 200


def _month(client, month):
    assert client.post(MONTHLY + "generate/", {"month": month}, format="json").status_code == 200
    return client.get(MONTHLY, {"month": month}).json()["results"][0]


def _raise(client, salary, since):
    row = client.get(EMPLOYEES).json()["results"][0]
    body = dict(EMPLOYEE, version=row["version"], base_salary=salary, effective_from=since)
    body.pop("code")
    path = f"{EMPLOYEES}{row['employee_id']}/revise/"
    assert client.post(path, body, format="json").status_code == 200


def _settings(client, version, since, social):
    body = dict(
        effective_from=since,
        expected_version=version,
        day_overtime_rate="2500",
        night_overtime_rate=None,
        social_rate=social,
        fund_rate="0.5",
        employer_rate=None,
    )
    response = client.post("/api/payroll/settings/", body, format="json")
    assert response.status_code == 201, response.data
    return client.get("/api/payroll/settings/").json()["version"]


def _notices(slip):
    return [(c["field"], c["before"], c["after"], c["author"]) for c in slip["changes"]]


def test_reviewer_sees_changes_since_the_last_approved_payroll(api, second, hr, admin_a):
    _employee(hr)
    version = _settings(second, 0, "2026-01-01", "4.5")
    _raise(second, "310000", "2025-06-01")
    march = _month(hr, "2026-03-01")
    # Sin nómina aprobada anterior: cambios de salario desde el alta; los ajustes no se comparan.
    assert [c[:3] for c in _notices(march)] == [("salary", "300000", "310000")]
    _review(hr, march)
    assert _approve(api).status_code == 204
    assert _slips(hr)["results"][0]["changes"] == []  # mes aprobado
    assert _month(hr, "2026-04-01")["changes"] == []

    _raise(api, "900000", "2026-04-01")
    _raise(api, "310000", "2026-04-01")
    _settings(api, version, "2026-04-01", "5")
    april = _month(hr, "2026-04-01")
    assert _notices(april) == [
        ("salary", "310000", "900000", admin_a.email),
        ("salary", "900000", "310000", admin_a.email),
        ("social_rate", "4.500", "5.000", admin_a.email),
    ]
    assert april["changes"][0]["at"]


def test_reviewer_sees_who_entered_the_manual_amounts(api, hr, second, admin_a):
    employee = _employee(api)
    slip = _month(api, MONTH["month"])
    assert slip["manual_by"] is None
    body = dict(dict.fromkeys(MANUAL, "0"), method="cash", extra="500")
    assert api.post(f"{MONTHLY}{slip['id']}/review/", body, format="json").status_code == 200
    assert _decide(second, _incident(api, employee)).status_code == 200
    slip = _month(hr, MONTH["month"])
    assert slip["reviewed"] is False
    assert slip["manual_by"]["author"] == admin_a.email


def test_the_list_says_who_reviewed_each_slip(api, second, hr, admin_a):
    _employee(api)
    slip = _month(api, MONTH["month"])
    assert slip["reviewed_by"] is None
    admin_a.full_name = "Ana Nguema"
    admin_a.save()
    _review(api, slip)
    mine = _slips(api)["results"][0]["reviewed_by"]
    assert (mine["email"], mine["own"]) == (admin_a.email, True)
    assert mine["author"] == "Ana Nguema"
    assert mine["at"]
    theirs = _slips(hr)["results"][0]["reviewed_by"]
    assert theirs == {**mine, "own": False}

    # Con el mes aprobado se sigue viendo, también si quien revisó ya no tiene acceso.
    assert _approve(second).status_code == 204
    # Su correo deja de verse, y si después se cambia el nombre sigue el que se conocía.
    Membership.objects.filter(user=admin_a).delete()
    type(admin_a).objects.filter(pk=admin_a.pk).update(full_name="Otra Persona")
    assert _slips(hr)["results"][0]["reviewed_by"] == {**theirs, "email": None}


def test_the_bar_says_which_months_wait_for_something(
    api, second, hr, client_for, admin_b, company_b, monkeypatch
):
    # Solo mira el último año: la fecha de hoy no puede ser la del reloj.
    today = datetime.date(2026, 6, 30)
    monkeypatch.setattr("django.utils.timezone.localdate", lambda *args, **kwargs: today)
    pending = f"{MONTHLY}pending/"
    month = MONTH["month"]
    for code in ("EMP-1", "EMP-2"):
        _employee(api, code)
    _month(api, month)
    empty = {"ready": [], "unpaid": []}
    first, last = _slips(api)["results"]
    _review(api, first)
    assert api.get(pending).json() == empty  # falta uno por revisar
    _review(api, last)
    ready = {"month": month, "employees": 2, "own": True}
    assert api.get(pending).json() == {"ready": [ready], "unpaid": []}
    assert hr.get(pending).json()["ready"] == [{**ready, "own": False}]
    assert client_for(admin_b, company_b).get(pending).json() == empty

    assert _approve(second).status_code == 204
    assert api.get(pending).json() == {"ready": [], "unpaid": [{"month": month, "employees": 2}]}
    _pay(api, _slips(api)["results"][0], "100")  # un pago parcial sigue pendiente
    assert api.get(pending).json()["unpaid"][0]["employees"] == 2
    slip = _slips(api)["results"][0]
    _pay(api, slip, str(int(slip["net"]) - 100))
    assert api.get(pending).json()["unpaid"][0]["employees"] == 1
    _pay(api, _slips(api)["results"][1])
    assert api.get(pending).json() == empty


def test_only_payroll_people_see_the_pending_months(client_for, make_user, company_a):
    user = make_user("contable@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    assert client_for(user, company_a).get(f"{MONTHLY}pending/").status_code == 403


def test_a_recalculated_slip_loses_its_reviewer(api, second):
    employee = _employee(api)
    _review(api, _month(api, MONTH["month"]))
    assert _decide(second, _incident(api, employee)).status_code == 200
    slip = _month(api, MONTH["month"])
    assert (slip["reviewed"], slip["reviewed_by"]) == (False, None)


def test_zero_manual_amounts_give_no_notice(api):
    _employee(api)
    _review(api, _month(api, MONTH["month"]))
    assert _slips(api)["results"][0]["manual_by"] is None


def test_searching_the_month_does_not_change_its_progress(api, hr):
    """La búsqueda elige recibos; el avance y los totales que se aprueban son los del mes."""
    for code in ("EMP-1", "EMP-2"):
        _employee(hr, code)
    hr.post(MONTHLY + "generate/", MONTH, format="json")
    whole = _slips(api)
    assert (whole["count"], whole["employees"]) == (2, 2)
    found = api.get(MONTHLY, {**MONTH, "search": "emp-2"}).json()
    assert [row["source"]["code"] for row in found["results"]] == ["EMP-2"]
    assert (found["count"], found["employees"]) == (1, 2)
    for key in ("totals", "reviewed", "own_reviews", "version", "approved", "paid"):
        assert found[key] == whole[key]
    assert api.get(MONTHLY, {**MONTH, "search": "x" * 101}).status_code == 400
