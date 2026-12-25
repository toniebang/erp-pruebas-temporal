"""Anulación de empleados creados por error (D-237, decisión del usuario).

La ficha es inmutable: anular no borra, añade una fila que saca al empleado de listas,
buscadores y nóminas. Solo sin historial y solo un administrador."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.payroll.models import EmployeeVoid

pytestmark = pytest.mark.django_db
EMPLOYEES = "/api/payroll/employees/"
INC = "/api/payroll/incidents/"
MONTHLY = "/api/payroll/monthly/"
EMPLOYEE = dict(
    name="Persona Ficticia",
    code="EMP-7",
    department="Ventas",
    position="Analista",
    schedule="day",
    base_salary="300000",
    effective_from="2025-01-01",
)


def _member(make_user, company, role, email, **extra):
    user = make_user(email)
    Membership.objects.create(user=user, company=company, role=role, **extra)
    return user


def _create(api, **extra):
    response = api.post(EMPLOYEES, dict(EMPLOYEE, **extra), format="json")
    assert response.status_code == 201, response.data
    return response.json()


def _void(api, row, reason="Alta duplicada"):
    body = dict(version=row["version"], reason=reason)
    return api.post(f"{EMPLOYEES}{row['employee_id']}/void/", body, format="json")


def _listed(api):
    return api.get(EMPLOYEES).json()["results"]


def test_void_hides_the_employee_and_keeps_the_code(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    row = _create(api)
    assert _listed(api)[0]["voidable"] is True
    assert _void(api, row).status_code == 204
    assert _listed(api) == []
    assert api.get(EMPLOYEES + "lookup/").json()["results"] == []
    assert api.get(f"{EMPLOYEES}{row['employee_id']}/history/").status_code == 404
    assert api.get(f"{EMPLOYEES}{row['employee_id']}/vacations/").status_code == 404
    # Nada se le puede añadir después.
    revise = dict(EMPLOYEE, version=row["version"])
    revise.pop("code")
    assert (
        api.post(f"{EMPLOYEES}{row['employee_id']}/revise/", revise, format="json").status_code
        == 404
    )
    incident = dict(
        employee_id=row["employee_id"], kind="day_overtime", hours="2", start="2026-03-02"
    )
    assert api.post(INC, incident, format="json").status_code == 404
    assert _void(api, row).status_code == 404
    # El código queda reservado.
    assert api.post(EMPLOYEES, EMPLOYEE, format="json").status_code == 400
    # No entra en la nómina.
    assert (
        api.post(MONTHLY + "generate/", {"month": "2026-03-01"}, format="json").status_code == 200
    )
    assert api.get(MONTHLY, {"month": "2026-03-01"}).json()["results"] == []
    with company_context(company_a):
        void = EmployeeVoid.objects.get()
        assert (void.reason, void.author) == ("Alta duplicada", admin_a.email)
        log = AuditLog.objects.filter(action="delete").get()
        assert log.changes["voided"] is True
        assert log.changes["code"] == "EMP-7"
        assert log.changes["text_changed"] == ["reason"]
        assert "Alta duplicada" not in str(log.changes)


def test_history_blocks_the_void(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    edited = _create(api, code="EMP-1")
    revise = dict(EMPLOYEE, version=edited["version"], name="Otro nombre")
    revise.pop("code")
    edited = api.post(f"{EMPLOYEES}{edited['employee_id']}/revise/", revise, format="json").json()
    with_incident = _create(api, code="EMP-2")
    incident = dict(
        employee_id=with_incident["employee_id"], kind="day_overtime", hours="2", start="2026-03-02"
    )
    assert api.post(INC, incident, format="json").status_code == 201
    registered = _create(api, code="EMP-3")
    contract = dict(
        operation="register", version=registered["version"], start="2025-01-01", end=None
    )
    registered = api.post(
        f"{EMPLOYEES}{registered['employee_id']}/contract/", contract, format="json"
    ).json()
    with_slip = _create(api, code="EMP-4")
    assert (
        api.post(MONTHLY + "generate/", {"month": "2026-03-01"}, format="json").status_code == 200
    )
    with_slip = next(r for r in _listed(api) if r["code"] == "EMP-4")
    with_incident = next(r for r in _listed(api) if r["code"] == "EMP-2")
    assert not any(r["voidable"] for r in _listed(api))
    for row in (edited, with_incident, registered, with_slip):
        response = _void(api, row)
        assert response.status_code == 400, row["code"]
        assert response.json()["code"] == "employee_has_history"
    with company_context(company_a):
        assert not EmployeeVoid.objects.exists()


def test_stale_version_and_validation(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    row = _create(api)
    assert _void(api, dict(row, version=row["version"] + 99)).status_code == 409
    assert _void(api, row, reason="   ").status_code == 400
    assert _void(api, row, reason="x" * 251).status_code == 400
    url = f"{EMPLOYEES}{row['employee_id']}/void/"
    body = dict(version=row["version"], reason="Duplicado", extra=1)
    assert api.post(url, body, format="json").status_code == 400


def test_only_the_admin_voids(make_user, client_for, company_a, admin_a):
    row = _create(client_for(admin_a, company_a))
    hr = client_for(_member(make_user, company_a, Role.HR, "hr@example.com"), company_a)
    delegated = client_for(
        _member(make_user, company_a, Role.ACCOUNTANT, "d@example.com", can_manage_payroll=True),
        company_a,
    )
    viewer = client_for(_member(make_user, company_a, Role.VIEWER, "v@example.com"), company_a)
    for client in (hr, delegated, viewer):
        assert _void(client, row).status_code == 403
    assert len(_listed(hr)) == 1


def test_other_company_cannot_void(client_for, admin_a, company_a, admin_b, company_b):
    row = _create(client_for(admin_a, company_a))
    assert _void(client_for(admin_b, company_b), row).status_code == 404
    with company_context(company_a):
        assert not EmployeeVoid.objects.exists()


def test_void_rows_are_append_only(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    assert _void(api, _create(api)).status_code == 204
    with company_context(company_a):
        pk = EmployeeVoid.objects.get().pk
    for sql in ("UPDATE payroll_employeevoid SET reason='x'", "DELETE FROM payroll_employeevoid"):
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql + " WHERE id = %s", [pk])


ADV = "/api/payroll/advances/"
LOANS = "/api/payroll/loans/"


def _advance(api, employee_id, key="a", **extra):
    body = dict(
        employee_id=employee_id, request_key=key * 32, date="2026-03-02", amount="50000", **extra
    )
    return api.post(LOANS if "installment" in extra else ADV, body, format="json")


def test_advance_loan_or_vacation_movement_blocks_the_void(client_for, admin_a, company_a):
    """Un anticipo, un préstamo o un ajuste de vacaciones son historial (D-237)."""
    api = client_for(admin_a, company_a)
    with_advance = _create(api, code="EMP-1")
    assert _advance(api, with_advance["employee_id"]).status_code == 201
    with_loan = _create(api, code="EMP-2")
    loan = _advance(
        api, with_loan["employee_id"], key="b", installment="10000", first_month="2026-04-01"
    )
    assert loan.status_code == 201, loan.data
    with_vacation = _create(api, code="EMP-3")
    adjust = dict(version=0, days=5, reason="Saldo inicial")
    path = f"{EMPLOYEES}{with_vacation['employee_id']}/vacations/adjust/"
    assert api.post(path, adjust, format="json").status_code == 200
    assert not any(r["voidable"] for r in _listed(api))
    for row in (with_advance, with_loan, with_vacation):
        response = _void(api, row)
        assert response.status_code == 400, row["code"]
        assert response.json()["code"] == "employee_has_history"
    with company_context(company_a):
        assert not EmployeeVoid.objects.exists()


def test_voided_employee_cannot_receive_advances_loans_or_vacation_days(
    client_for, admin_a, company_a
):
    api = client_for(admin_a, company_a)
    row = _create(api)
    assert _void(api, row).status_code == 204
    employee_id = row["employee_id"]
    assert _advance(api, employee_id).status_code == 404
    loan = _advance(api, employee_id, key="b", installment="10000", first_month="2026-04-01")
    assert loan.status_code == 404
    adjust = dict(version=0, days=5, reason="Saldo inicial")
    path = f"{EMPLOYEES}{employee_id}/vacations/adjust/"
    assert api.post(path, adjust, format="json").status_code == 404
    contract = dict(operation="register", version=row["version"], start="2025-01-01", end=None)
    assert (
        api.post(f"{EMPLOYEES}{employee_id}/contract/", contract, format="json").status_code == 404
    )
    with company_context(company_a):
        employee = EmployeeVoid.objects.get().employee
        assert not employee.advances.exists()
        assert not employee.vacation_movements.exists()
        assert employee.revisions.count() == 1


def test_voided_employee_is_not_found_by_the_lookup_search(client_for, admin_a, company_a):
    """El buscador de Incidencias y Anticipos no ofrece al anulado ni buscando su código."""
    api = client_for(admin_a, company_a)
    kept = _create(api, code="EMP-1", name="Persona Conservada")
    voided = _create(api, code="EMP-2", name="Persona Duplicada")
    assert _void(api, voided).status_code == 204
    for term in ("EMP-2", "Duplicada", "Persona"):
        found = api.get(EMPLOYEES + "lookup/", {"search": term}).json()["results"]
        assert voided["employee_id"] not in {r["employee_id"] for r in found}, term
    found = api.get(EMPLOYEES + "lookup/", {"search": "Persona"}).json()["results"]
    assert [r["employee_id"] for r in found] == [kept["employee_id"]]
    assert api.get(EMPLOYEES, {"search": "EMP-2"}).json()["results"] == []
