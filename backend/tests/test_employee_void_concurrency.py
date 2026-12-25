"""Anular un empleado mientras otra conexión le añade historial (D-237).

Cada hilo usa su propia conexión PostgreSQL y confirma sus datos, como en producción. La
invariante es la misma en todos los casos: un empleado anulado no tiene historial."""

import threading
from datetime import date
from threading import Barrier
from unittest import mock
from uuid import uuid4

from django.db import connection
from django.http import Http404

from apps.core.exceptions import DomainError
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context
from apps.payroll import monthly
from apps.payroll.advances import grant
from apps.payroll.models import Advance, EmployeeVoid, Payslip
from apps.payroll.services import create_employee, void_employee

from .accounting.test_concurrency import TIMEOUT, _in_thread, _join


def _company(prefix):
    tag = uuid4().hex[:12]
    company = Company.all_objects.create(name=f"{prefix} {tag}", subdomain=f"{prefix}-{tag}")
    admins = [User.objects.create_user(f"{prefix}-{tag}-{i}@example.com") for i in range(2)]
    for admin in admins:
        Membership.objects.create(user=admin, company=company, role=Role.ADMIN)
    with company_context(company):
        row = create_employee(
            admins[0],
            "TEST",
            name="Persona Ficticia",
            department="Ventas",
            position="Analista",
            schedule="day",
            base_salary=300000,
            effective_from=date(2025, 1, 1),
        )
    return company, admins, row


def test_void_and_advance_at_the_same_time_never_both_succeed(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit() and connection.settings_dict["NAME"].startswith("test_")
        company, admins, row = _company("void-adv")
        ready = Barrier(2, timeout=TIMEOUT)

        def void():
            with company_context(company):
                ready.wait()
                try:
                    void_employee(admins[0], row.employee_id, row.pk, "Alta duplicada")
                except DomainError as exc:
                    return exc.code
                return "ok"

        def advance():
            with company_context(company):
                ready.wait()
                try:
                    grant(
                        admins[1],
                        row.employee_id,
                        uuid4().hex,
                        date=date(2026, 3, 2),
                        amount=50000,
                        note="",
                    )
                except Http404:
                    return "not_found"
                return "ok"

        first, a = _in_thread(void)
        second, b = _in_thread(advance)
        _join(first, second)
        assert "error" not in a and "error" not in b, (a, b)
        assert sorted([a["value"], b["value"]]) in (
            ["employee_has_history", "ok"],
            ["not_found", "ok"],
        ), (a, b)
        with company_context(company):
            voided = EmployeeVoid.objects.filter(employee_id=row.employee_id).exists()
            advanced = Advance.objects.filter(employee_id=row.employee_id).exists()
            assert voided != advanced


def test_void_while_the_month_is_being_generated_leaves_no_payslip(
    django_db_setup, django_db_blocker
):
    """Calcular el mes lee la plantilla y después crea los recibos. Si la anulación se
    confirma entre ambos pasos, el empleado anulado no debe quedar con nómina."""
    with django_db_blocker.unblock():
        assert connection.get_autocommit() and connection.settings_dict["NAME"].startswith("test_")
        company, admins, row = _company("void-gen")
        month = date(2026, 3, 1)
        read = threading.Event()
        voided = threading.Event()
        original = monthly.sources

        def slow_sources(*args, **kwargs):
            data = original(*args, **kwargs)
            read.set()
            # La anulación debe esperar a que el cálculo confirme; si no, sigue tras un margen.
            voided.wait(timeout=5)
            return data

        def generate():
            with company_context(company):
                return monthly.generate(admins[0], month)

        def void():
            assert read.wait(timeout=TIMEOUT)
            with company_context(company):
                try:
                    void_employee(admins[1], row.employee_id, row.pk, "Alta duplicada")
                except (DomainError, Http404) as exc:
                    return type(exc).__name__
                finally:
                    voided.set()
                return "ok"

        with mock.patch.object(monthly, "sources", slow_sources):
            first, a = _in_thread(generate)
            second, b = _in_thread(void)
            _join(first, second)
        assert "error" not in a and "error" not in b, (a, b)
        with company_context(company):
            is_void = EmployeeVoid.objects.filter(employee_id=row.employee_id).exists()
            has_slip = Payslip.objects.filter(employee_id=row.employee_id).exists()
        assert not (is_void and has_slip), "Empleado anulado con nómina del mes"
