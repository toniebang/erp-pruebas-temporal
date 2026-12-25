"""Auditoría de nómina con valor anterior y nuevo (D-249).

Formato común (``apps.core.audit``): modificación o versión nueva → ``[anterior, nuevo]``
solo de lo que cambia; alta → valor. Las notas y los motivos (texto libre) nunca se
guardan: solo se nombran en ``text_changed``."""

import pytest

from apps.core import audit
from apps.core.models import AuditAction, AuditLog, Membership, Role
from apps.core.tenancy import company_context

pytestmark = pytest.mark.django_db
EMPLOYEES = "/api/payroll/employees/"
INC = "/api/payroll/incidents/"
ADV = "/api/payroll/advances/"
MONTHLY = "/api/payroll/monthly/"
SETTINGS = "/api/payroll/settings/"
EMPLOYEE = dict(
    name="Persona Ficticia",
    code="EMP-9",
    department="Ventas",
    position="Analista",
    schedule="day",
    base_salary="300000",
    effective_from="2025-01-01",
)
SECRET = "Texto privado de salud"


def _logs(company, object_type):
    with company_context(company):
        return list(
            AuditLog.objects.filter(object_type=object_type)
            .order_by("id")
            .values_list("action", "changes")
        )


def test_helpers_pair_only_what_changes_and_name_free_text():
    before = {"amount": "5000", "hours": None, "note": "a", "kind": "x"}
    after = {"amount": __import__("decimal").Decimal("5000"), "hours": 2, "note": "b", "kind": "x"}
    assert audit.diff(before, after, text=("note",)) == {
        "hours": [None, 2],
        "text_changed": ["note"],
    }
    assert audit.snapshot({"note": "", "amount": 1}, text=("note",)) == {"amount": 1}
    assert audit.snapshot({"note": "x", "amount": 1}, text=("note",)) == {
        "amount": 1,
        "text_changed": ["note"],
    }


