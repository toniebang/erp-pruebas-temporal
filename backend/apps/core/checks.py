"""Comprobaciones del sistema de la base de datos (``manage.py check --database default``).

core.E001: la conexión de la aplicación (alias ``default``) no puede ser superusuario,
tener BYPASSRLS o CREATEROLE, ni ser dueña de tablas o miembro del rol dueño (heredaría
sus privilegios): cualquiera le permitiría saltarse la RLS entre empresas o los triggers
que hacen inmutables los asientos y la auditoría
(revisión del cuestionario, D-238). El rol dueño (alias ``owner``) solo migra y no se
comprueba aquí.
"""

from django.core import checks
from django.db import connections

ERROR_ID = "core.E001"
APP_ALIAS = "default"
# Tablas cuyo dueño es el rol o un rol del que es miembro (pg_has_role ... 'MEMBER').
ROLE_SQL = (
    "SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, "
    "(SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
    "AND pg_has_role(current_user, tableowner, 'MEMBER')) "
    "FROM pg_roles r WHERE r.rolname = current_user"
)


def role_problems(
    is_superuser: bool, bypass_rls: bool, create_role: bool, owned_tables: int
) -> list[str]:
    problems = []
    if is_superuser:
        problems.append("es superusuario")
    if bypass_rls:
        problems.append("tiene BYPASSRLS")
    if create_role:
        problems.append("tiene CREATEROLE")
    if owned_tables:
        problems.append(f"es dueño (o miembro del dueño) de {owned_tables} tablas")
    return problems


@checks.register(checks.Tags.database)
def check_app_role(app_configs=None, databases=None, **kwargs):
    if APP_ALIAS not in (databases or ()):
        return []
    with connections[APP_ALIAS].cursor() as cursor:
        cursor.execute(ROLE_SQL)
        problems = role_problems(*cursor.fetchone())
    if not problems:
        return []
    return [
        checks.Error(
            "El rol de la aplicación (DATABASE_URL) " + ", ".join(problems) + ". Debe ser "
            "el rol sin privilegios (erp_app); el dueño solo se usa para migrar con "
            "--database owner.",
            id=ERROR_ID,
        )
    ]
