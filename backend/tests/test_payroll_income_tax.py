"""Impuesto sobre Sueldos y Salarios por tramos (D-311, Ley 1/2024, arts. 129 y 130)."""

import datetime
from decimal import Decimal

import pytest

from apps.core.models import AuditLog, Membership, Role, User
from apps.core.tenancy import company_context
from apps.payroll.income_tax import applicable_scale, monthly_tax
from apps.payroll.models import Payslip
from apps.payroll.monthly import MANUAL, proposed_tax

D = datetime.date
EMPLOYEES = "/api/payroll/employees/"
INC = "/api/payroll/incidents/"
MONTHLY = "/api/payroll/monthly/"
SETTINGS = "/api/payroll/settings/"
MONTH = "2026-03-01"
BRACKETS = applicable_scale(D(2026, 3, 1))["brackets"]


# --- Tabla de la ley -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("annual", "tax"),
    [
        (0, 0),
        (1_400_000, 0),
        (5_000_000, 360_000),  # columna «Impuesto» del art. 130.1
        (12_500_000, 1_485_000),
        (20_000_000, 2_985_000),
        (21_200_000, 3_285_000),  # control independiente de docs/normativa/nominas-ge.md
    ],
)
def test_scale_matches_the_cumulative_tax_of_the_law(annual, tax):
    yearly = monthly_tax(Decimal(annual) / 12, BRACKETS) * 12
    assert yearly.quantize(Decimal("0.01")) == tax


@pytest.mark.parametrize("edge", [116_666, 416_666, 1_041_666, 1_666_666])
def test_a_higher_salary_never_takes_home_less(edge):
    """Cada tipo grava solo su tramo: cruzar un límite no da un salto."""
    for base in range(edge - 2, edge + 4):
        step = monthly_tax(base + 1, BRACKETS) - monthly_tax(base, BRACKETS)
        assert 0 <= step <= Decimal("0.25")


def test_scale_starts_in_2025():
    assert applicable_scale(D(2024, 12, 1)) is None
    assert applicable_scale(D(2025, 1, 1))["law"] == "1/2024"


def _source(**extra):
    return {
        "day_overtime": "0",
        "night_overtime": "0",
        "bonus": "0",
        "deduction": "0",
        "tax_scale": applicable_scale(D(2026, 3, 1)),
        **extra,
    }


def _inputs(**extra):
    return {"salary": "300000", "social": "13500", "fund": "1500", **extra}


@pytest.mark.parametrize(
    ("source", "inputs", "tax"),
    [
        # (285.000 × 12 − 1.400.000) × 10 % ÷ 12 = 16.833,33
        ({}, {}, 16_833),
        ({}, {"salary": "431670"}, 30_001),  # 30.000,50: la mitad sube
        ({}, {"exempt": "25000"}, 16_833),  # lo exento no entra
        ({}, {"extra": "25000"}, 19_333),  # lo sujeto, sí
        ({"bonus": "25000"}, {}, 19_333),
        ({}, {"absence_cost": "30000"}, 13_833),  # lo no cobrado no tributa
        ({"deduction": "30000"}, {"other": "30000"}, 16_833),  # las deudas no la reducen
        ({}, {"absence_cost": "400000"}, 0),  # nunca negativa
    ],
)
def test_tax_base(source, inputs, tax):
    assert proposed_tax(_source(**source), _inputs(**inputs)) == tax


def test_without_scale_nothing_is_proposed():
    source = _source()
    del source["tax_scale"]
    assert proposed_tax(source, _inputs()) is None


# --- Recibo ----------------------------------------------------------------------------


@pytest.fixture
def api(client_for, admin_a, company_a, any_code):
    client = client_for(admin_a, company_a)
    employee = dict(
        name="Persona Ficticia",
        code="EMP-9",
        department="Ventas",
        position="Analista",
        schedule="day",
        base_salary="300000",
        effective_from="2024-01-01",
    )
    client.employee = client.post(EMPLOYEES, employee, format="json").json()["employee_id"]
    settings = dict(
        effective_from="2024-01-01",
        expected_version=0,
        day_overtime_rate="10000",
        night_overtime_rate=None,
        social_rate="4.5",
        fund_rate="0.5",
        employer_rate="22.5",
    )
    assert client.post(SETTINGS, settings, format="json").status_code == 201
    second = User.objects.create_user("aprobador@example.com", "x")
    Membership.objects.create(user=second, company=company_a, role=Role.ADMIN)
    client.approver = client_for(second, company_a)
    return client


def _slip(api, month=MONTH):
    assert api.post(MONTHLY + "generate/", {"month": month}, format="json").status_code == 200
    return api.get(MONTHLY, {"month": month}).json()["results"][0]


def _post_review(api, slip, **extra):
    body = {**dict.fromkeys(MANUAL, "0"), "method": "cash", **extra}
    return api.post(f"{MONTHLY}{slip['id']}/review/", body, format="json")


def _review(api, slip, **extra):
    response = _post_review(api, slip, **extra)
    assert response.status_code == 200, response.data
    return response.json()


def _approve(api, row):
    body = dict(month=row["month"], version=row["id"], code="123456")
    return api.approver.post(MONTHLY + "approve/", body, format="json")


