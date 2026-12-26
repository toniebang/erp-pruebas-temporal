"""Aprobar un mes de nóminas pide el código de la verificación en dos pasos (D-299)."""

from datetime import date
from decimal import Decimal

import pytest

from apps.core import two_factor
from apps.core.models import TwoFactor
from apps.core.tenancy import company_context
from apps.payroll import monthly, services
from apps.payroll.models import PayrollApproval

from .conftest import enable_two_factor

pytestmark = pytest.mark.django_db
MONTH = date(2026, 3, 1)
MONTHLY = "/api/payroll/monthly/"


@pytest.fixture
def clock(monkeypatch):
    """La hora parada: el código no cambia a mitad de la prueba."""
    now = two_factor.timezone.now()
    monkeypatch.setattr(two_factor, "_now", lambda: now)


@pytest.fixture
def reviewed(second_admin_a, company_a):
    """Mes revisado por otra persona y sin aprobar."""
    author = second_admin_a
    with company_context(company_a):
        services.create_employee(
            author,
            "EMP-1",
            name="Persona Ficticia",
            position="Analista",
            department="Ventas",
            schedule="day",
            base_salary=Decimal("300000"),
            effective_from=date(2025, 1, 1),
        )
        monthly.generate(author, MONTH)
        return monthly.review(
            author,
            monthly.latest(MONTH).get().pk,
            {"method": "cash", **dict.fromkeys(monthly.MANUAL, "0")},
        )


@pytest.fixture
def secret(admin_a, company_a, clock):
    return enable_two_factor(admin_a, company_a)


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def _code(secret):
    return two_factor.totp(secret, two_factor.current_step())


def _bad(secret):
    step = two_factor.current_step()
    valid = {two_factor.totp(secret, step + n) for n in (-1, 0, 1)}
    return next(c for c in ("000000", "111111", "222222", "333333") if c not in valid)


def _approve(api, row, code, **extra):
    body = {"month": "2026-03-01", "version": row.pk, "code": code, **extra}
    return api.post(MONTHLY + "approve/", body, format="json")


def _approved(company):
    with company_context(company):
        return PayrollApproval.objects.count()


def test_approving_needs_a_valid_code(api, reviewed, secret, company_a):
    without = {"month": "2026-03-01", "version": reviewed.pk}
    assert "code" in api.post(MONTHLY + "approve/", without, format="json").json()
    wrong = _approve(api, reviewed, _bad(secret))
    assert (wrong.status_code, wrong.json()["code"]) == (400, "invalid_code")
    assert TwoFactor.objects.get().failures == 1  # el fallo queda contado
    assert _approved(company_a) == 0
    code = _code(secret)
    # Rechazada por otro motivo: el código sigue sirviendo.
    assert _approve(api, reviewed, code, version=reviewed.pk + 1).status_code == 409
    assert _approve(api, reviewed, code).status_code == 204
    assert _approved(company_a) == 1


def test_approving_wrong_codes_lock(api, reviewed, secret, company_a):
    for _ in range(two_factor.MAX_FAILURES):
        assert _approve(api, reviewed, _bad(secret)).status_code == 400
    assert _approve(api, reviewed, _code(secret)).status_code == 429
    assert _approved(company_a) == 0


def test_without_two_factor_nobody_approves(api, reviewed, company_a):
    response = _approve(api, reviewed, "123456")
    assert (response.status_code, response.json()["code"]) == (400, "two_factor_not_enabled")
    assert _approved(company_a) == 0


def test_a_code_from_another_admin_or_company_is_not_valid(
    api, reviewed, secret, second_admin_a, admin_b, company_a, company_b
):
    for user, company in ((second_admin_a, company_a), (admin_b, company_b)):
        other = enable_two_factor(user, company)
        assert _approve(api, reviewed, _code(other)).json()["code"] == "invalid_code"
    assert _approved(company_a) == 0


def test_a_recovery_code_approves(api, reviewed, secret, company_a):
    [code, *_] = two_factor._new_recovery_codes(TwoFactor.objects.get())
    assert _approve(api, reviewed, code).status_code == 204
    assert _approved(company_a) == 1
