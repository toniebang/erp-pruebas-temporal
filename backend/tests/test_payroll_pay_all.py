"""«Pagar a todos»: paga de una vez el saldo de todas las nóminas pendientes del mes."""

from datetime import date
from decimal import Decimal

import pytest

from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.payroll import monthly, review_notices, services
from apps.payroll.models import PayrollApproval, SalaryPayment

pytestmark = pytest.mark.django_db
MONTH = date(2026, 3, 1)
MONTHLY = "/api/payroll/monthly/"
QUERY = {"month": "2026-03-01"}
METHODS = {"EMP-1": "cash", "EMP-2": "transfer", "EMP-3": "transfer"}


@pytest.fixture
def slips(untaxed, admin_a, company_a):
    """Tres recibos aprobados y sin pagar, por código."""
    with company_context(company_a):
        for code in METHODS:
            services.create_employee(
                admin_a,
                code,
                name=f"Persona {code}",
                position="Analista",
                department="Ventas",
                schedule="day",
                base_salary=Decimal("300000"),
                effective_from=date(2025, 1, 1),
            )
        monthly.generate(admin_a, MONTH)
        rows = {}
        for row in monthly.latest(MONTH):
            code = row.source["code"]
            inputs = {"method": METHODS[code], **dict.fromkeys(monthly.MANUAL, "0")}
            rows[code] = monthly.review(admin_a, row.pk, inputs)
        version = monthly.version(MONTH)
        PayrollApproval.objects.create(month=MONTH, version=version, created_by=admin_a)
        return rows


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def _seen(api):
    return api.get(MONTHLY + "pending/", QUERY).json().get("fingerprint", "0" * 64)


def _all(api, count, total, key="a", **extra):
    body = dict(
        QUERY,
        date="2026-03-31",
        references={"cash": "CAJA-1", "transfer": "TR-1"},
        request_key=key * 32,
        count=count,
        total=str(total),
        fingerprint=extra.pop("fingerprint", None) or _seen(api),
    )
    return api.post(MONTHLY + "pay-all/", {**body, **extra}, format="json")


def _pay_one(api, row, amount, key="f"):
    body = dict(
        QUERY,
        date="2026-03-20",
        method=row.inputs["method"],
        reference="UNO",
        request_key=key * 32,
        lines=[dict(id=row.pk, version=0, amount=str(amount))],
    )
    assert api.post(MONTHLY + "pay/", body, format="json").status_code == 200


def _count(company):
    with company_context(company):
        return SalaryPayment.objects.count()


def test_pays_only_what_is_still_pending(api, slips, company_a):
    net = slips["EMP-1"].net
    _pay_one(api, slips["EMP-1"], net)  # pagada: no se toca
    _pay_one(api, slips["EMP-2"], 1000, key="e")  # a medias: se paga el resto
    seen = api.get(MONTHLY + "pending/", QUERY).json()
    assert [(r["code"], r["method"], r["due"]) for r in seen["results"]] == [
        ("EMP-2", "transfer", str(net - 1000)),
        ("EMP-3", "transfer", str(net)),
    ]
    assert (seen["count"], seen["total"]) == (2, str(net * 2 - 1000))
    references = {"transfer": "TR-1"}
    assert _all(api, 2, seen["total"], references=references).json() == {"count": 2}
    status = api.get(MONTHLY, QUERY).json()
    assert status["paid"] == status["totals"]["net"] == str(net * 3)
    empty = api.get(MONTHLY + "pending/", QUERY).json()
    assert (empty["count"], empty["total"], empty["results"]) == (0, "0", [])
    # El reintento de la misma operación no paga otra vez.
    assert _all(api, 2, seen["total"], references=references).json() == {"count": 2}
    assert _count(company_a) == 4


