"""Sin CREATE en el esquema public para PUBLIC ni para el rol de la aplicación."""

from django.db import migrations

from apps.core.rls import revoke_public_schema_create


class Migration(migrations.Migration):
    dependencies = [("core", "0004_harden_functions")]

    operations = [revoke_public_schema_create()]
