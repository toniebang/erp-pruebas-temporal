"""Comprobaciones del sistema de facturación.

Versión de la colación ICU ``und-x-icu`` (revisión de seguridad de la 6b): la función de
la base ``invoicing_supplier_number_key`` (invoicing 0005), que calcula el número del
proveedor normalizado, usa ICU para mayúsculas y minúsculas. Si Postgres o ICU se
actualizan, la versión real de la colación cambia y los normalizados guardados pueden no
coincidir con el nuevo cálculo (duplicados sin detectar o borradores que ya no se pueden
guardar). Postgres guarda la versión con la que se creó la colación en
``pg_collation.collversion``; si difiere de ``pg_collation_actual_version`` hay que seguir
el procedimiento de ``backend/README.md`` («Actualización de PostgreSQL o ICU») y después
``ALTER COLLATION "und-x-icu" REFRESH VERSION``.

Es una comprobación de base de datos (``Tags.database``): la ejecutan ``migrate`` y
``manage.py check --database default``.
"""

from django.core import checks
from django.db import connections

COLLATION = "und-x-icu"
ERROR_ID = "invoicing.E001"

VERSION_QUERY = (
    "SELECT collversion, pg_collation_actual_version(oid) FROM pg_collation "
    "WHERE collname = %s AND collprovider = 'i'"
)


def collation_version_problem(recorded: str | None, actual: str | None) -> str | None:
    """Mensaje si la versión registrada de la colación no es la real (o falta)."""
    if recorded is None or actual is None:
        return (
            f"No se conoce la versión de la colación ICU «{COLLATION}» (registrada: "
            f"{recorded}, actual: {actual}): no se puede garantizar que los números de "
            "factura de proveedor normalizados sigan siendo válidos."
        )
    if recorded != actual:
        return (
            f"La colación ICU «{COLLATION}» cambió de versión ({recorded} -> {actual}) tras "
            "actualizar PostgreSQL o ICU: hay que recalcular los números de factura de "
            "proveedor normalizados y buscar duplicados entre las registradas antes de "
            "seguir (backend/README.md, «Actualización de PostgreSQL o ICU»); después, "
            f'ALTER COLLATION "{COLLATION}" REFRESH VERSION.'
        )
    return None


def icu_collation_errors(connection) -> list[checks.CheckMessage]:
    if connection.vendor != "postgresql":
        return []
    with connection.cursor() as cursor:
        cursor.execute(VERSION_QUERY, [COLLATION])
        row = cursor.fetchone()
    if row is None:
        return [
            checks.Error(
                f"La base no tiene la colación ICU «{COLLATION}»: PostgreSQL debe estar "
                "compilado con ICU (la necesita invoicing_supplier_number_key).",
                id=ERROR_ID,
            )
        ]
    problem = collation_version_problem(*row)
    return [checks.Error(problem, id=ERROR_ID)] if problem else []


@checks.register(checks.Tags.database)
def check_icu_collation_version(app_configs=None, databases=None, **kwargs):
    errors = []
    for alias in databases or ():
        errors.extend(icu_collation_errors(connections[alias]))
    return errors
