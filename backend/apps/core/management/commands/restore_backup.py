"""Restaura una copia de seguridad y la comprueba (ver docs/copias-de-seguridad.md).

    python manage.py restore_backup --check
    python manage.py restore_backup --database erp_recuperada --attachments CARPETA

``--check`` es el simulacro: restaura en una base y una carpeta temporales, comprueba y
borra ambas. Sin ``--check``, la base debe ser nueva: nunca se escribe sobre la real.
"""

import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core import backups


class Command(BaseCommand):
    help = "Restaura una copia de seguridad en una base nueva y comprueba que está completa."

    def add_arguments(self, parser):
        parser.add_argument("--backup", help="Copia a restaurar (por defecto, la última).")
        parser.add_argument("--check", action="store_true", help="Simulacro: comprueba y borra.")
        parser.add_argument("--database", help="Nombre de la base nueva.")
        parser.add_argument("--attachments", type=Path, help="Carpeta vacía para los adjuntos.")

    def handle(self, *args, backup, check, database, attachments, **options):
        if check == bool(database or attachments) or bool(database) != bool(attachments):
            raise CommandError("Usa --check, o bien --database y --attachments juntos.")
        try:
            available = backups.stamps()
            if not available:
                raise CommandError("No hay ninguna copia de seguridad.")
            stamp = backup or available[-1]
            if check:
                database = f"erp_check_{stamp.lower()}"
                with tempfile.TemporaryDirectory() as folder:
                    problems = backups.restore(stamp, database, Path(folder), drop=True)
            else:
                problems = backups.restore(stamp, database, attachments)
        except backups.BackupError as exc:
            raise CommandError(str(exc)) from exc
        if problems:
            raise CommandError(f"La copia {stamp} tiene problemas:\n" + "\n".join(problems))
        self.stdout.write(self.style.SUCCESS(f"Copia {stamp} restaurada y comprobada."))
