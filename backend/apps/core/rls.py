"""Operaciones de migración para la seguridad en Postgres: RLS, permisos e inmutabilidad.

Modelo de roles (ver ARCHITECTURE.md):
- ``erp_owner`` es dueño de las tablas y ejecuta las migraciones.
- ``settings.DB_APP_ROLE`` (``erp_app``) es el rol de la aplicación: no es dueño, así
  que no puede desactivar la RLS ni los triggers, y solo tiene los permisos concedidos aquí.
"""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import migrations
from django.db.migrations.operations.base import Operation

from .tenancy import DB_SETTING

_CURRENT = f"NULLIF(current_setting('{DB_SETTING}', true), '')::bigint"

# search_path fijo para toda función de las migraciones: los nombres sin esquema se
# resuelven siempre en pg_catalog y public, y pg_temp va el último (si no aparece,
# Postgres lo busca el PRIMERO para tablas, y una tabla temporal homónima engañaría a
# los triggers). Además el rol de la aplicación no puede crear tablas temporales
# (revoke_temp_from_app_role) ni objetos en el esquema public
# (revoke_public_schema_create).
FUNCTION_SEARCH_PATH = "pg_catalog, public, pg_temp"


def _app_role(schema_editor) -> str:
    """Nombre del rol de la aplicación, ya entrecomillado con quote_name (las sentencias
    que lo interpolan son seguras). Exige que no sea el dueño."""
    role = settings.DB_APP_ROLE
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        current = cursor.fetchone()[0]
    if role == current:
        raise ImproperlyConfigured(
            f"Las migraciones se están ejecutando con el rol de la aplicación ({role}). "
            "Usa el rol dueño: python manage.py migrate --database owner"
        )
    return schema_editor.quote_name(role)


def _grant_app_role(apps, schema_editor):
    role = _app_role(schema_editor)
    for sql in (
        f"GRANT USAGE ON SCHEMA public TO {role}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}",
        # Tablas y secuencias que cree el dueño en el futuro:
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {role}",
    ):
        schema_editor.execute(sql)


def _revoke_app_role(apps, schema_editor):
    role = _app_role(schema_editor)
    for sql in (
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE USAGE, SELECT ON SEQUENCES FROM {role}",  # noqa: S608, E501
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role}",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}",
        f"REVOKE USAGE ON SCHEMA public FROM {role}",
    ):
        schema_editor.execute(sql)


def grant_app_role() -> migrations.RunPython:
    """Concede al rol de la aplicación lectura y escritura de datos (nunca DDL ni TRUNCATE)."""
    return migrations.RunPython(_grant_app_role, _revoke_app_role)


def enable_company_rls(table: str, column: str = "company_id") -> migrations.RunSQL:
    """RLS forzada filtrando por la empresa activa.

    Sin empresa activa la expresión es NULL y no se ve ni se escribe ninguna fila.
    Los superusuarios y roles con BYPASSRLS se la saltan: la aplicación no debe usarlos.
    """
    policy = f"{table}_company_isolation"
    return migrations.RunSQL(
        sql=[
            f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY;',
            f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY;',
            f'CREATE POLICY "{policy}" ON "{table}" '
            f'USING ("{column}" = {_CURRENT}) WITH CHECK ("{column}" = {_CURRENT});',
        ],
        reverse_sql=[
            f'DROP POLICY IF EXISTS "{policy}" ON "{table}";',
            f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY;',
            f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY;',
        ],
    )


