"""Permisos del rol de la aplicación (erp_app) sobre las tablas del rol dueño."""

from django.db import migrations

from apps.core.rls import grant_app_role


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_initial"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [grant_app_role()]
