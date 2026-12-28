import pytest
from django.core.management import call_command

from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.payroll.models import ContractRevision, Employee

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("any_code")]
URL = "/api/payroll/employees/"
DATA = dict(
    name="Prueba Uno",
    code="emp-1",
    department="Ventas",
    position="Analista",
    schedule="day",
    base_salary="750000",
    effective_from="2025-01-01",
)


def test_position_catalog_and_search(client_for, admin_a, company_a):
    from apps.payroll.management.commands.load_demo_employees import POSITIONS

    api = client_for(admin_a, company_a)
    for i, (_, position, _) in enumerate(POSITIONS):
        response = api.post(
            URL, {**DATA, "position": position, "code": f"P{i}"}, format="json"
        ).json()
        assert response["position"] == position
        labels = response["position_labels"]
        assert labels["es"] == position
        for lang in ("fr", "en"):
            results = api.get(URL, {"search": labels[lang]}).json()
            assert results["count"] == 1
            assert results["total_base_salary"] == DATA["base_salary"]
            assert results["results"][0]["position"] == position
    other = api.post(URL, {**DATA, "position": "Analista contable senior"}, format="json").json()
    assert other["position_labels"] is None
    assert api.get(URL, {"search": "accounting"}).json()["count"] == 1
    assert api.get(URL, {"search": "d'entrepot"}).json()["count"] == 1
    assert api.get(URL, {"search": "senior"}).json()["count"] == 1


