"""Actividad del inicio con los cambios de nómina de otros usuarios (D-248).

Se muestran con el código del empleado o el mes como referencia; nunca importes, nombres
ni motivos. No salen las descargas de PDF, la delegación de nóminas, las revisiones de
recibos ni los movimientos automáticos (vacaciones descontadas por una incidencia)."""

import pytest

from apps.core.models import Membership, Role
from apps.core.tenancy import company_context
from apps.payroll.models import VacationMovement

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("any_code")]
ACTIVITY = "/api/dashboard/activity/"
EMPLOYEES = "/api/payroll/employees/"
INC = "/api/payroll/incidents/"
ADV = "/api/payroll/advances/"
LOANS = "/api/payroll/loans/"
MONTHLY = "/api/payroll/monthly/"
SETTINGS = "/api/payroll/settings/"
EMPLOYEE = dict(
    name="Persona Ficticia",
    code="EMP-5",
    department="Ventas",
    position="Analista",
    schedule="day",
    base_salary="300000",
    effective_from="2025-01-01",
)


def _member(make_user, company, role, email):
    user = make_user(email)
    Membership.objects.create(user=user, company=company, role=role)
    return user


def _activity(api):
    response = api.get(ACTIVITY)
    assert response.status_code == 200, response.data
    return [
        (r["object_type"], r["action"], r["status"], r["reference"])
        for r in response.json()["results"]
    ]


def test_payroll_changes_of_others_appear_with_code_or_month(
    make_user, client_for, admin_a, company_a
):
    hr = client_for(_member(make_user, company_a, Role.HR, "hr@example.com"), company_a)
    other_admin = client_for(
        _member(make_user, company_a, Role.ADMIN, "admin2@example.com"), company_a
    )
    row = hr.post(EMPLOYEES, EMPLOYEE, format="json").json()
    employee = row["employee_id"]
    revise = dict(EMPLOYEE, version=row["version"], name="Otro nombre")
    revise.pop("code")
    row = hr.post(f"{EMPLOYEES}{employee}/revise/", revise, format="json").json()
    incident = hr.post(
        INC,
        dict(employee_id=employee, kind="day_overtime", hours="2", start="2026-03-02"),
        format="json",
    ).json()
    decision = dict(status="approved", version=incident["version"])
    assert (
        other_admin.post(
            f"{INC}{incident['incident_id']}/decide/", decision, format="json"
        ).status_code
        == 200
    )
    advance = dict(employee_id=employee, request_key="a" * 32, date="2026-03-02", amount="50000")
    assert hr.post(ADV, advance, format="json").status_code == 201
    adjust = dict(version=0, days=5, reason="Saldo inicial confidencial")
    assert (
        hr.post(f"{EMPLOYEES}{employee}/vacations/adjust/", adjust, format="json").status_code
        == 200
    )
    settings = dict(
        effective_from="2026-01-01",
        expected_version=0,
        day_overtime_rate="2500",
        night_overtime_rate="3000",
        social_rate="4.5",
        fund_rate="0.5",
        employer_rate="10",
    )
    assert other_admin.post(SETTINGS, settings, format="json").status_code == 201
    assert hr.post(MONTHLY + "generate/", {"month": "2026-03-01"}, format="json").status_code == 200
    slip = hr.get(MONTHLY, {"month": "2026-03-01"}).json()["results"][0]
    body = dict(extra="0", exempt="0", absence_cost="0", tax="0", other="0", method="cash")
    assert hr.post(f"{MONTHLY}{slip['id']}/review/", body, format="json").status_code == 200
    version = hr.get(MONTHLY, {"month": "2026-03-01"}).json()["version"]
    approve = dict(month="2026-03-01", version=version, code="123456")
    assert other_admin.post(MONTHLY + "approve/", approve, format="json").status_code == 204
    api = client_for(admin_a, company_a)
    items = _activity(api)
    assert items == [
        ("payroll_approval", "create", None, "2026-03"),
        ("payroll_month", "create", None, "2026-03"),
        ("payroll_settings", "create", None, "2026-01"),
        ("vacation", "create", None, "EMP-5"),
        ("advance", "create", "advance", "EMP-5"),
        ("incident", "update", "approved", "EMP-5"),
        ("incident", "create", "pending", "EMP-5"),
        ("employee", "create", "conditions", "EMP-5"),
        ("employee", "create", "created", "EMP-5"),
    ]
    text = str(api.get(ACTIVITY).json())
    for secret in ("300000", "50000", "Otro nombre", "Persona Ficticia", "confidencial"):
        assert secret not in text


def test_void_loan_and_automatic_movements(make_user, client_for, admin_a, company_a):
    hr = client_for(_member(make_user, company_a, Role.HR, "hr@example.com"), company_a)
    other_admin = client_for(
        _member(make_user, company_a, Role.ADMIN, "admin2@example.com"), company_a
    )
    created = other_admin.post(EMPLOYEES, dict(EMPLOYEE, code="EMP-6"), format="json").json()
    loan = dict(
        employee_id=created["employee_id"],
        request_key="b" * 32,
        date="2026-03-02",
        amount="50000",
        installment="10000",
        first_month="2026-04-01",
    )
    loaned = other_admin.post(EMPLOYEES, dict(EMPLOYEE, code="EMP-7"), format="json").json()
    assert (
        other_admin.post(
            LOANS, dict(loan, employee_id=loaned["employee_id"]), format="json"
        ).status_code
        == 201
    )
    void = dict(version=created["version"], reason="Duplicado secreto")
    assert (
        other_admin.post(
            f"{EMPLOYEES}{created['employee_id']}/void/", void, format="json"
        ).status_code
        == 204
    )
    # Vacaciones descontadas por una incidencia aprobada: movimiento automático, no sale.
    # El saldo lo pone quien mira (sus propios cambios tampoco salen).
    api = client_for(admin_a, company_a)
    adjust = dict(version=0, days=10, reason="Saldo inicial")
    path = f"{EMPLOYEES}{loaned['employee_id']}/vacations/adjust/"
    assert api.post(path, adjust, format="json").status_code == 200
    leave = hr.post(
        INC,
        dict(
            employee_id=loaned["employee_id"], kind="vacation", start="2026-03-02", end="2026-03-03"
        ),
        format="json",
    )
    assert leave.status_code == 201, leave.data
    decision = dict(status="approved", version=leave.json()["version"], days=2)
    decided = other_admin.post(
        f"{INC}{leave.json()['incident_id']}/decide/", decision, format="json"
    )
    assert decided.status_code == 200, decided.data
    with company_context(company_a):
        assert VacationMovement.objects.filter(kind="debit").exists()
    items = _activity(client_for(admin_a, company_a))
    assert ("employee", "delete", None, "EMP-6") in items
    assert ("advance", "create", "loan", "EMP-7") in items
    assert not any(kind == "vacation" for kind, *_ in items)
    assert "Duplicado secreto" not in str(items)