def _raise_salary(api, amount):
    """Cambio de salario en la ficha: obliga a recalcular el mes."""
    history = api.get(f"{EMPLOYEES}{api.employee}/history/").json()["results"][0]
    body = dict(
        version=history["version"],
        name=history["name"],
        department=history["department"],
        position=history["position"],
        schedule=history["schedule"],
        base_salary=amount,
        effective_from=MONTH,
    )
    response = api.post(f"{EMPLOYEES}{api.employee}/revise/", body, format="json")
    assert response.status_code in (200, 201), response.data


def test_tax_is_proposed_and_follows_the_review(api):
    slip = _slip(api)
    assert slip["inputs"]["tax"] == "16833"
    assert slip["net"] == "268167"
    # Caso práctico: 25.000 de transporte exento y, después, sujeto a impuesto.
    exempt = _review(api, slip, exempt="25000")
    assert (exempt["inputs"]["tax"], exempt["net"]) == ("16833", "293167")
    taxed = _review(api, exempt, extra="25000")
    assert (taxed["inputs"]["tax"], taxed["net"]) == ("19333", "290667")
    assert "tax_manual" not in taxed["inputs"]
    assert _approve(api, taxed).status_code == 204


def test_excluding_overtime_lowers_the_tax(api):
    body = dict(employee_id=api.employee, kind="day_overtime", hours="2", start="2026-03-02")
    row = api.post(INC, body, format="json").json()
    decision = dict(status="approved", version=row["version"])
    path = f"{INC}{row['incident_id']}/decide/"
    assert api.approver.post(path, decision, format="json").status_code == 200
    slip = _slip(api)
    assert slip["inputs"]["tax"] == "18833"  # 2 h × 10.000 al 10 %
    revision = slip["source"]["overtime"][0][0]
    reviewed = _review(api, slip, excluded_overtime=[revision])
    assert reviewed["inputs"]["tax"] == "16833"


def test_manual_correction_is_marked_audited_and_reversible(api, company_a):
    corrected = _review(api, _slip(api), tax="30000")
    assert corrected["inputs"]["tax"] == "30000"
    assert corrected["inputs"]["tax_manual"] is True
    assert corrected["net"] == "255000"
    with company_context(company_a):
        log = AuditLog.objects.filter(object_id=str(corrected["id"])).latest("id")
    assert log.changes["tax"] == ["16833", "30000"]
    assert log.changes["tax_manual"][1] in (True, "True")
    back = _review(api, corrected)
    assert back["inputs"]["tax"] == "16833"
    assert "tax_manual" not in back["inputs"]


def test_typing_the_calculated_amount_is_not_a_correction(api):
    assert "tax_manual" not in _review(api, _slip(api), tax="16833")["inputs"]


def test_recalculating_updates_the_tax_but_keeps_a_correction(api):
    _review(api, _slip(api))
    _raise_salary(api, "400000")
    automatic = _slip(api)
    assert automatic["inputs"]["tax"] == "26333"  # (380.000 × 12 − 1.400.000) × 10 % ÷ 12
    _review(api, automatic, tax="40000")
    _raise_salary(api, "500000")
    kept = _slip(api)
    assert kept["reviewed"] is False
    assert (kept["inputs"]["tax"], kept["inputs"]["tax_manual"]) == ("40000", True)


def test_a_correction_to_zero_is_announced(api):
    assert _slip(api)["manual_by"] is None
    row = api.get(MONTHLY, {"month": MONTH}).json()["results"][0]
    _review(api, row)
    row = api.get(MONTHLY, {"month": MONTH}).json()["results"][0]
    assert row["manual_by"] is None  # el impuesto calculado no es un importe manual
    _review(api, row, tax="0")
    row = api.get(MONTHLY, {"month": MONTH}).json()["results"][0]
    assert row["manual_by"]["author"]


def test_before_2025_the_tax_is_typed(api):
    slip = _slip(api, "2024-06-01")
    assert "tax_scale" not in slip["source"]
    missing = _post_review(api, slip)
    assert missing.status_code == 400 and "tax" in missing.json()
    reviewed = _review(api, slip, tax="5000")
    assert reviewed["inputs"]["tax"] == "5000"
    assert "tax_manual" not in reviewed["inputs"]


@pytest.mark.parametrize(("typed", "tax", "manual"), [("9000", "9000", True), ("0", "16833", None)])
def test_a_slip_from_before_the_scale_must_be_recalculated(api, company_a, typed, tax, manual):
    """Un borrador guardado antes de D-311 no se puede aprobar sin recalcular. Lo que alguien
    escribió se conserva; un impuesto a cero pasa a ser el calculado."""
    _slip(api)
    with company_context(company_a):
        old = Payslip.objects.latest("id")
        source = {k: v for k, v in old.source.items() if k != "tax_scale"}
        inputs = {**old.inputs, "tax": typed, "method": "cash", **dict.fromkeys(MANUAL, "0")}
        deductions = Decimal(15000) + Decimal(typed)
        slip = Payslip.objects.create(
            company=company_a,
            employee_id=old.employee_id,
            month=old.month,
            source=source,
            inputs=inputs,
            reviewed=True,
            created_by=old.created_by,
            gross=300000,
            deductions=deductions,
            net=300000 - deductions,
        )
    stale = _approve(api, {"month": MONTH, "id": slip.pk})
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    again = _slip(api)
    assert again["reviewed"] is False
    assert again["inputs"]["tax"] == tax
    assert again["inputs"].get("tax_manual") is manual


@pytest.mark.parametrize("extra", [{"tax_manual": True}, {"tax": "-1"}, {"tax": "10.5"}])
def test_invalid_tax_is_rejected(api, extra):
    assert _post_review(api, _slip(api), **extra).status_code == 400
