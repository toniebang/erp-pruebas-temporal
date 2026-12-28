"""Cálculo de la nómina con los ajustes del mes (D-232 a D-234)."""

import datetime

import pytest

from apps.core.models import Membership, Role, User
from apps.core.tenancy import company_context
from apps.payroll.incidents import current
from apps.payroll.models import PayrollApproval, Payslip
from apps.payroll.monthly import (
    MANUAL,
    computed,
    incident_period,
    overtime,
    totals,
    worked_days,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("any_code")]
D = datetime.date
EMPLOYEES = "/api/payroll/employees/"
INC = "/api/payroll/incidents/"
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


@pytest.mark.parametrize(
    ("month", "start", "last", "days"),
    [
        (D(2026, 3, 1), None, None, 30),
        (D(2026, 2, 1), None, None, 30),
        (D(2026, 3, 1), D(2026, 3, 20), None, 11),  # mes de 31 días
        (D(2026, 2, 1), D(2026, 2, 20), None, 11),  # febrero cuenta hasta el 30
        (D(2026, 3, 1), None, D(2026, 3, 15), 15),
        (D(2026, 3, 1), D(2026, 3, 31), None, 1),
        (D(2026, 3, 1), D(2026, 3, 10), D(2026, 3, 19), 10),
        (D(2026, 3, 1), D(2026, 1, 5), D(2026, 4, 30), 30),
    ],
)
def test_worked_days_over_30(month, start, last, days):
    assert worked_days(month, start, last) == days


def test_incident_period_runs_from_the_16th_to_the_15th():
    assert incident_period(D(2026, 1, 1)) == (D(2025, 12, 16), D(2026, 1, 15))
    assert incident_period(D(2026, 3, 1)) == (D(2026, 2, 16), D(2026, 3, 15))


def test_computed_amounts():
    source = {
        "base": "300000",
        "days": 11,
        "day_overtime": "2",
        "night_overtime": "0",
        "rates": {
            "day_overtime_rate": "2500",
            "night_overtime_rate": None,
            "social_rate": "4.500",
            "fund_rate": "0.500",
            "employer_rate": None,
        },
    }
    values = computed(source)
    assert values == {
        "salary": "110000",
        "day_rate": "2500",
        "night_rate": "0",
        "social": "4950",
        "fund": "550",
        "employer": "0",
    }


