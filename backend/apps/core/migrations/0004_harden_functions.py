"""Blindaje de funciones de Postgres: search_path fijo y sin tablas temporales.

Una función con search_path variable resuelve los nombres sin esquema según la sesión
que la llama; con el privilegio TEMPORARY, el rol de la aplicación podría crear una
tabla temporal homónima (pg_temp se busca primero) y engañar a los triggers.
"""

from django.db import migrations

from apps.core.rls import harden_functions, revoke_temp_from_app_role


class Migration(migrations.Migration):
    dependencies = [("core", "0003_auditlog_rls_append_only")]

    operations = [
        harden_functions("core_auditlog_append_only()"),
        revoke_temp_from_app_role(),
    ]