def test_history_scope_and_optimistic_concurrency(
    client_for, admin_a, admin_b, company_a, company_b
):
    api = client_for(admin_a, company_a)
    other = client_for(admin_b, company_b)
    response = api.post(URL, DATA, format="json")
    assert response.status_code == 201, response.data
    row = response.json()
    assert row["code"] == "EMP-1"
    assert api.post(URL, DATA, format="json").status_code == 400
    path = f"{URL}{row['employee_id']}/"
    update = {**DATA, "version": row["version"], "base_salary": "860000", "schedule": "mixed"}
    del update["code"]
    assert other.get(path + "history/").status_code == 404
    assert other.post(path + "revise/", update, format="json").status_code == 404
    assert other.get(URL).json()["count"] == 0
    assert api.post(path + "revise/", update, format="json").status_code == 200
    conflict = api.post(path + "revise/", update, format="json")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "version_conflict"
    history = api.get(path + "history/").json()["results"]
    assert [item["base_salary"] for item in history] == ["860000", "750000"]
    assert api.get(URL + "?schedule=day").json()["count"] == 0
    listing = api.get(URL + "?search=ventas")
    assert "no-store" in listing["Cache-Control"]
    assert listing.json()["total_base_salary"] == "860000"
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="payroll.ContractRevision").count() == 2


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_admin_only(role, make_user, client_for, company_a):
    user = make_user("payroll@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    client = client_for(user, company_a)
    assert client.get(URL + "lookup/").status_code == 403
    assert client.get(URL + "1/vacations/").status_code == 403
    assert client.post(URL + "1/vacations/adjust/", {}, format="json").status_code == 403
    assert client.get(ADV).status_code == 403
    assert client.post(ADV, {}, format="json").status_code == 403
    assert client.get(INC).status_code == 403
    assert client.post(INC, {}, format="json").status_code == 403
    assert client.get(URL).status_code == 403
    assert client.post(URL, DATA, format="json").status_code == 403
    assert client.get(URL + "1/history/").status_code == 403


def test_validation(admin_a, company_a, client_for):
    api = client_for(admin_a, company_a)
    for bad in [
        {"base_salary": "-1"},
        {"base_salary": "0.9"},
        {"company": 1},
        {"effective_from": "2999-01-01"},
    ]:
        assert api.post(URL, {**DATA, **bad}, format="json").status_code == 400
    assert api.post(URL, {**DATA, "base_salary": "200000"}, format="json").status_code == 201


def test_repeatable_demo(settings, admin_a, company_a, company_b):
    settings.DEBUG = True
    for _ in range(2):
        call_command("load_demo_employees", company=company_a.subdomain, user=admin_a.pk)
    with company_context(company_a):
        salaries = list(ContractRevision.objects.values_list("base_salary", flat=True))
        assert len(salaries) == Employee.objects.count() == 40
        assert (min(salaries), max(salaries)) == (600000, 1200000)
    with company_context(company_b):
        assert not Employee.objects.exists()


def test_paged_salary_totals(client_for, admin_a, company_a):
    from apps.payroll.serializers import EmployeeInput
    from apps.payroll.services import create_employee

    with company_context(company_a):
        for number in range(51):
            body = EmployeeInput(data={**DATA, "code": f"EMP-{number}"})
            body.is_valid(raise_exception=True)
            create_employee(admin_a, **body.validated_data)
    api = client_for(admin_a, company_a)
    listing = api.get(URL + "?page=2").json()
    assert listing["count"] == 51
    assert len(listing["results"]) == 1
    assert listing["total_base_salary"] == str(51 * 750000)
    assert api.get(URL + "?ordering=-code&page=2").json()["results"][0]["code"] == "EMP-0"


def test_directory_filters_and_order(client_for, admin_a, company_a, admin_b, company_b):
    api = client_for(admin_a, company_a)
    other = client_for(admin_b, company_b)
    other.post(URL, {**DATA, "department": "Privado"}, format="json")
    for code, name, position, department, salary in [
        ("C", "Ana", "Analista de sistemas", "TI", "900000"),
        ("B", "Bruno", "Gestor de cuentas", "Comercial", "1000000"),
        ("A", "Celia", "Técnico de mantenimiento", "TI", "700000"),
    ]:
        result = api.post(
            URL,
            dict(
                DATA,
                code=code,
                name=name,
                position=position,
                department=department,
                base_salary=salary,
            ),
            format="json",
        )
        assert result.status_code == 201

    def codes(**filters):
        data = api.get(URL, filters).json()
        assert data["departments"] == ["Comercial", "TI"]
        return "".join(row["code"] for row in data["results"])

    assert codes() == "CBA"
    assert codes(ordering="code") == "ABC"
    assert codes(ordering="-name") == "ABC"
    assert codes(ordering="salary") == "ACB"
    assert codes(ordering="-salary") == "BCA"
    assert codes(ordering="position", language="en") == "BAC"
    assert codes(ordering="position", language="es") == "CBA"
    assert codes(ordering="department") == "BCA"
    assert codes(ordering="schedule") == "CBA"
    assert codes(ordering="contract") == "CBA"
    assert codes(department="TI", schedule="day", status="unregistered", ordering="salary") == "AC"
    assert codes(department="TI", search="maintenance") == "A"
    assert api.get(URL, {"department": "TI"}).json()["total_base_salary"] == "1600000"
    assert api.get(URL, {"ordering": "employee__company_id"}).status_code == 400


INC = "/api/payroll/incidents/"


def test_incident_workflow(client_for, admin_a, second_admin_a, admin_b, company_a, company_b):
    api = client_for(admin_a, company_a)
    approver = client_for(second_admin_a, company_a)
    other = client_for(admin_b, company_b)
    emp = api.post(URL, DATA, format="json").json()
    fields = dict(kind="day_overtime", hours="2.25", start="2026-06-01")
    data = dict(employee_id=emp["employee_id"], **fields)
    assert other.post(INC, data, format="json").status_code == 404
    res = api.post(INC, data, format="json")
    assert res.status_code == 201, res.data
    row = res.json()
    assert row["status"] == "pending" and row["hours"] == "2.25"
    assert api.post(INC, data, format="json").status_code == 400
    path = f"{INC}{row['incident_id']}/"
    assert other.get(path + "history/").status_code == 404
    assert other.get(INC).json()["count"] == 0
    changed = api.post(
        path + "revise/", dict(fields, version=row["version"], hours="3"), format="json"
    ).json()
    decision = dict(status="approved", version=row["version"])
    assert api.post(path + "decide/", decision, format="json").status_code == 409
    decision["version"] = changed["version"]
    approved = approver.post(path + "decide/", decision, format="json").json()
    assert approved["status"] == "approved"
    assert api.get(INC, {"status": "pending"}).json()["count"] == 0
    assert api.get(INC, {"search": "Prueba", "kind": "day_overtime"}).json()["count"] == 1
    cancel = dict(status="cancelled", version=approved["version"])
    assert api.post(path + "decide/", cancel, format="json").status_code == 400
    assert (
        api.post(path + "decide/", dict(cancel, reason="Corrección"), format="json").status_code
        == 200
    )
    history = api.get(path + "history/").json()
    assert [r["status"] for r in history["results"]] == [
        "cancelled",
        "approved",
        "pending",
        "pending",
    ]
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="payroll.Incident").count() == 4


