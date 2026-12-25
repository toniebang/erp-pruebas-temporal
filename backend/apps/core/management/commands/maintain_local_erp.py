"""Mantenimiento periódico de la instalación local de desarrollo."""

from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Limpia caché, claves y tokens caducados exclusivamente en el ERP local."

    def handle(self, *args, **options):
        db = connection.settings_dict
        if (
            settings.SETTINGS_MODULE != "config.settings.dev"
            or db["HOST"] not in {"localhost", "127.0.0.1", "::1"}
            or db["NAME"] != "erp"
            or db["USER"] != "erp_app"
        ):
            raise CommandError("La tarea solo admite la base local erp en desarrollo.")

        # pythonw no tiene consola. Dejar que cualquier error llegue al Programador
        # de tareas como código de salida distinto de cero.
        call_command("purge_expired_cache", stdout=StringIO())
        call_command("flushexpiredtokens", stdout=StringIO())
