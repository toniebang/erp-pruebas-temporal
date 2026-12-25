"""Cambia el subdominio de una empresa (uso interno del proveedor, D-111).

    python manage.py change_company_subdomain --company 3 --subdomain nuevo-nombre \
        --operator soporte@proveedor.example [--database owner]

El subdominio es fijo para la aplicación: el rol ``erp_app`` no puede cambiarlo (trigger
``core_company_subdomain_guard``, core 0010; solo el dueño de la tabla). Por eso este
comando trabaja con la conexión del rol dueño (``--database``, por defecto ``owner``, la
de ``DATABASE_OWNER_URL``). Se ejecuta SOLO desde un equipo de administración: la
credencial del dueño nunca va en el entorno de la aplicación en producción (ver
backend/README.md).

Auditoría: la escribe la base de datos (trigger ``core_company_subdomain_audit``, core
0011), un registro por cambio, con el valor anterior y el nuevo, el rol de Postgres,
``"source": "command"`` y el operador (``--operator``, email del personal del proveedor,
obligatorio), que el comando fija en la sesión con ``set_config('app.audit_operator',
..., true)``. El registro lo ve el administrador de la empresa: se guarda el operador,
no el usuario del sistema operativo. Un cambio hecho por otra vía con el rol dueño
(p. ej. psql) también queda auditado, con ``"source": "sql"``.

Efectos: la dirección antigua deja de resolver la empresa al instante. Los tokens ya
emitidos siguen ligados al id de la empresa (claim ``cid``) y valen en la dirección
nueva hasta que caducan; los usuarios deben entrar por la dirección nueva (la cookie del
refresh es del host antiguo, así que tendrán que iniciar sesión de nuevo).
"""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, connections, transaction
from django.utils.connection import ConnectionDoesNotExist

from apps.core.models import Company
from apps.core.subdomains import is_subdomain_taken_error, subdomain_error
from apps.core.tenancy import DB_SETTING

AUDIT_OPERATOR_SETTING = "app.audit_operator"


def normalize_operator(value: str) -> str:
    """Email del operador (personal del proveedor), en minúsculas. CommandError si no es
    un email válido."""
    operator = (value or "").strip().lower()
    try:
        validate_email(operator)
    except ValidationError:
        raise CommandError("--operator debe ser el email del operador del proveedor.") from None
    return operator


class Command(BaseCommand):
    help = "Cambia el subdominio de una empresa (conexión del rol dueño, con auditoría)."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True, help="Id de la empresa.")
        parser.add_argument("--subdomain", required=True, help="Subdominio nuevo.")
        parser.add_argument(
            "--operator",
            required=True,
            help="Email del operador del proveedor que hace el cambio (queda en la auditoría).",
        )
        parser.add_argument(
            "--database",
            default="owner",
            help="Conexión del rol dueño de las tablas (por defecto: owner).",
        )

    def handle(self, *args, company, subdomain, operator, database, **options):
        error = subdomain_error(subdomain)
        if error is not None:
            raise CommandError(error)
        operator = normalize_operator(operator)
        try:
            connections[database]
        except ConnectionDoesNotExist:
            raise CommandError(
                f"No existe la conexión {database!r}: configura DATABASE_OWNER_URL (rol dueño)."
            ) from None
        try:
            previous = self._change(company, subdomain, operator, database)
        except IntegrityError as exc:
            if is_subdomain_taken_error(exc):
                # Otro cambio o alta simultáneos se quedaron antes el subdominio.
                raise CommandError(f"El subdominio {subdomain} ya está en uso.") from None
            raise
        self.stdout.write(
            self.style.SUCCESS(
                f"Subdominio de la empresa {company} cambiado de {previous} a {subdomain}."
            )
        )

    def _change(self, company, subdomain, operator, database) -> str:
        with transaction.atomic(using=database), connections[database].cursor() as cursor:
            # La RLS de core_company (forzada también para el dueño) solo deja modificar
            # la empresa activa; el operador lo lee el trigger de auditoría. Los dos
            # valores son locales a esta transacción.
            cursor.execute("SELECT set_config(%s, %s, true)", [DB_SETTING, str(int(company))])
            cursor.execute("SELECT set_config(%s, %s, true)", [AUDIT_OPERATOR_SETTING, operator])
            cursor.execute("SELECT subdomain FROM core_company WHERE id = %s FOR UPDATE", [company])
            row = cursor.fetchone()
            if row is None:
                raise CommandError(f"No existe la empresa {company}.")
            previous = row[0]
            if previous == subdomain:
                raise CommandError(f"La empresa {company} ya tiene el subdominio {subdomain}.")
            if (
                Company.all_objects.using(database)
                .filter(subdomain=subdomain)
                .exclude(pk=company)
                .exists()
            ):
                raise CommandError(f"El subdominio {subdomain} ya está en uso.")
            updated = (
                Company.all_objects.using(database).filter(pk=company).update(subdomain=subdomain)
            )
            if updated != 1:
                raise CommandError("No se pudo cambiar el subdominio (¿conexión sin permiso?).")
        return previous
