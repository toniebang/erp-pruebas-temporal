"""Crea un ejercicio contable (con sus periodos mensuales) en una empresa, en nombre de un
administrador de ella.

    python manage.py create_fiscal_year --company 3 --user admin@example.com \
        --start-date 2026-01-01 [--end-date 2027-12-31]

Vía de despliegue (función 4a): tras la migración 0017 ninguna empresa puede contabilizar
hasta tener su primer ejercicio; este comando permite crearlo antes de abrir el tráfico
(ver backend/README.md). Las mismas reglas que la API (``services.create_fiscal_year``):
solo administradores, ejercicios contiguos, primer ejercicio corto o largo (POR
VERIFICAR, AUDCIF art. 7). La auditoría guarda ``"source": "command"`` y el usuario del
sistema operativo que lo ejecutó: el comando actúa en nombre del administrador indicado
sin su contraseña, así que solo debe ejecutarlo personal autorizado con acceso al
servidor.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounting import services
from apps.core.exceptions import DomainError
from apps.core.models import Company, User
from apps.core.tenancy import company_context

from .load_chart_template import _os_user


def _date(value: str) -> datetime.date:
    try:
        if len(value) != 10:
            raise ValueError(value)
        return datetime.date.fromisoformat(value)
    except ValueError:
        raise CommandError(f"Fecha no válida: {value!r} (usa AAAA-MM-DD).") from None


class Command(BaseCommand):
    help = "Crea un ejercicio contable con sus periodos mensuales en una empresa."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True, help="Id de la empresa.")
        parser.add_argument("--user", required=True, help="Email de un administrador.")
        parser.add_argument("--start-date", required=True, help="Inicio (AAAA-MM-DD).")
        parser.add_argument(
            "--end-date",
            help="Fin (AAAA-MM-DD). Solo para un primer ejercicio largo; por defecto, el "
            "31-dic del año de inicio.",
        )

    def handle(self, *args, company, user, start_date, end_date=None, **options):
        start = _date(start_date)
        end = _date(end_date) if end_date else None
        actor = User.objects.filter_by_email(user).filter(is_active=True).first()
        if actor is None:
            raise CommandError(f"No existe un usuario activo con el email {user}.")
        target = Company.all_objects.filter(pk=company).first()
        if target is None:
            raise CommandError(f"No existe la empresa {company}.")
        try:
            with transaction.atomic(), company_context(target):
                fiscal_year = services.create_fiscal_year(
                    start_date=start,
                    end_date=end,
                    user=actor,
                    source="command",
                    os_user=_os_user(),
                )
                periods = fiscal_year.periods.count()
        except DomainError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Ejercicio del {fiscal_year.start_date.isoformat()} al "
                f"{fiscal_year.end_date.isoformat()} creado en {target.name}: "
                f"{periods} periodos abiertos."
            )
        )
