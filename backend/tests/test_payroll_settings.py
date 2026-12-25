"""Ajustes de nómina con vigencia mensual (D-232)."""

import datetime

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.models import AuditAction, AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.payroll.models import PayrollApproval, PayrollSettings
from apps.payroll.rates import applicable

pytestmark = pytest.mark.django_db
URL = "/api/payroll/settings/"
VALUES = dict(
    day_overtime_rate="2500",
    night_overtime_rate="3000",
    social_rate="4.5",
    fund_rate="0.5",
    employer_rate=None,
)


def _data(**extra):
    return {"effective_from": "2026-01-01", "expected_version": 0, **VALUES, **extra}


def _member(make_user, company, role, email, **extra):
    user = make_user(email)
    Membership.objects.create(user=user, company=company, role=role, **extra)
    return user


def test_empty_settings_return_suggested_values(client_for, admin_a, company_a):
    body = client_for(admin_a, company_a).get(URL).json()
    assert body["current"] is None
    assert body["version"] == 0
    assert body["history"] == []
    assert body["last_approved_month"] is None
    assert body["suggested"] == {
        "day_overtime_rate": None,
        "night_overtime_rate": None,
        "social_rate": "4.5",
        "fund_rate": "0.5",
        "employer_rate": None,
    }


def test_admin_creates_versions_applied_by_month(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    first = api.post(URL, _data(), format="json")
    assert first.status_code == 201, first.data
    assert first.json()["day_overtime_rate"] == "2500"
    assert first.json()["social_rate"] == "4.500"
    assert first.json()["employer_rate"] is None
    second = api.post(
        URL,
        _data(effective_from="2026-06-01", expected_version=first.json()["id"], social_rate="5"),
        format="json",
    )
    assert second.status_code == 201, second.data
    assert api.get(URL, {"month": "2025-12-01"}).json()["current"] is None
    assert api.get(URL, {"month": "2026-05-01"}).json()["current"]["social_rate"] == "4.500"
    june = api.get(URL, {"month": "2026-07-01"}).json()
    assert june["current"]["social_rate"] == "5.000"
    assert [row["effective_from"] for row in june["history"]] == ["2026-06-01", "2026-01-01"]
    with company_context(company_a):
        log = AuditLog.objects.get(
            object_type="payroll.PayrollSettings",
            object_id=str(second.json()["id"]),
            action=AuditAction.CREATE,
        )
        assert log.changes["social_rate"] == ["4.500", "5.000"]
        assert log.changes["effective_from"] == "2026-06-01"


def test_same_month_correction_uses_the_latest_version(admin_a, company_a, client_for):
    api = client_for(admin_a, company_a)
    first = api.post(URL, _data(), format="json").json()
    api.post(URL, _data(expected_version=first["id"], day_overtime_rate="2600"), format="json")
    with company_context(company_a):
        assert applicable(datetime.date(2026, 2, 1)).day_overtime_rate == 2600


def test_stale_version_is_a_conflict(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    assert api.post(URL, _data(), format="json").status_code == 201
    conflict = api.post(URL, _data(), format="json")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "version_conflict"


def test_approved_months_cannot_change(client_for, admin_a, company_a):
    with company_context(company_a):
        PayrollApproval.objects.create(
            month=datetime.date(2026, 3, 1), version=1, created_by=admin_a
        )
    api = client_for(admin_a, company_a)
    for month in ("2026-01-01", "2026-03-01"):
        refused = api.post(URL, _data(effective_from=month), format="json")
        assert refused.status_code == 400
        assert refused.json()["code"] == "month_approved"
    assert api.post(URL, _data(effective_from="2026-04-01"), format="json").status_code == 201
    assert api.get(URL).json()["last_approved_month"] == "2026-03-01"


@pytest.mark.parametrize(
    "extra",
    [
        {"effective_from": "2026-01-15"},
        {"social_rate": "100.5"},
        {"fund_rate": "-1"},
        {"day_overtime_rate": "-10"},
        {"day_overtime_rate": "2500.5"},
        {"social_rate": "4.5555"},
        {"unknown": "1"},
    ],
)
def test_validation(client_for, admin_a, company_a, extra):
    response = client_for(admin_a, company_a).post(URL, _data(**extra), format="json")
    assert response.status_code == 400, extra
    with company_context(company_a):
        assert not PayrollSettings.objects.exists()


def test_bad_month_query(client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    assert api.get(URL, {"month": "2026-01-10"}).status_code == 400
    assert api.get(URL, {"other": "1"}).status_code == 400


def test_roles(make_user, client_for, company_a, admin_a):
    hr = client_for(_member(make_user, company_a, Role.HR, "hr@example.com"), company_a)
    delegated = client_for(
        _member(
            make_user,
            company_a,
            Role.ACCOUNTANT,
            "delegated@example.com",
            can_manage_payroll=True,
        ),
        company_a,
    )
    for reader in (hr, delegated):
        assert reader.get(URL).status_code == 200
        assert reader.post(URL, _data(), format="json").status_code == 403
    for role in (Role.ACCOUNTANT, Role.VIEWER):
        other = client_for(_member(make_user, company_a, role, f"{role}@example.com"), company_a)
        assert other.get(URL).status_code == 403
        assert other.post(URL, _data(), format="json").status_code == 403
    with company_context(company_a):
        assert not PayrollSettings.objects.exists()


def test_companies_are_isolated(client_for, admin_a, admin_b, company_a, company_b):
    assert client_for(admin_a, company_a).post(URL, _data(), format="json").status_code == 201
    other = client_for(admin_b, company_b).get(URL).json()
    assert other["current"] is None
    assert other["history"] == []
    assert other["version"] == 0


def test_versions_are_append_only(client_for, admin_a, company_a):
    row = client_for(admin_a, company_a).post(URL, _data(), format="json").json()
    with company_context(company_a):
        for sql in (
            "UPDATE payroll_payrollsettings SET social_rate = 9 WHERE id = %s",
            "DELETE FROM payroll_payrollsettings WHERE id = %s",
        ):
            with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, [row["id"]])
        assert PayrollSettings.objects.get(pk=row["id"]).social_rate == 4.5