def test_each_method_keeps_its_reference_and_is_audited(api, slips, company_a):
    total = sum(row.net for row in slips.values())
    assert _all(api, 3, total).status_code == 200
    with company_context(company_a):
        paid = SalaryPayment.objects.select_related("payslip")
        assert {(p.payslip.source["code"], p.reference) for p in paid} == {
            ("EMP-1", "CAJA-1"),
            ("EMP-2", "TR-1"),
            ("EMP-3", "TR-1"),
        }
        log = AuditLog.objects.filter(changes__has_key="salary_payments").get()
        assert sorted(log.changes["salary_payments"]) == sorted(p.pk for p in paid)


def test_rejects_what_was_not_seen_or_is_incomplete(api, slips, company_a):
    total = sum(row.net for row in slips.values())
    assert _all(api, 2, total).status_code == 409
    assert _all(api, 3, total - 1).status_code == 409
    for references in ({}, {"cash": "X"}, {"cash": " ", "transfer": "Y"}):
        assert _all(api, 3, total, references=references).status_code == 400
    assert _all(api, 3, total, date="2026-02-28").status_code == 400
    assert _all(api, 3, total, date="2099-01-01").status_code == 400
    assert _count(company_a) == 0
    # La fecha no puede ser anterior a un pago vigente ni repetirse su referencia.
    _pay_one(api, slips["EMP-1"], 1000)
    rest = total - 1000
    assert _all(api, 3, rest, date="2026-03-10").status_code == 400
    repeated = {"cash": "uno", "transfer": "TR-1"}
    assert _all(api, 3, rest, references=repeated).status_code == 400
    assert _count(company_a) == 1
    assert _all(api, 3, rest).status_code == 200


def test_same_count_and_total_with_another_person_is_rejected(api, slips, company_a):
    net = slips["EMP-1"].net
    _pay_one(api, slips["EMP-2"], net)
    _pay_one(api, slips["EMP-3"], net, key="e")
    seen = _seen(api)  # solo EMP-1
    # Mientras tanto, otro administrador paga a EMP-1 y revierte el pago de EMP-2.
    _pay_one(api, slips["EMP-1"], net, key="d")
    with company_context(company_a):
        paid = SalaryPayment.objects.get(payslip=slips["EMP-2"])
    url = f"{MONTHLY}{paid.pk}/reverse/"
    assert api.post(url, {"reason": "Error"}, format="json").status_code == 201
    references = {"transfer": "TR-1"}
    assert _all(api, 1, net, references=references, fingerprint=seen).status_code == 409
    assert _count(company_a) == 3
    assert _all(api, 1, net, references=references).status_code == 200


def test_an_account_changed_after_looking_is_rejected(api, slips, company_a, monkeypatch):
    total = sum(row.net for row in slips.values())
    seen = _seen(api)

    def changed(rows):
        rows = list(rows)
        for row in rows:
            row.changes = [{"field": "account", "before": "A", "after": "B"}]
        return rows

    monkeypatch.setattr(review_notices, "attach_approved", changed)
    assert _all(api, 3, total, fingerprint=seen).status_code == 409
    results = api.get(MONTHLY + "pending/", QUERY).json()["results"]
    assert {r["code"]: bool(r["changes"]) for r in results} == {
        "EMP-1": False,  # en efectivo: su cuenta no viaja
        "EMP-2": True,
        "EMP-3": True,
    }
    assert _count(company_a) == 0


def test_a_reused_request_key_with_other_data_is_rejected(api, slips, company_a):
    total = sum(row.net for row in slips.values())
    assert _all(api, 3, total).status_code == 200
    assert _all(api, 3, total, date="2026-03-30").status_code == 400
    assert _all(api, 3, total, key="b").status_code == 409  # ya no queda nada
    assert _count(company_a) == 3


def test_only_admins_of_the_company(slips, client_for, make_user, admin_b, company_a, company_b):
    user = make_user("hr@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.HR, can_manage_payroll=True)
    total = sum(row.net for row in slips.values())
    for client, status in (
        (client_for(user, company_a), 403),
        (client_for(admin_b, company_b), 404),
    ):
        assert client.get(MONTHLY + "pending/", QUERY).status_code == status
        assert _all(client, 3, total).status_code == status
    assert _count(company_a) == 0
