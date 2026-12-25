"""Reinicia la verificación en dos pasos de un usuario en una empresa (soporte).

    python manage.py reset_two_factor --company malabo-sa --email jefa@example.com \
        --operator soporte@proveedor.example

Solo para el administrador único que ha perdido el móvil y los códigos de recuperación:
en los demás casos lo hace otro administrador desde Usuarios. Antes de ejecutarlo hay que
comprobar la identidad de la persona por otra vía. Queda en la auditoría de la empresa.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.core import two_factor
from apps.core.exceptions import DomainError
from apps.core.models import Company, Membership
from apps.core.tenancy import company_context

from .change_company_subdomain import normalize_operator


class Command(BaseCommand):
    help = "Reinicia la verificación en dos pasos de un usuario en una empresa."

    def add_arguments(self, parser):
        parser.add_argument("--company", required=True, help="Subdominio de la empresa.")
        parser.add_argument("--email", required=True, help="Email del usuario.")
        parser.add_argument("--operator", required=True, help="Email del operador del proveedor.")

    def handle(self, *args, company, email, operator, **options):
        operator = normalize_operator(operator)
        target = Company.all_objects.filter(subdomain=company).first()
        if target is None:
            raise CommandError(f"No existe la empresa {company}.")
        membership = Membership.objects.filter(
            company_id=target.pk, user__email__iexact=email, is_active=True
        ).first()
        if membership is None:
            raise CommandError(f"{email} no tiene acceso a la empresa {company}.")
        with company_context(target):
            try:
                two_factor.reset(membership, actor=None, operator=operator)
            except DomainError as exc:
                raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(f"Verificación en dos pasos de {email} reiniciada."))
