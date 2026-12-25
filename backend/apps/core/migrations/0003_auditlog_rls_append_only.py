"""Aislamiento por empresa (RLS) e inmutabilidad del registro de auditoría."""

from django.db import migrations

from apps.core.rls import enable_company_rls, make_append_only


class Migration(migrations.Migration):
    dependencies = [("core", "0002_app_role_grants")]

    operations = [
        enable_company_rls("core_auditlog"),
        *make_append_only("core_auditlog"),
    ]
