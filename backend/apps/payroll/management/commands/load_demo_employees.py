"""Carga reproducible de personal ficticio. No se ejecuta al migrar."""

from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.core.models import Company, Role, User
from apps.core.permissions import require_company_role
from apps.core.tenancy import company_context
from apps.payroll.models import Employee
from apps.payroll.services import create_employee

NAMES = (
    "Alba Nchama",
    "Lucas Esono",
    "Elisa Mba",
    "Joel Abeso",
    "Clara Obiang",
    "Mateo Ndong",
    "Nuria Asumu",
    "Diego Nsue",
    "Inés Ela",
    "Simón Biyogo",
    "Sofía Evuna",
    "Martín Owono",
    "Irene Bindang",
    "Pablo Nguema",
    "Vera Miko",
    "Adrián Edú",
    "Teresa Oná",
    "Iván Mangue",
    "Lidia Osa",
    "Gabriel Eboa",
    "Rosa Mba",
    "David Nchama",
    "Olivia Esono",
    "Hugo Abaha",
    "Alma Obono",
    "Mario Eyang",
    "Gloria Mokuy",
    "Óscar Ondo",
    "Nadia Mbá",
    "Samuel Esono",
    "Noelia Ndong",
    "Alan Nsue",
    "Carmen Biyogo",
    "Daniela Miko",
    "Raúl Evuna",
    "Paula Abeso",
    "Rubén Ela",
    "Marina Asumu",
    "Bruno Obiang",
    "Eva Nguema",
)

POSITIONS = (
    ("Finanzas", "Analista contable", "day"),
    ("Operaciones", "Supervisor de turno", "mixed"),
    ("Comercial", "Gestor de cuentas", "day"),
    ("Logística", "Responsable de almacén", "night"),
    ("Tecnología", "Analista de sistemas", "day"),
    ("Administración", "Auxiliar de gestión", "day"),
    ("Operaciones", "Técnico de mantenimiento", "night"),
    ("Logística", "Coordinador de transporte", "mixed"),
)


class Command(BaseCommand):
    help = "Crea 40 empleados ficticios en una empresa local de pruebas."

    def add_arguments(self, parser):
        parser.add_argument("--company", required=True)
        parser.add_argument("--user", type=int, required=True)

    def handle(self, company, user, **options):
        if not settings.DEBUG or settings.DATABASES["default"]["HOST"] not in (
            "localhost",
            "127.0.0.1",
            "::1",
        ):
            raise CommandError("Solo se admite una base local en desarrollo.")
        tenant = Company.all_objects.get(subdomain=company, is_active=True)
        actor = User.objects.get(pk=user, is_active=True)
        created = 0
        with company_context(tenant):
            require_company_role(actor, (Role.ADMIN,))
            existing = set(
                Employee.objects.filter(code__startswith="DEMO-").values_list("code", flat=True)
            )
            for i, name in enumerate(NAMES):
                code = f"DEMO-{i + 1:03d}"
                if code in existing:
                    continue
                department, position, schedule = POSITIONS[i % len(POSITIONS)]
                # Permutación de 40 escalones, redondeados a miles enteros de XAF.
                salary = 600_000 + ((i * 17 % 40) * 600 // 39) * 1000
                create_employee(
                    actor,
                    code,
                    name=name,
                    department=department,
                    position=position,
                    schedule=schedule,
                    base_salary=Decimal(salary),
                    effective_from=date(2023 + i % 3, 1 + i % 12, 1 + i % 25),
                )
                created += 1
        self.stdout.write(f"Empleados creados: {created}")