def make_append_only(table: str) -> list[Operation]:
    """Tabla inmutable: solo se puede insertar y leer.

    Dos barreras: el rol de la aplicación no tiene UPDATE/DELETE/TRUNCATE, y unos
    triggers rechazan esas operaciones para cualquier rol (salvo que el dueño los quite).
    """
    function = f"{table}_append_only"

    def revoke(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(f'REVOKE UPDATE, DELETE, TRUNCATE ON "{table}" FROM {role}')

    def regrant(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(f'GRANT UPDATE, DELETE ON "{table}" TO {role}')

    return [
        migrations.RunSQL(
            sql=[
                f"""CREATE FUNCTION "{function}"() RETURNS trigger LANGUAGE plpgsql
                SET search_path = {FUNCTION_SEARCH_PATH} AS $$
                BEGIN
                    RAISE EXCEPTION 'La tabla % es inmutable: % no permitido',
                        TG_TABLE_NAME, TG_OP;
                END;
                $$;""",
                f'CREATE TRIGGER "{table}_no_update_delete" BEFORE UPDATE OR DELETE '
                f'ON "{table}" FOR EACH ROW EXECUTE FUNCTION "{function}"();',
                # TRUNCATE no dispara triggers de fila: necesita uno de sentencia.
                f'CREATE TRIGGER "{table}_no_truncate" BEFORE TRUNCATE '
                f'ON "{table}" FOR EACH STATEMENT EXECUTE FUNCTION "{function}"();',
            ],
            reverse_sql=[
                f'DROP TRIGGER IF EXISTS "{table}_no_truncate" ON "{table}";',
                f'DROP TRIGGER IF EXISTS "{table}_no_update_delete" ON "{table}";',
                f'DROP FUNCTION IF EXISTS "{function}"();',
            ],
        ),
        migrations.RunPython(revoke, regrant),
    ]


def same_company_fk(table: str, column: str, ref_table: str) -> migrations.RunSQL:
    """Clave foránea compuesta (company_id, column) -> ref_table(company_id, id).

    Impide en la base de datos que una fila apunte a un registro de otra empresa.
    La tabla destino necesita UNIQUE (company_id, id). Complementa la FK simple de Django.
    """
    name = f"{table}_{column}_same_company"
    return migrations.RunSQL(
        sql=(
            f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" '
            f'FOREIGN KEY ("company_id", "{column}") REFERENCES "{ref_table}" ("company_id", "id");'
        ),
        reverse_sql=f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS "{name}";',
    )


def revoke_from_app_role(table: str, privileges: str) -> migrations.RunPython:
    """Retira privilegios al rol de la aplicación sobre una tabla (p. ej. "DELETE, TRUNCATE")."""

    def revoke(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(f'REVOKE {privileges} ON "{table}" FROM {role}')

    def regrant(apps, schema_editor):
        role = _app_role(schema_editor)
        grantable = ", ".join(
            p.strip() for p in privileges.split(",") if p.strip().upper() != "TRUNCATE"
        )
        if grantable:
            schema_editor.execute(f'GRANT {grantable} ON "{table}" TO {role}')

    return migrations.RunPython(revoke, regrant)


def harden_functions(*signatures: str) -> migrations.RunSQL:
    """Fija el search_path de funciones ya creadas, p. ej. ``"mi_funcion(bigint)"``.

    Las funciones nuevas deben llevar ``SET search_path = FUNCTION_SEARCH_PATH`` en su
    CREATE (también en cada CREATE OR REPLACE, que reemplaza la configuración).
    """
    return migrations.RunSQL(
        sql=[f"ALTER FUNCTION {s} SET search_path = {FUNCTION_SEARCH_PATH};" for s in signatures],
        reverse_sql=[f"ALTER FUNCTION {s} RESET search_path;" for s in signatures],
    )


def revoke_temp_from_app_role() -> migrations.RunPython:
    """Quita el privilegio TEMPORARY sobre la base a PUBLIC y al rol de la aplicación.

    Por defecto Postgres lo concede a PUBLIC: cualquier rol podría crear una tabla
    temporal con el nombre de una tabla real y desviar las consultas que la resuelvan
    por search_path. El dueño de la base (que ejecuta las migraciones) lo conserva.
    """

    def database(schema_editor) -> str:
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            return schema_editor.quote_name(cursor.fetchone()[0])

    def revoke(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(
            f"REVOKE TEMPORARY ON DATABASE {database(schema_editor)} FROM PUBLIC, {role}"
        )

    def regrant(apps, schema_editor):
        schema_editor.execute(f"GRANT TEMPORARY ON DATABASE {database(schema_editor)} TO PUBLIC")

    return migrations.RunPython(revoke, regrant)


def revoke_public_schema_create() -> migrations.RunPython:
    """Quita el privilegio CREATE sobre el esquema public a PUBLIC y al rol de la aplicación.

    Desde Postgres 15 PUBLIC ya no lo tiene por defecto, pero una base creada con una
    versión anterior (o configurada a mano) podría conservarlo, y con él el rol de la
    aplicación podría crear funciones u operadores homónimos en public.

    Reversión sin efecto: no se vuelve a conceder un privilegio peligroso que en
    Postgres 15+ (el CI usa 17) no existía antes de esta migración.
    """

    def revoke(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(f"REVOKE CREATE ON SCHEMA public FROM PUBLIC, {role}")

    return migrations.RunPython(revoke, migrations.RunPython.noop)


def restrict_app_update_to_columns(table: str, columns: tuple[str, ...]) -> migrations.RunPython:
    """El rol de la aplicación solo puede hacer UPDATE de ``columns`` en ``table``.

    Revocar el UPDATE de tabla revoca también los de columna: se concede después.
    ``SELECT ... FOR SHARE / FOR NO KEY UPDATE`` exige UPDATE en al menos una columna,
    así que los bloqueos de los servicios y triggers siguen funcionando.
    """
    cols = ", ".join(f'"{c}"' for c in columns)

    def restrict(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(f'REVOKE UPDATE ON "{table}" FROM {role}')
        schema_editor.execute(f'GRANT UPDATE ({cols}) ON "{table}" TO {role}')

    def restore(apps, schema_editor):
        role = _app_role(schema_editor)
        schema_editor.execute(f'REVOKE UPDATE ({cols}) ON "{table}" FROM {role}')
        schema_editor.execute(f'GRANT UPDATE ON "{table}" TO {role}')

    return migrations.RunPython(restrict, restore)