def test_employee_record_keeps_previous_and_new_values(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    row = api.post(EMPLOYEES, EMPLOYEE, format="json").json()
    employee = row["employee_id"]
    revise = dict(EMPLOYEE, version=row["version"], base_salary="360000", position="Jefe")
    revise.pop("code")
    row = api.post(f"{EMPLOYEES}{employee}/revise/", revise, format="json").json()
    change = dict(operation="register", version=row["version"], start="2025-01-01", end=None)
    row = api.post(f"{EMPLOYEES}{employee}/contract/", change, format="json").json()
    leave = dict(operation="terminate", version=row["version"], start="2026-04-01", reason=SECRET)
    assert api.post(f"{EMPLOYEES}{employee}/contract/", leave, format="json").status_code == 200

    created, revised, registered, terminated = (
        changes for _, changes in _logs(company_a, "payroll.ContractRevision")
    )
    assert created["created"] is True
    assert created["base_salary"] == "300000" and created["name"] == "Persona Ficticia"
    assert revised["base_salary"] == ["300000", "360000"]
    assert revised["position"] == ["Analista", "Jefe"]
    assert "name" not in revised and "department" not in revised
    assert revised["code"] == "EMP-9" and revised["event"] == "conditions"
    assert registered["contract_start"] == [None, "2025-01-01"]
    assert terminated["inactive_from"] == [None, "2026-04-01"]
    assert terminated["text_changed"] == ["exit_reason"]
    assert SECRET not in str(terminated)


def test_incident_edit_and_decision_keep_previous_values(
    client_for, admin_a, second_admin_a, company_a
):
    api = client_for(admin_a, company_a)
    approver = client_for(second_admin_a, company_a)
    employee = api.post(EMPLOYEES, EMPLOYEE, format="json").json()["employee_id"]
    fields = dict(employee_id=employee, kind="day_overtime", hours="2", start="2026-03-02")
    row = api.post(INC, dict(fields, note=SECRET), format="json").json()
    path = f"{INC}{row['incident_id']}/"
    update = dict(fields, version=row["version"], hours="3", note="Otra nota")
    update.pop("employee_id")
    row = api.post(path + "revise/", update, format="json").json()
    decision = dict(status="approved", version=row["version"])
    assert approver.post(path + "decide/", decision, format="json").status_code == 200

    (a1, created), (a2, edited), (a3, decided) = _logs(company_a, "payroll.Incident")
    assert (a1, a2, a3) == (AuditAction.CREATE, AuditAction.UPDATE, AuditAction.UPDATE)
    assert created["status"] == "pending" and created["hours"] == "2.00"
    assert created["text_changed"] == ["note"]
    assert edited["hours"] == ["2.00", "3.00"]
    assert edited["status"] == ["pending", "pending"]
    assert edited["text_changed"] == ["note"]
    assert decided == {
        "status": ["pending", "approved"],
        "version": decided["version"],
        "code": "EMP-9",
    }
    assert SECRET not in str(created) + str(edited) and "Otra nota" not in str(edited)


def test_vacation_advance_and_delegation_values(make_user, client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    employee = api.post(EMPLOYEES, EMPLOYEE, format="json").json()["employee_id"]
    adjust = dict(version=0, days=5, reason=SECRET)
    path = f"{EMPLOYEES}{employee}/vacations/adjust/"
    assert api.post(path, adjust, format="json").status_code == 200
    version = api.get(f"{EMPLOYEES}{employee}/vacations/").json()["version"]
    assert api.post(path, dict(adjust, version=version, days=-2), format="json").status_code == 200
    first, second = (c for _, c in _logs(company_a, "payroll.VacationMovement"))
    assert first["days"] == 5 and first["balance"] == [0, 5]
    assert second["days"] == -2 and second["balance"] == [5, 3]
    assert first["text_changed"] == ["reason"] and SECRET not in str(first)

    grant = dict(employee_id=employee, request_key="a" * 32, date="2026-03-02", amount="50000")
    advance = api.post(ADV, dict(grant, note=SECRET), format="json").json()
    move = dict(kind="repay", amount="20000", date="2026-03-05", version=0, note=SECRET)
    assert api.post(f"{ADV}{advance['id']}/move/", move, format="json").status_code == 200
    ((_, created),) = _logs(company_a, "payroll.Advance")
    assert created["amount"] == "50000" and created["date"] == "2026-03-02"
    assert created["installment"] is None and created["loan"] is False
    assert SECRET not in str(created)
    ((_, moved),) = _logs(company_a, "payroll.AdvanceMovement")
    assert moved["amount"] == "20000" and moved["paid"] == ["0", "20000"]
    assert moved["text_changed"] == ["note"] and SECRET not in str(moved)

    user = make_user("hr@example.com")
    member = Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    grant_url = f"{MONTHLY}{member.pk}/delegate/"
    assert api.post(grant_url, {"enabled": True}, format="json").status_code == 204
    assert api.post(grant_url, {"enabled": False}, format="json").status_code == 204
    changes = [c for _, c in _logs(company_a, "core.Membership") if "can_manage_payroll" in c]
    assert [c["can_manage_payroll"] for c in changes] == [[False, True], [True, False]]


def test_settings_and_payslip_review_keep_previous_values(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    rates = dict(
        effective_from="2026-01-01",
        expected_version=0,
        day_overtime_rate="2500",
        night_overtime_rate="3000",
        social_rate="4.5",
        fund_rate="0.5",
        employer_rate=None,
    )
    first = api.post(SETTINGS, rates, format="json").json()
    later = dict(rates, effective_from="2026-06-01", expected_version=first["id"], social_rate="5")
    second = api.post(SETTINGS, later, format="json").json()
    (_, initial), (_, changed) = _logs(company_a, "payroll.PayrollSettings")
    assert initial["social_rate"] == [None, "4.500"] and initial["previous_version"] is None
    assert changed == {
        "social_rate": ["4.500", "5.000"],
        "effective_from": "2026-06-01",
        "previous_version": first["id"],
    }
    assert second["social_rate"] == "5.000"

    api.post(EMPLOYEES, EMPLOYEE, format="json")
    assert (
        api.post(MONTHLY + "generate/", {"month": "2026-03-01"}, format="json").status_code == 200
    )
    slip = api.get(MONTHLY, {"month": "2026-03-01"}).json()["results"][0]
    body = dict(extra="0", exempt="0", absence_cost="0", tax="15000", other="0", method="transfer")
    assert api.post(f"{MONTHLY}{slip['id']}/review/", body, format="json").status_code == 200
    reviews = [c for _, c in _logs(company_a, "payroll.Payslip") if "previous" in c]
    (review,) = reviews
    assert review["previous"] == slip["id"] and review["month"] == "2026-03-01"
    assert review["tax"] == [slip["inputs"].get("tax"), "15000"]
    assert review["method"] == [slip["inputs"].get("method"), "transfer"]
    assert review["net"][0] == slip["net"] and review["net"][1] != slip["net"]
    assert "salary" not in review  # lo calculado que no cambia no se repite