def test_incident_values(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    emp = api.post(URL, DATA, format="json").json()
    eid = emp["employee_id"]
    api.post(
        f"{URL}{eid}/contract/",
        dict(version=emp["version"], operation="register", start="2025-01-01", end="2025-08-31"),
        format="json",
    )

    def add(kind, day="2025-05-31", **kwargs):
        return api.post(
            INC, dict(employee_id=eid, kind=kind, start=day, **kwargs), format="json"
        ).status_code

    assert add("bonus", amount="15000") == 201
    assert add("deduction", amount="1.5") == 400
    assert add("late", hours="25") == 400
    assert add("absence", amount="1") == 400
    assert add("night_overtime", hours="0") == 400
    assert add("leave", day="2025-09-01") == 400
    assert add("vacation", end="2025-06-02") == 201
    assert add("leave", day="2025-06-02") == 400
    assert api.get(INC, {"since": "2025-06-01", "until": "2025-06-30"}).json()["count"] == 1


def test_rejected_incident_is_final(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    emp = api.post(URL, DATA, format="json").json()
    payload = dict(
        employee_id=emp["employee_id"], kind="deduction", start="2025-02-01", amount="200"
    )
    row = api.post(INC, payload, format="json").json()
    assert row["amount"] == "200"
    path = f"{INC}{row['incident_id']}/decide/"
    reject = dict(version=row["version"], status="rejected")
    assert api.post(path, reject, format="json").status_code == 400
    result = api.post(path, dict(reject, reason="Importe incorrecto"), format="json").json()
    assert result["status"] == "rejected"
    assert (
        api.post(
            path, dict(version=result["version"], status="approved"), format="json"
        ).status_code
        == 400
    )
    assert api.post(INC, payload, format="json").status_code == 201


def test_employee_lookup(client_for, company_a, admin_a, company_b, admin_b):
    api = client_for(admin_a, company_a)
    emp = api.post(URL, DATA, format="json").json()
    url = URL + "lookup/"
    expected = [dict(employee_id=emp["employee_id"], name=DATA["name"], code="EMP-1")]
    for term in ("prueba", "emp-1"):
        assert api.get(url, {"search": term}).json()["results"] == expected
    assert api.get(url, {"search": DATA["department"]}).json()["count"] == 0
    assert client_for(admin_b, company_b).get(url).json()["count"] == 0


def test_vacation_balance(client_for, admin_a, second_admin_a, admin_b, company_a, company_b):
    api = client_for(admin_a, company_a)
    approver = client_for(second_admin_a, company_a)
    other = client_for(admin_b, company_b)
    eid = api.post(URL, DATA, format="json").json()["employee_id"]
    path = f"{URL}{eid}/vacations/"
    assert api.get(path).json()["balance"] == 0
    assert other.get(path).status_code == 404
    change = dict(version=0, days=7, reason="Inicial")
    assert other.post(path + "adjust/", change, format="json").status_code == 404
    assert api.post(path + "adjust/", change, format="json").json()["balance"] == 7
    assert api.post(path + "adjust/", change, format="json").status_code == 409
    item = api.post(
        INC,
        dict(employee_id=eid, kind="vacation", start="2026-12-28", end="2027-01-05"),
        format="json",
    ).json()
    decision = f"{INC}{item['incident_id']}/decide/"
    approve = dict(version=item["version"], status="approved")
    for extra in ({}, {"days": 0}, {"days": 8}, {"days": 1.5}):
        assert approver.post(decision, {**approve, **extra}, format="json").status_code == 400
    result = approver.post(decision, dict(approve, days=5), format="json").json()
    assert api.get(path).json()["balance"] == 2
    cancel = dict(version=result["version"], status="cancelled", reason="Cambio")
    assert api.post(decision, cancel, format="json").status_code == 200
    assert api.post(decision, cancel, format="json").status_code == 409
    state = api.get(path).json()
    assert state["balance"] == 7
    assert [r["days"] for r in state["results"]] == [5, -5, 7]
    assert (
        api.post(
            path + "adjust/", dict(change, version=state["version"], days=-8), format="json"
        ).status_code
        == 400
    )


ADV = "/api/payroll/advances/"


def test_advances(client_for, admin_a, company_a, admin_b, company_b):
    api = client_for(admin_a, company_a)
    other = client_for(admin_b, company_b)
    eid = api.post(URL, DATA, format="json").json()["employee_id"]
    data = dict(employee_id=eid, request_key="a" * 32, date="2025-01-10", amount="90000")
    assert other.post(ADV, data, format="json").status_code == 404
    for amount in ["0", "-1", "0.5"]:
        assert api.post(ADV, dict(data, amount=amount), format="json").status_code == 400
    first = api.post(ADV, data, format="json")
    assert first.status_code == 201, first.data
    row = first.json()
    assert row["remaining"] == "90000" and row["version"] == 0
    assert api.post(ADV, data, format="json").json()["id"] == row["id"]
    assert api.post(ADV, dict(data, amount="1"), format="json").status_code == 400
    assert api.get(ADV, {"search": "Prueba", "status": "open"}).json()["count"] == 1
    path = f"{ADV}{row['id']}/"

    def move(version=0, kind="repay", **fields):
        return api.post(
            path + "move/",
            dict(version=version, kind=kind, **{"date": "2025-01-12", **fields}),
            format="json",
        )

    assert other.get(ADV).json()["count"] == 0
    assert other.get(path + "history/").status_code == 404
    assert (
        other.post(
            path + "move/",
            dict(version=0, kind="repay", date=data["date"], amount="1"),
            format="json",
        ).status_code
        == 404
    )
    assert move(amount="1", date="2025-01-01").status_code == 400
    assert move(amount="90001").status_code == 400
    partial = move(amount="30000").json()
    assert partial["remaining"] == "60000"
    assert move(amount="30000").status_code == 409
    v = partial["version"]
    assert move(v, "cancel", note="error").status_code == 400
    assert move(v, "correct", amount="30001", note="error").status_code == 400
    assert move(v, amount="1", date="2025-01-11").status_code == 400
    final = move(v, amount="60000").json()
    assert final["remaining"] == "0" and final["status"] == "paid"
    assert api.get(ADV, {"status": "paid"}).json()["count"] == 1
    corrected = move(final["version"], "correct", amount="90000", note="Duplicado").json()
    assert corrected["remaining"] == "90000"
    assert move(corrected["version"], "cancel").status_code == 400
    cancelled = move(corrected["version"], "cancel", note="Anular").json()
    assert cancelled["status"] == "cancelled" and cancelled["remaining"] == "0"
    assert move(cancelled["version"], amount="1").status_code == 400
    history = api.get(path + "history/").json()
    assert history["count"] == 4
    assert history["advance"] == cancelled
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="payroll.Advance").count() == 1
        assert AuditLog.objects.filter(object_type="payroll.AdvanceMovement").count() == 4


MONTHLY = "/api/payroll/monthly/"
PERIOD = {"month": "2026-06-01"}


def test_monthly_cash(client_for, admin_a, admin_b, company_a, company_b, make_user):
    from apps.payroll.monthly import MANUAL as FIELDS

    user = make_user("hr@example.com")
    member = Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    api = client_for(admin_a, company_a)
    other = client_for(admin_b, company_b)
    hr = client_for(user, company_a)
    grant = f"{MONTHLY}{member.pk}/delegate/"
    assert hr.get(MONTHLY, PERIOD).status_code == 403
    assert other.post(grant, {"enabled": True}, format="json").status_code == 404
    assert api.get(MONTHLY + "access/").status_code == 200
    assert api.post(grant, {"enabled": True}, format="json").status_code == 204
    assert hr.get(MONTHLY + "access/").status_code == 403
    assert hr.get("/api/me/").json()["can_manage_payroll"]
    emp = hr.post(URL, DATA, format="json").json()
    data = dict(
        employee_id=emp["employee_id"], kind="day_overtime", hours="2.25", start=PERIOD["month"]
    )
    event = hr.post(INC, data, format="json").json()

    def generate():
        return hr.post(MONTHLY + "generate/", PERIOD, format="json")

    settings = dict(
        effective_from=PERIOD["month"],
        expected_version=0,
        day_overtime_rate="1010",
        night_overtime_rate=None,
        social_rate=None,
        fund_rate=None,
        employer_rate=None,
    )
    assert hr.post("/api/payroll/settings/", settings, format="json").status_code == 403
    assert api.post("/api/payroll/settings/", settings, format="json").status_code == 201
    assert generate().json()["changed"] == 1
    assert generate().json()["changed"] == 0
    first = hr.get(MONTHLY, PERIOD).json()["results"][0]
    assert first["inputs"]["salary"] == "750000" and first["inputs"]["day_rate"] == "1010"
    path = MONTHLY + str(first["id"]) + "/review/"
    inputs = dict.fromkeys(FIELDS, "0")
    inputs.update(tax="2000")
    assert hr.post(path, inputs, format="json").status_code == 400
    # El salario y las tarifas no se aceptan en la revisión (D-234).
    assert hr.post(path, dict(inputs, method="cash", salary="1"), format="json").status_code == 400
    inputs["method"] = "transfer"
    result = hr.post(path, inputs, format="json").json()
    assert result["net"] == "748000"
    assert hr.post(path, inputs, format="json").status_code == 409
    decision = dict(status="approved", version=event["version"])
    assert (
        api.post(f"{INC}{event['incident_id']}/decide/", decision, format="json").status_code == 200
    )

    def approve(client):
        return client.post(
            MONTHLY + "approve/", dict(PERIOD, version=result["id"], code="123456"), format="json"
        )

    assert approve(api).status_code == 409
    assert generate().json()["changed"] == 1
    row = hr.get(MONTHLY, PERIOD).json()["results"][0]
    assert not row["reviewed"]
    result = hr.post(
        MONTHLY + str(row["id"]) + "/review/", dict(inputs, method="cash"), format="json"
    ).json()
    assert result["net"] == "750273"
    assert approve(hr).status_code == 403
    assert approve(api).status_code == 204
    assert generate().status_code == 400
    url = MONTHLY + str(result["id"]) + "/receipt/"
    assert other.get(url, {"lang": "en"}).status_code == 404
    for lang in ["es", "en", "fr"]:
        pdf = hr.get(url, {"lang": lang})
        assert pdf.content.startswith(b"%PDF") and "no-store" in pdf["Cache-Control"]
    assert api.post(grant, {"enabled": False}, format="json").status_code == 204
    assert hr.get(url, {"lang": "es"}).status_code == 403


def test_hr_role(make_user, client_for, company_a):
    user = make_user("staff@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.HR)
    hr = client_for(user, company_a)
    assert hr.get("/api/me/").json()["role"] == "hr"
    assert hr.post(URL, DATA, format="json").status_code == 201
    assert hr.post(MONTHLY + "generate/", PERIOD, format="json").status_code == 200
    for url in (MONTHLY + "access/", "/api/memberships/", "/api/accounting/accounts/"):
        assert hr.get(url).status_code == 403, url
    for url in ("approve/", "1/delegate/"):
        assert hr.post(MONTHLY + url, {}, format="json").status_code == 403


@pytest.mark.parametrize("method", ["cash", "transfer"])
def test_salary_payments(
    method, untaxed, client_for, admin_a, admin_b, company_a, company_b, make_user
):
    from apps.payroll.monthly import MANUAL as FIELDS

    user = make_user("hrpay@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.HR)
    hr = client_for(user, company_a)
    api = client_for(admin_a, company_a)
    other = client_for(admin_b, company_b)
    for code in ["A1", "A2"]:
        assert api.post(URL, dict(DATA, code=code), format="json").status_code == 201
    assert api.post(MONTHLY + "generate/", PERIOD, format="json").status_code == 200
    reviews = []
    for row in api.get(MONTHLY, PERIOD).json()["results"]:
        result = hr.post(
            f"{MONTHLY}{row['id']}/review/",
            dict(dict.fromkeys(FIELDS, "0"), method=method),
            format="json",
        )
        reviews.append(result.json()["id"])
    one, two = reviews

    def pay(client, **kwargs):
        body = dict(
            PERIOD,
            method=method,
            date="2026-06-30",
            reference="ref1",
            request_key="a" * 32,
            lines=[dict(id=one, amount="100000", version=0)],
        )
        return client.post(MONTHLY + "pay/", dict(body, **kwargs), format="json")

    assert pay(api).status_code == 404
    assert (
        api.post(
            MONTHLY + "approve/", dict(PERIOD, version=max(reviews), code="123456"), format="json"
        ).status_code
        == 204
    )
    assert pay(hr).status_code == 403
    assert pay(api, date="2099-01-01").status_code == 400
    assert pay(api, date="2026-05-31").status_code == 400
    assert pay(api, reference=" ").status_code == 400
    assert pay(api, lines=[dict(id=one, amount="1", version=0)] * 2).status_code == 400
    assert pay(api, lines=[dict(id=one, amount="0", version=0)]).status_code == 400
    assert pay(other).status_code == 404
    assert pay(api, method="transfer" if method == "cash" else "cash").status_code == 400
    assert pay(api).status_code == 200
    assert pay(api).status_code == 200
    assert pay(api, reference="different").status_code == 400
    assert pay(api, request_key="b" * 32).status_code == 400
    assert pay(api, request_key="b" * 32, reference="ref2").status_code == 409
    status = api.get(MONTHLY, PERIOD).json()
    assert status["paid"] == "100000"
    version = next(r for r in status["results"] if r["id"] == one)["payment_version"]
    lines = [
        dict(id=two, amount="750000", version=0),
        dict(id=one, amount="650001", version=version),
    ]
    assert pay(api, lines=lines, request_key="b" * 32, reference="batch").status_code == 400
    assert api.get(MONTHLY, PERIOD).json()["paid"] == "100000"
    lines[1]["amount"] = "650000"
    assert pay(api, lines=lines, request_key="b" * 32, reference="batch").json()["count"] == 2
    assert api.get(MONTHLY, PERIOD).json()["paid"] == "1500000"
    history = f"{MONTHLY}{one}/payments/"
    assert other.get(history).status_code == 404
    result = hr.get(history).json()
    assert result["count"] == 2
    payment = result["results"][0]
    assert (
        pay(
            api,
            request_key="c" * 32,
            reference="after",
            lines=[dict(id=one, amount="1", version=payment["id"])],
        ).status_code
        == 400
    )
    assert payment["author"] == admin_a.email and payment["method"] == method
    url = f"{MONTHLY}{payment['id']}/voucher/"
    assert other.get(url, {"lang": "es"}).status_code == 404
    for lang in ["es", "en", "fr"]:
        assert api.get(url, {"lang": lang}).content.startswith(b"%PDF")

    reverse = f"{MONTHLY}{payment['id']}/reverse/"
    reason = {"reason": "Importe incorrecto"}
    assert payment["reversal"] is None
    assert hr.post(reverse, reason, format="json").status_code == 403
    assert other.post(reverse, reason, format="json").status_code == 404
    for invalid in (
        {},
        {"reason": "   "},
        dict(reason, amount="10"),
        dict(reason, author="test"),
    ):
        assert api.post(reverse, invalid, format="json").status_code == 400
    response = api.post(reverse, reason, format="json")
    assert response.status_code == 201, response.data
    reversal = response.json()
    assert reversal["reason"] == reason["reason"] and reversal["author"] == admin_a.email
    assert api.post(reverse, reason, format="json").status_code == 409
    updated = hr.get(history).json()
    assert updated["count"] == 2
    assert updated["results"][0] == dict(payment, reversal=reversal)
    status = hr.get(MONTHLY, PERIOD).json()
    assert status["approved"] and status["paid"] == "850000"
    by_id = {item["id"]: item for item in status["results"]}
    assert by_id[one]["paid"] == "100000" and by_id[two]["paid"] == "750000"
    for lang in ["es", "en", "fr"]:
        assert hr.get(url, {"lang": lang}).content.startswith(b"%PDF")
    correction = dict(request_key="d" * 32, reference="correction")
    line = dict(id=one, amount="650000", version=payment["id"])
    assert pay(api, **correction, lines=[line]).status_code == 409
    line["version"] = by_id[one]["payment_version"]
    assert pay(api, **correction, lines=[line]).status_code == 200
    assert api.get(MONTHLY, PERIOD).json()["paid"] == "1500000"
    with company_context(company_a):
        assert (
            AuditLog.objects.filter(
                object_type="payroll.SalaryPaymentReversal", object_id=str(reversal["id"])
            ).count()
            == 1
        )


def test_employee_loans(
    untaxed, client_for, admin_a, second_admin_a, admin_b, company_a, company_b
):
    from apps.payroll.monthly import MANUAL as FIELDS

    api = client_for(admin_a, company_a)
    other = client_for(admin_b, company_b)
    employee = api.post(URL, DATA, format="json").json()["employee_id"]
    loans = "/api/payroll/loans/"
    payload = dict(
        employee_id=employee,
        request_key="d" * 32,
        date="2025-01-10",
        amount="100000",
        installment="40000",
        first_month="2025-02-01",
    )
    for bad in [
        dict(installment="0"),
        dict(installment="100001"),
        dict(first_month="2024-12-01"),
        dict(first_month="2025-02-02"),
    ]:
        assert api.post(loans, dict(payload, **bad), format="json").status_code == 400
    assert api.post(ADV, payload, format="json").status_code == 400
    response = api.post(loans, payload, format="json")
    assert response.status_code == 201, response.data
    loan = response.json()
    pk = loan["id"]
    assert api.post(loans, payload, format="json").json()["id"] == pk
    assert api.get(ADV).json()["count"] == 0
    assert other.get(loans).json()["count"] == 0
    path = f"{loans}{pk}/"
    assert other.get(path + "history/").status_code == 404
    assert api.get(f"{ADV}{pk}/history/").status_code == 404

    def current():
        return api.get(path + "history/").json()["advance"]

    def generate(month):
        response = api.post(MONTHLY + "generate/", {"month": month}, format="json")
        assert response.status_code == 200, response.data
        return api.get(MONTHLY, {"month": month}).json()["results"][0]

    def review(row, ids):
        data = dict(dict.fromkeys(FIELDS, "0"), method="cash", loan_ids=ids)
        return api.post(f"{MONTHLY}{row['id']}/review/", data, format="json")

    approver = client_for(second_admin_a, company_a)

    def approve(row):
        return approver.post(
            MONTHLY + "approve/",
            dict(month=row["month"], version=row["id"], code="123456"),
            format="json",
        )

    assert generate("2025-01-01")["deductions"] == "0"
    draft = generate("2025-02-01")
    assert draft["deductions"] == "40000"
    assert generate(draft["month"])["id"] == draft["id"]
    assert current()["remaining"] == "100000"
    assert review(draft, [pk + 1]).status_code == 400
    assert review(draft, [pk, pk]).status_code == 400
    deferred = review(draft, []).json()
    assert deferred["net"] == "750000"
    assert approve(deferred).status_code == 204
    assert current()["remaining"] == "100000"
    for month, due, balance in [
        ("2025-03-01", "40000", "60000"),
        ("2025-04-01", "40000", "20000"),
        ("2025-05-01", "20000", "0"),
    ]:
        draft = generate(month)
        row = review(draft, [pk]).json()
        assert row["deductions"] == due
        assert approve(row).status_code == 204
        assert approve(row).status_code == 400
        assert current()["remaining"] == balance
        assert api.get(f"{MONTHLY}{row['id']}/receipt/", {"lang": "es"}).content.startswith(b"%PDF")
    assert current()["status"] == "paid"
    assert generate("2025-06-01")["deductions"] == "0"
    history = api.get(path + "history/").json()
    assert history["count"] == 3 and history["results"][0]["month"] == "2025-05-01"
    assert (
        api.post(
            path + "move/",
            dict(
                kind="correct",
                amount="1",
                version=current()["version"],
                date=current()["last_date"],
                note="No",
            ),
            format="json",
        ).status_code
        == 400
    )
    payload.update(request_key="e" * 32, first_month="2025-07-01")
    second = api.post(loans, payload, format="json").json()
    draft = generate("2025-07-01")
    reviewed = review(draft, [second["id"]]).json()
    repayment = dict(kind="repay", amount="90000", date="2025-07-02", version=0)
    assert api.post(f"{loans}{second['id']}/move/", repayment, format="json").status_code == 200
    assert approve(reviewed).status_code == 409
    assert generate("2025-07-01")["deductions"] == "10000"

    # Al recalcular se conserva la decisión de aplazar aunque cambie el saldo.
    draft = generate("2025-07-01")
    assert review(draft, []).status_code == 200
    direct = api.get(f"{loans}{second['id']}/history/").json()["advance"]
    correction = dict(
        repayment, version=direct["version"], kind="correct", amount="20000", note="Error"
    )
    assert api.post(f"{loans}{second['id']}/move/", correction, format="json").status_code == 200
    draft = generate("2025-07-01")
    assert draft["inputs"]["loan_ids"] == [] and draft["deductions"] == "0"
    assert draft["source"]["loans"][0]["due"] == "30000"
    assert not draft["reviewed"]
