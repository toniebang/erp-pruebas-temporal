"""Carga la plantilla del plan de cuentas SYSCOHADA en una empresa sin
cuentas, en nombre de un usuario con rol de administrador en ella.

    python manage.py load_chart_template --company 3 --user admin@example.com [--language es]

Las mismas reglas que la API (``services.load_chart_template``): solo administradores,
solo si la empresa no tiene ninguna cuenta, todo en una transacción y con auditoría. El
registro resumen guarda ``"source": "command"`` y el usuario del sistema operativo que lo
ejecutó (``getpass.getuser()``): el comando actúa en nombre del administrador indicado
sin su contraseña, así que solo debe ejecutarlo personal autorizado con acceso al
servidor (ver backend/README.md).
"""

import getpass

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounting import chart_templates, services
from apps.accounting.chart_templates import ChartTemplateError
from apps.core.exceptions import DomainError
from apps.core.models import Company, User
from apps.core.tenancy import company_context


class Command(BaseCommand):
    help = "Carga la plantilla del plan de cuentas SYSCOHADA en una empresa sin cuentas."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True, help="Id de la empresa.")
        parser.add_argument("--user", required=True, help="Email de un administrador.")
        parser.add_argument("--language", default="es", help="Idioma de los nombres (es).")

    def handle(self, *args, company, user, language, **options):
        account_user = User.objects.filter_by_email(user).filter(is_active=True).first()
        if account_user is None:
            raise CommandError(f"No existe un usuario activo con el email {user}.")
        target = Company.all_objects.filter(pk=company).first()
        if target is None:
            raise CommandError(f"No existe la empresa {company}.")
        try:
            chart = chart_templates.load()
            with transaction.atomic(), company_context(target):
                accounts = services.load_chart_template(
                    user=account_user,
                    language=language,
                    source="command",
                    os_user=_os_user(),
                )
        except ChartTemplateError as exc:
            raise CommandError(f"La plantilla no es válida: {exc}") from exc
        except DomainError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Plantilla {chart.template} ({chart.version}, {chart.status}) cargada en "
                f"{target.name}: {len(accounts)} cuentas en el idioma {language}."
            )
        )


def _os_user() -> str:
    """Usuario del sistema operativo, para la auditoría; nunca hace fallar la carga."""
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 (sin variables de entorno ni entrada en passwd)
        return "desconocido"
