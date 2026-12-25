"""Copia de seguridad cifrada de la base y los adjuntos (ver docs/copias-de-seguridad.md).

    python manage.py backup_erp

Se programa cada 6 horas (D-264). Después de copiar, borra las copias caducadas. Si algo
falla, termina con error y deja el motivo en ``ULTIMO-ERROR.txt``, en la carpeta de copias:
la tarea de Windows no tiene consola. El archivo se borra cuando una copia sale bien.
"""

import contextlib
from pathlib import Path

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.core import backups

ERROR_FILE = "ULTIMO-ERROR.txt"


class Command(BaseCommand):
    help = "Copia de seguridad cifrada de la base de datos y los adjuntos."

    def handle(self, *args, **options):
        try:
            stamp, problems = backups.create()
            removed = backups.prune()
        except (backups.BackupError, psycopg.Error, OSError) as exc:
            raise self.failure(str(exc)) from exc
        # Con --verbosity 0 no se escribe nada: pythonw, en la tarea de Windows, no tiene consola.
        if options["verbosity"]:
            self.stdout.write(self.style.SUCCESS(f"Copia {stamp} hecha."))
            if removed:
                self.stdout.write(f"Copias caducadas borradas: {len(removed)}.")
        if problems:
            # La base está a salvo, pero quien vigile la tarea debe enterarse.
            raise self.failure("Adjuntos sin copiar:\n" + "\n".join(problems))
        (Path(settings.BACKUP_DIR) / ERROR_FILE).unlink(missing_ok=True)

    def failure(self, message: str) -> CommandError:
        folder = Path(settings.BACKUP_DIR)
        # Sin carpeta (o con el disco lleno) queda el código de salida.
        if settings.BACKUP_DIR and folder.is_dir():
            with contextlib.suppress(OSError):
                text = f"{timezone.localtime():%d/%m/%Y %H:%M}\n{message}\n"
                (folder / ERROR_FILE).write_text(text, encoding="utf-8")
        return CommandError(message)
