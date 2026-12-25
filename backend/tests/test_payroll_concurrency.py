"""Revisión del cuestionario (D-238): con conexiones PostgreSQL independientes,
- dos revisiones del mismo recibo no dejan dos versiones vigentes del mismo empleado y mes;
- dos pagos simultáneos no superan el neto pendiente."""

from datetime import date
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from django.db import connection
from rest_framework.exceptions import ValidationError

from apps.core.exceptions import ConflictError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.payroll import monthly, payments, services
from apps.payroll.models import PayrollApproval, Payslip, SalaryPayment

from .accounting.test_concurrency import TIMEOUT, _in_thread, _join

MONTH = date(2026, 3, 1)


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    """Con la marca django_db pytest-django crea la base de pruebas aunque el módulo se
    ejecute solo (las demás pruebas confirman datos con conexiones propias)."""
    assert connection.settings_dict["NAME"].startswith("test_")


def _scene(tag):
    company = Company.all_objects.create(name=f"Payroll {tag}", subdomain=f"pc-{tag}")
    admins = [User.objects.create_user(f"{tag}-{i}@example.com") for i in range(2)]
    for admin in admins:
        Membership.objects.create(user=admin, company=company, role=Role.ADMIN)
    with company_context(company):
        services.create_employee(
            admins[0],
            "EMP-1",
            name="Persona Ficticia",
            position="Analista",
            department="Ventas",
            schedule="day",
            base_salary=Decimal("300000"),
            effective_from=date(2025, 1, 1),
        )
        monthly.generate(admins[0], MONTH)
        slip = monthly.latest(MONTH).get()
    return company, admins, slip


def _review_inputs():
    return {"method": "cash", **dict.fromkeys(monthly.MANUAL, "0")}


def _race(company, admins, action):
    ready = Barrier(2, timeout=TIMEOUT)

    def run(user, index):
        with company_context(company):
            ready.wait()
            try:
                action(user, index)
            except (ConflictError, ValidationError) as exc:
                return type(exc).__name__
            return "ok"

    first, a = _in_thread(lambda: run(admins[0], 0))
    second, b = _in_thread(lambda: run(admins[1], 1))
    _join(first, second)
    assert "error" not in a and "error" not in b, (a, b)
    return sorted([a["value"], b["value"]])


def test_two_reviews_of_the_same_payslip_leave_one_current(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit() and connection.settings_dict["NAME"].startswith("test_")
        company, admins, slip = _scene(uuid4().hex[:12])

        outcome = _race(
            company, admins, lambda user, _: monthly.review(user, slip.pk, _review_inputs())
        )

        assert outcome == ["ConflictError", "ok"]
        with company_context(company):
            versions = Payslip.objects.filter(month=MONTH).count()
            assert versions == 2  # el cálculo y una sola revisión
            current = monthly.latest(MONTH)
            assert current.count() == 1 and current.get().reviewed


def test_two_simultaneous_payments_never_exceed_the_net(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit() and connection.settings_dict["NAME"].startswith("test_")
        company, admins, slip = _scene(uuid4().hex[:12])
        with company_context(company):
            reviewed = monthly.review(admins[0], slip.pk, _review_inputs())
            PayrollApproval.objects.create(month=MONTH, version=reviewed.pk, created_by=admins[0])
        net = reviewed.net
        assert net > 0

        def pay(user, index):
            payments.register(
                user,
                MONTH,
                MONTH,
                "cash",
                f"REF-{index}",
                uuid4().hex,
                [{"id": reviewed.pk, "version": 0, "amount": net}],
            )

        outcome = _race(company, admins, pay)

        assert outcome[1] == "ok" and outcome[0] in ("ConflictError", "ValidationError")
        with company_context(company):
            assert SalaryPayment.objects.filter(payslip=reviewed).count() == 1
            assert payments.balances(MONTH).get(pk=reviewed.pk).paid == net
