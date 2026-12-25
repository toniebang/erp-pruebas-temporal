"""Dos administradores revierten el mismo pago con conexiones PostgreSQL independientes."""

from datetime import date
from threading import Barrier
from uuid import uuid4

from django.db import connection

from apps.core.exceptions import ConflictError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.payroll.models import Employee, PayrollApproval, Payslip, SalaryPayment
from apps.payroll.payments import balances, reverse_payment

from .accounting.test_concurrency import TIMEOUT, _in_thread, _join


def test_two_admins_reverse_once(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit() and connection.settings_dict["NAME"].startswith("test_")
        tag = uuid4().hex[:12]
        company = Company.all_objects.create(name=f"Payroll {tag}", subdomain=f"pay-{tag}")
        admins = [User.objects.create_user(f"{tag}-{i}@example.com") for i in range(2)]
        for admin in admins:
            Membership.objects.create(user=admin, company=company, role=Role.ADMIN)
        month = date(2026, 6, 1)
        with company_context(company):
            employee = Employee.objects.create(code="TEST")
            slip = Payslip.objects.create(
                employee=employee,
                month=month,
                source={"name": "Test"},
                inputs={"method": "cash"},
                net=100,
                gross=100,
                deductions=0,
                created_by=admins[0],
                reviewed=True,
            )
            PayrollApproval.objects.create(month=month, version=slip.pk, created_by=admins[0])
            payment = SalaryPayment.objects.create(
                payslip=slip,
                amount=100,
                date=month,
                reference="test",
                request_key=uuid4().hex,
                created_by=admins[0],
                author=admins[0].email,
            )
        ready = Barrier(2, timeout=TIMEOUT)

        def run(user):
            with company_context(company):
                ready.wait()
                try:
                    reverse_payment(user, payment.pk, "Duplicado")
                except ConflictError as exc:
                    return exc.code
                return "ok"

        first, a = _in_thread(lambda: run(admins[0]))
        second, b = _in_thread(lambda: run(admins[1]))
        _join(first, second)
        assert "error" not in a and "error" not in b, (a, b)
        assert sorted([a["value"], b["value"]]) == ["ok", "payment_reversed"]
        with company_context(company):
            assert balances(month).get(pk=slip.pk).paid == 0