def _setup(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    employee = api.post(EMPLOYEES, EMPLOYEE, format="json").json()["employee_id"]
    settings = dict(
        effective_from="2026-01-01",
        expected_version=0,
        day_overtime_rate="2500",
        night_overtime_rate="3000",
        social_rate="4.5",
        fund_rate="0.5",
        employer_rate="10",
    )
    assert api.post(SETTINGS, settings, format="json").status_code == 201
    # Quien prepara no aprueba (D-252): las decisiones las toma otro administrador.
    second = User.objects.create_user("aprobador@example.com", "x")
    Membership.objects.create(user=second, company=company_a, role=Role.ADMIN)
    api.approver = client_for(second, company_a)
    return api, employee


def _incident(api, employee, start, kind="day_overtime", hours="2"):
    row = api.post(
        INC, dict(employee_id=employee, kind=kind, hours=hours, start=start), format="json"
    ).json()
    decision = dict(status="approved", version=row["version"])
    approved = api.approver.post(f"{INC}{row['incident_id']}/decide/", decision, format="json")
    assert approved.status_code == 200, approved.data
    return row["incident_id"]


def _slip(api, month):
    assert api.post(MONTHLY + "generate/", {"month": month}, format="json").status_code == 200
    return api.get(MONTHLY, {"month": month}).json()["results"][0]


def _review(api, slip, **extra):
    body = dict(dict.fromkeys(MANUAL, "0"), method="cash", **extra)
    response = api.post(f"{MONTHLY}{slip['id']}/review/", body, format="json")
    assert response.status_code == 200, response.data
    return response.json()


def _approve(api, row):
    response = api.approver.post(
        MONTHLY + "approve/",
        dict(month=row["month"], version=row["id"], code="123456"),
        format="json",
    )
    assert response.status_code == 204, response.data


def test_month_uses_settings_and_the_16_to_15_period(client_for, admin_a, company_a):
    api, employee = _setup(client_for, admin_a, company_a)
    inside = _incident(api, employee, "2026-02-20")
    _incident(api, employee, "2026-03-15", kind="night_overtime", hours="1")
    later = _incident(api, employee, "2026-03-16")
    slip = _slip(api, "2026-03-01")
    source, inputs = slip["source"], slip["inputs"]
    assert source["period"] == ["2026-02-16", "2026-03-15"]
    assert source["days"] == 30
    assert [(item[2], item[4]) for item in source["overtime"]] == [
        ("2026-02-20", inside),
        ("2026-03-15", inside + 1),
    ]
    assert "2026-03-16" not in {item[2] for item in source["incidents"]}
    assert later
    assert inputs["salary"] == "300000"
    assert inputs["social"] == "13500" and inputs["fund"] == "1500"
    assert inputs["employer"] == "30000"
    # 2 h × 2.500 + 1 h × 3.000 = 8.000; deducciones 13.500 + 1.500 e impuesto. Base anual:
    # 293.000 × 12 = 3.516.000; (3.516.000 − 1.400.000) × 10 % ÷ 12 = 17.633,33.
    assert slip["gross"] == "308000"
    assert inputs["tax"] == "17633"
    assert slip["net"] == "275367"
    reviewed = _review(api, slip, tax="1000")
    assert reviewed["inputs"]["salary"] == "300000"
    assert reviewed["net"] == "292000"


def test_excluded_overtime_moves_to_the_next_month(client_for, admin_a, company_a):
    api, employee = _setup(client_for, admin_a, company_a)
    first = _incident(api, employee, "2026-02-20")
    second = _incident(api, employee, "2026-03-01")
    march = _slip(api, "2026-03-01")
    bad = dict(dict.fromkeys(MANUAL, "0"), method="cash", excluded_overtime=[999])
    assert api.post(f"{MONTHLY}{march['id']}/review/", bad, format="json").status_code == 400
    revisions = {item[4]: item[0] for item in march["source"]["overtime"]}
    reviewed = _review(api, march, excluded_overtime=[revisions[first]])
    # Solo se paga la segunda incidencia: 2 h × 2.500.
    assert reviewed["gross"] == "305000"
    _approve(api, reviewed)
    april = _slip(api, "2026-04-01")
    assert [item[4] for item in april["source"]["overtime"]] == [first]
    assert "2026-03-01" not in {item[2] for item in april["source"]["incidents"]}
    assert second
    assert april["gross"] == "305000"
    _approve(api, _review(api, april))
    may = _slip(api, "2026-05-01")
    assert may["source"]["overtime"] == []


def test_incident_paid_in_an_approved_month_is_not_paid_again(client_for, admin_a, company_a):
    """Transición: una hora extra del 20 de febrero ya pagada en la nómina de febrero,
    aprobada con la regla anterior del mes natural, no se vuelve a pagar en marzo."""
    api, employee = _setup(client_for, admin_a, company_a)
    paid = _incident(api, employee, "2026-02-20")
    unpaid = _incident(api, employee, "2026-03-02")
    with company_context(company_a):
        revision = current().get(incident_id=paid).pk
        Payslip.objects.create(
            employee_id=employee,
            month=D(2026, 2, 1),
            source={"incidents": [[revision, "day_overtime", "2026-02-20", "2026-02-20"]]},
            inputs={"method": "cash"},
            gross=0,
            deductions=0,
            net=0,
            reviewed=True,
            created_by=admin_a,
        )
        PayrollApproval.objects.create(month=D(2026, 2, 1), version=1, created_by=admin_a)
    march = _slip(api, "2026-03-01")
    assert [item[4] for item in march["source"]["overtime"]] == [unpaid]
    assert revision not in {item[0] for item in march["source"]["incidents"]}


def test_partial_month_is_prorated(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    row = api.post(EMPLOYEES, dict(EMPLOYEE, effective_from="2026-03-20"), format="json").json()
    change = dict(operation="register", version=row["version"], start="2026-03-20", end=None)
    response = api.post(f"{EMPLOYEES}{row['employee_id']}/contract/", change, format="json")
    assert response.status_code == 200, response.data
    settings = dict(
        effective_from="2026-01-01",
        expected_version=0,
        day_overtime_rate=None,
        night_overtime_rate=None,
        social_rate="4.5",
        fund_rate=None,
        employer_rate=None,
    )
    assert api.post(SETTINGS, settings, format="json").status_code == 201
    slip = _slip(api, "2026-03-01")
    assert slip["source"]["days"] == 11
    assert slip["inputs"]["salary"] == "110000"
    assert slip["inputs"]["social"] == "4950"
    assert slip["inputs"]["fund"] == "0"
    assert _slip(api, "2026-04-01")["inputs"]["salary"] == "300000"


def test_review_rejects_computed_fields(client_for, admin_a, company_a):
    api, _ = _setup(client_for, admin_a, company_a)
    slip = _slip(api, "2026-03-01")
    for field in ("salary", "social", "fund", "employer", "day_rate", "night_rate"):
        body = dict(dict.fromkeys(MANUAL, "0"), method="cash", **{field: "1"})
        response = api.post(f"{MONTHLY}{slip['id']}/review/", body, format="json")
        assert response.status_code == 400, field


def test_amounts_round_half_up_to_whole_francs():
    """XAF sin decimales: el prorrateo, las cotizaciones y las horas fraccionadas se
    redondean a la unidad, la mitad hacia arriba."""
    rates = dict.fromkeys(
        ("day_overtime_rate", "night_overtime_rate", "social_rate", "fund_rate", "employer_rate")
    )
    assert computed({"base": "45", "days": 1, "rates": rates})["salary"] == "2"  # 1,5
    assert computed({"base": "44", "days": 1, "rates": rates})["salary"] == "1"  # 1,4667
    values = computed({"base": "100", "days": 30, "rates": {**rates, "social_rate": "4.5"}})
    assert values["social"] == "5"  # 4,5
    source = {"day_overtime": "1.5", "night_overtime": "0", "overtime": None}
    source["overtime"] = [[1, "day_overtime", "2026-03-02", "1.50", 1]]
    assert overtime(source, {"day_rate": "2501"}, "day") == 3752  # 3.751,5
    assert overtime(source, {"day_rate": "0"}, "day") == 0
    # Importe máximo de la ficha: el cálculo no pierde precisión.
    big = computed({"base": "99999999999999", "days": 30, "rates": {**rates, "fund_rate": "100"}})
    assert big["salary"] == big["fund"] == "99999999999999"


def test_old_payslip_without_overtime_or_rates_keeps_its_totals_and_pdf(
    client_for, admin_a, company_a
):
    """Recibo aprobado antes de D-233/D-234: sin ``overtime``, ``rates``, ``days`` ni
    ``period`` en ``source``. Las horas salen de ``day_overtime`` y las tarifas de lo
    revisado a mano entonces."""
    api = client_for(admin_a, company_a)
    employee = api.post(EMPLOYEES, EMPLOYEE, format="json").json()["employee_id"]
    source = {
        "company": "Empresa A",
        "code": "EMP-9",
        "name": "Persona Ficticia",
        "position": "Analista",
        "department": "Ventas",
        "base": "300000",
        "start": "2025-01-01",
        "end": "",
        "registered": False,
        "day_overtime": "3",
        "night_overtime": "1.5",
        "absence": "0",
        "late": "0",
        "bonus": "1000",
        "deduction": "0",
        "incidents": [],
    }
    inputs = {
        "salary": "300000",
        "day_rate": "2000",
        "night_rate": "3001",
        "extra": "0",
        "exempt": "0",
        "absence_cost": "0",
        "social": "13500",
        "fund": "1500",
        "tax": "0",
        "other": "0",
        "employer": "0",
        "method": "cash",
    }
    values = totals(source, inputs)
    # 300.000 + 3 h × 2.000 + 1,5 h × 3.001 (4.501,5 → 4.502) + 1.000
    assert values["gross"] == 311502
    assert values["net"] == 311502 - 15000
    with company_context(company_a):
        slip = Payslip.objects.create(
            employee_id=employee,
            month=D(2025, 12, 1),
            source=source,
            inputs=inputs,
            reviewed=True,
            created_by=admin_a,
            **values,
        )
        PayrollApproval.objects.create(month=D(2025, 12, 1), version=slip.pk, created_by=admin_a)
    listed = api.get(MONTHLY, {"month": "2025-12-01"}).json()["results"][0]
    assert listed["gross"] == "311502"
    for lang in ("es", "fr", "en"):
        pdf = api.get(f"{MONTHLY}{slip.pk}/receipt/", {"lang": lang})
        assert pdf.status_code == 200, lang
        assert pdf.content.startswith(b"%PDF")
    # El mes aprobado no se recalcula con la regla nueva.
    assert api.post(MONTHLY + "generate/", {"month": "2025-12-01"}, format="json").status_code == (
        400
    )


def test_settings_changed_after_calculating_block_approval_until_recalculated(
    client_for, admin_a, company_a
):
    api, _ = _setup(client_for, admin_a, company_a)
    slip = _slip(api, "2026-03-01")
    reviewed = _review(api, slip, tax="1000")
    assert reviewed["inputs"]["social"] == "13500"
    current = api.get(SETTINGS).json()["version"]
    change = dict(
        effective_from="2026-03-01",
        expected_version=current,
        day_overtime_rate="2500",
        night_overtime_rate="3000",
        social_rate="5",
        fund_rate="0.5",
        employer_rate="10",
    )
    assert api.post(SETTINGS, change, format="json").status_code == 201
    stale = api.post(
        MONTHLY + "approve/",
        dict(month="2026-03-01", version=reviewed["id"], code="123456"),
        format="json",
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "version_conflict"
    with company_context(company_a):
        assert not PayrollApproval.objects.exists()
    again = _slip(api, "2026-03-01")
    assert again["reviewed"] is False
    assert again["inputs"]["social"] == "15000"
    assert again["inputs"]["tax"] == "1000"  # lo revisado a mano se conserva
    _approve(api, _review(api, again, tax="1000"))


def test_settings_for_a_later_month_do_not_block_approval(client_for, admin_a, company_a):
    api, _ = _setup(client_for, admin_a, company_a)
    reviewed = _review(api, _slip(api, "2026-03-01"))
    later = dict(
        effective_from="2026-05-01",
        expected_version=api.get(SETTINGS).json()["version"],
        day_overtime_rate=None,
        night_overtime_rate=None,
        social_rate="9",
        fund_rate=None,
        employer_rate=None,
    )
    assert api.post(SETTINGS, later, format="json").status_code == 201
    _approve(api, reviewed)


def _registered(api, start="2025-01-01", end=None, **extra):
    row = api.post(EMPLOYEES, dict(EMPLOYEE, **extra), format="json").json()
    change = dict(operation="register", version=row["version"], start=start, end=end)
    response = api.post(f"{EMPLOYEES}{row['employee_id']}/contract/", change, format="json")
    assert response.status_code == 200, response.data
    return response.json()


def _terminate(api, row, first_day_off):
    change = dict(
        operation="terminate", version=row["version"], start=first_day_off, reason="Dimisión"
    )
    response = api.post(f"{EMPLOYEES}{row['employee_id']}/contract/", change, format="json")
    assert response.status_code == 200, response.data


def _salary(api, month):
    assert api.post(MONTHLY + "generate/", {"month": month}, format="json").status_code == 200
    return {r["source"]["code"]: r for r in api.get(MONTHLY, {"month": month}).json()["results"]}


def test_leaving_mid_month_prorates_by_inactive_from(client_for, admin_a, company_a):
    """Baja con primer día sin trabajar el 16: se pagan 15 días; el mes siguiente no hay
    nómina. Baja el día 1: el mes anterior es completo."""
    api, _ = _setup(client_for, admin_a, company_a)
    _terminate(api, _registered(api, code="BAJA-16"), "2026-03-16")
    _terminate(api, _registered(api, code="BAJA-01"), "2026-04-01")
    march = _salary(api, "2026-03-01")
    assert march["BAJA-16"]["source"]["days"] == 15
    assert march["BAJA-16"]["inputs"]["salary"] == "150000"
    assert march["BAJA-16"]["inputs"]["social"] == "6750"
    assert march["BAJA-01"]["source"]["days"] == 30
    assert march["BAJA-01"]["inputs"]["salary"] == "300000"
    assert _salary(api, "2026-02-01")["BAJA-16"]["source"]["days"] == 30
    april = _salary(api, "2026-04-01")
    assert "BAJA-16" not in april and "BAJA-01" not in april


def test_contract_ending_mid_month_prorates_by_contract_end(client_for, admin_a, company_a):
    """El fin de contrato es el último día trabajado; febrero completo cuenta 30."""
    api, _ = _setup(client_for, admin_a, company_a)
    _registered(api, end="2026-03-20", code="FIN-20")
    _registered(api, end="2026-02-28", code="FIN-FEB")
    march = _salary(api, "2026-03-01")
    assert march["FIN-20"]["source"]["days"] == 20
    assert march["FIN-20"]["inputs"]["salary"] == "200000"
    assert "FIN-FEB" not in march
    february = _salary(api, "2026-02-01")
    assert february["FIN-FEB"]["source"]["days"] == 30
    assert february["FIN-FEB"]["inputs"]["salary"] == "300000"
    assert "FIN-20" not in _salary(api, "2026-04-01")


def test_overtime_excluded_twice_is_paid_once_in_the_third_month(client_for, admin_a, company_a):
    """Excluida en marzo y otra vez en abril (ambos aprobados): se paga en mayo y no
    vuelve a aparecer en junio."""
    api, employee = _setup(client_for, admin_a, company_a)
    hours = _incident(api, employee, "2026-03-02")
    march = _slip(api, "2026-03-01")
    revision = march["source"]["overtime"][0][0]
    _approve(api, _review(api, march, excluded_overtime=[revision]))
    april = _slip(api, "2026-04-01")
    assert [item[4] for item in april["source"]["overtime"]] == [hours]
    _approve(api, _review(api, april, excluded_overtime=[revision]))
    may = _slip(api, "2026-05-01")
    assert [item[4] for item in may["source"]["overtime"]] == [hours]
    assert may["gross"] == "305000"
    _approve(api, _review(api, may))
    assert _slip(api, "2026-06-01")["source"]["overtime"] == []


def test_next_month_calculated_before_the_exclusion_must_be_recalculated(
    client_for, admin_a, company_a
):
    """Abril calculado antes de aprobar marzo no incluye la hora excluida: no se aprueba
    hasta recalcularlo, y entonces la paga una sola vez."""
    api, employee = _setup(client_for, admin_a, company_a)
    _incident(api, employee, "2026-03-02")
    march = _slip(api, "2026-03-01")
    early_april = _review(api, _slip(api, "2026-04-01"))
    assert early_april["source"]["overtime"] == []
    revision = march["source"]["overtime"][0][0]
    _approve(api, _review(api, march, excluded_overtime=[revision]))
    stale = api.post(
        MONTHLY + "approve/",
        dict(month="2026-04-01", version=early_april["id"], code="123456"),
        format="json",
    )
    assert stale.status_code == 409
    april = _slip(api, "2026-04-01")
    assert [item[0] for item in april["source"]["overtime"]] == [revision]
    assert april["gross"] == "305000"


def test_leave_spanning_two_months_stays_on_the_second_payslip(client_for, admin_a, company_a):
    """Unas vacaciones del 25 de marzo al 5 de abril son informativas en los dos meses:
    aprobar marzo no las «paga» ni debe quitarlas del recibo de abril."""
    api, employee = _setup(client_for, admin_a, company_a)
    adjust = dict(version=0, days=20, reason="Saldo inicial")
    assert (
        api.post(f"{EMPLOYEES}{employee}/vacations/adjust/", adjust, format="json").status_code
        == 200
    )
    row = api.post(
        INC,
        dict(employee_id=employee, kind="vacation", start="2026-03-25", end="2026-04-05"),
        format="json",
    ).json()
    decision = dict(status="approved", version=row["version"], days=8)
    assert api.approver.post(
        f"{INC}{row['incident_id']}/decide/", decision, format="json"
    ).status_code == (200)
    march = _slip(api, "2026-03-01")
    assert [item[1] for item in march["source"]["incidents"]] == ["vacation"]
    _approve(api, _review(api, march))
    april = _slip(api, "2026-04-01")
    assert [item[1] for item in april["source"]["incidents"]] == ["vacation"]


def test_settings_of_one_company_do_not_apply_to_another(
    client_for, admin_a, company_a, admin_b, company_b
):
    _setup(client_for, admin_a, company_a)
    other = client_for(admin_b, company_b)
    assert other.post(EMPLOYEES, EMPLOYEE, format="json").status_code == 201
    slip = _slip(other, "2026-03-01")
    assert slip["source"]["settings"] is None
    assert set(slip["source"]["rates"].values()) == {None}
    assert slip["inputs"]["social"] == "0"
    assert slip["inputs"]["day_rate"] == "0"


def _bonus(api, employee, start, amount):
    body = dict(employee_id=employee, kind="bonus", amount=amount, start=start)
    row = api.post(INC, body, format="json").json()
    decision = dict(status="approved", version=row["version"])
    assert (
        api.approver.post(f"{INC}{row['incident_id']}/decide/", decision, format="json").status_code
        == 200
    )
    return row["incident_id"]


def test_leaver_last_payslip_settles_incidents_up_to_the_last_day(client_for, admin_a, company_a):
    """Baja a fin de mes: las incidencias del 16 al último día se pagan en su último recibo
    (decisión del usuario); a quien sigue se le pagan el mes siguiente."""
    api, staying = _setup(client_for, admin_a, company_a)
    leaver = _registered(api, code="BAJA-31")
    _incident(api, leaver["employee_id"], "2026-03-20")
    _bonus(api, leaver["employee_id"], "2026-03-25", "50000")
    _incident(api, staying, "2026-03-20")
    _terminate(api, leaver, "2026-04-01")
    march = _salary(api, "2026-03-01")
    last = march["BAJA-31"]
    assert last["source"]["day_overtime"] == "2.00"
    assert last["source"]["bonus"] == "50000"
    assert [item[2] for item in last["source"]["overtime"]] == ["2026-03-20"]
    assert march["EMP-9"]["source"]["day_overtime"] == "0"
    april = _salary(api, "2026-04-01")
    assert "BAJA-31" not in april
    assert april["EMP-9"]["source"]["day_overtime"] == "2.00"


def test_late_incident_is_paid_in_the_next_month_once(client_for, admin_a, company_a):
    """Aprobada después de cerrar su periodo: pasa al mes siguiente con su fecha real y se
    paga una sola vez. Lo anterior al primer periodo aprobado se liquidó fuera."""
    api, employee = _setup(client_for, admin_a, company_a)
    _approve(api, _review(api, _slip(api, "2026-03-01")))
    late = _incident(api, employee, "2026-03-10", hours="3")
    _incident(api, employee, "2026-02-10", hours="7")  # antes del primer periodo aprobado
    april = _slip(api, "2026-04-01")
    assert [(item[2], item[3], item[4]) for item in april["source"]["overtime"]] == [
        ("2026-03-10", "3.00", late)
    ]
    assert april["source"]["day_overtime"] == "3.00"
    _approve(api, _review(api, april))
    assert _slip(api, "2026-05-01")["source"]["overtime"] == []


def test_salary_change_mid_month_is_prorated_over_30_days(client_for, admin_a, company_a):
    """Subida desde el día 16: 15 días con cada salario (decisión del usuario)."""
    api, employee = _setup(client_for, admin_a, company_a)
    row = api.get(EMPLOYEES).json()["results"][0]
    revise = dict(
        EMPLOYEE, version=row["version"], base_salary="360000", effective_from="2026-03-16"
    )
    revise.pop("code")
    assert api.post(f"{EMPLOYEES}{employee}/revise/", revise, format="json").status_code == 200
    march = _slip(api, "2026-03-01")
    assert march["source"]["segments"] == [["300000", 15], ["360000", 15]]
    assert march["source"]["days"] == 30
    assert march["inputs"]["salary"] == "330000"
    assert march["inputs"]["social"] == "14850"
    february = _slip(api, "2026-02-01")
    assert "segments" not in february["source"]
    assert february["inputs"]["salary"] == "300000"
    april = _slip(api, "2026-04-01")
    assert "segments" not in april["source"]
    assert april["inputs"]["salary"] == "360000"


def test_salary_change_in_february_and_same_base_revision(client_for, admin_a, company_a):
    """En febrero también suman 30 días; una versión que no cambia el salario no parte el
    mes."""
    api, employee = _setup(client_for, admin_a, company_a)

    def revise(**fields):
        row = api.get(EMPLOYEES).json()["results"][0]
        body = dict(EMPLOYEE, version=row["version"], **fields)
        body.pop("code")
        assert api.post(f"{EMPLOYEES}{employee}/revise/", body, format="json").status_code == 200

    revise(position="Jefe de ventas", effective_from="2026-02-05")
    revise(base_salary="330000", effective_from="2026-02-20")
    february = _slip(api, "2026-02-01")
    assert february["source"]["segments"] == [["300000", 19], ["330000", 11]]
    assert february["inputs"]["salary"] == "311000"
