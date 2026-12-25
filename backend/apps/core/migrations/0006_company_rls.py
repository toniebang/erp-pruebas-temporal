"""RLS en core_company: solo se modifica la empresa activa; nadie la borra.

Antes, el rol de la aplicación podía hacer UPDATE de cualquier empresa. Por SQL, el
guard de moneda base (accounting 0007) dejaba averiguar si otra empresa tenía asientos
(error 23514 o éxito), y un fallo de código podía modificar otra empresa.

Políticas (RLS forzada, también para el dueño):
- SELECT: todas las filas. La autenticación necesita leer la empresa ANTES de fijar la
  empresa activa (validar X-Company, listar las empresas del usuario en /me, admin), y
  Postgres no conoce al usuario de la aplicación para ligarlo a sus membresías. Nombre,
  NIF y moneda de una empresa no son datos contables; el aislamiento de los datos
  contables lo dan las tablas de empresa.
- INSERT: permitido (comando create_company).
- UPDATE: solo la fila cuyo id es app.company_id (USING y WITH CHECK). Sobre otra
  empresa o sin empresa activa, el UPDATE afecta a 0 filas sin error: el trigger de
  moneda base ni se ejecuta, y no revela nada.
- DELETE: sin política (0 filas) y además sin privilegio DELETE para la aplicación.

SELECT ... FOR SHARE también aplica la política USING de UPDATE: el bloqueo de la
empresa al contabilizar (servicio y trigger accounting_entry_company_lock) se hace
siempre con app.company_id = empresa del asiento.
"""

from django.db import migrations

from apps.core.rls import _CURRENT, revoke_from_app_role

TABLE = "core_company"


class Migration(migrations.Migration):
    dependencies = [("core", "0005_revoke_public_schema_create")]

    operations = [
        migrations.RunSQL(
            sql=[
                f'ALTER TABLE "{TABLE}" ENABLE ROW LEVEL SECURITY;',
                f'ALTER TABLE "{TABLE}" FORCE ROW LEVEL SECURITY;',
                f'CREATE POLICY "{TABLE}_select_all" ON "{TABLE}" FOR SELECT USING (true);',
                f'CREATE POLICY "{TABLE}_insert" ON "{TABLE}" FOR INSERT WITH CHECK (true);',
                f'CREATE POLICY "{TABLE}_update_active" ON "{TABLE}" FOR UPDATE '
                f'USING ("id" = {_CURRENT}) WITH CHECK ("id" = {_CURRENT});',
            ],
            reverse_sql=[
                f'DROP POLICY IF EXISTS "{TABLE}_update_active" ON "{TABLE}";',
                f'DROP POLICY IF EXISTS "{TABLE}_insert" ON "{TABLE}";',
                f'DROP POLICY IF EXISTS "{TABLE}_select_all" ON "{TABLE}";',
                f'ALTER TABLE "{TABLE}" NO FORCE ROW LEVEL SECURITY;',
                f'ALTER TABLE "{TABLE}" DISABLE ROW LEVEL SECURITY;',
            ],
        ),
        revoke_from_app_role(TABLE, "DELETE, TRUNCATE"),
    ]
