"""Alta de una empresa por el proveedor, con su subdominio fijo (D-111).

    python manage.py create_company "Malabo SA" --admin-email jefa@example.com \
        --subdomain malabo-sa [--currency XAF] [--tax-id ...]

El subdominio (``<subdominio>.<TENANT_BASE_DOMAIN>``) es obligatorio y no se cambia por la
API; solo con ``change_company_subdomain``. Formato y nombres reservados en
``apps.core.subdomains`` (también CHECK en la base de datos).
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from apps.core import audit
from apps.core.access_log import access_change
from apps.core.models import AuditAction, Company, Currency, Membership, Role, User
from apps.core.subdomains import is_subdomain_taken_error, subdomain_error
from apps.core.tenancy import company_context


class Command(BaseCommand):
    help = "Crea una empresa con su subdominio y da rol de administrador a un usuario existente."

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("--admin-email", required=True)
        parser.add_argument(
            "--subdomain", required=True, help="Subdominio fijo de la empresa (p. ej. malabo-sa)."
        )
        parser.add_argument("--currency", default=Currency.XAF, choices=Currency.values)
        parser.add_argument("--tax-id", default="")

    @transaction.atomic
    def handle(self, *args, name, admin_email, subdomain, currency, tax_id, **options):
        error = subdomain_error(subdomain)
        if error is not None:
            raise CommandError(error)
        try:
            admin = User.objects.get_by_natural_key(admin_email)
        except User.DoesNotExist:
            raise CommandError(f"No existe el usuario {admin_email}.") from None
        if Company.all_objects.filter(subdomain=subdomain).exists():
            raise CommandError(f"El subdominio {subdomain} ya está en uso.")
        try:
            with transaction.atomic():
                company = Company.all_objects.create(
                    name=name, subdomain=subdomain, base_currency=currency, tax_id=tax_id
                )
        except IntegrityError as exc:
            # Otra alta (o cambio) simultánea se quedó el subdominio entre la comprobación
            # de arriba y el INSERT: la restricción única lo impide.
            if is_subdomain_taken_error(exc):
                raise CommandError(f"El subdominio {subdomain} ya está en uso.") from None
            raise
        with access_change("command"):
            Membership.objects.create(user=admin, company=company, role=Role.ADMIN)
        with company_context(company):
            audit.record(
                action=AuditAction.CREATE,
                obj=company,
                user=None,
                changes={
                    "name": name,
                    "subdomain": subdomain,
                    "base_currency": currency,
                    "admin": admin.email,
                },
            )
        self.stdout.write(
            self.style.SUCCESS(f"Empresa creada con id {company.pk} y subdominio {subdomain}.")
        )
