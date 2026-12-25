"""Vuelve a cifrar los secretos de la verificación en dos pasos con la primera clave.

    python manage.py rotate_two_factor_keys

Se ejecuta tras poner una clave nueva al principio de ``TWO_FACTOR_ENCRYPTION_KEYS`` y
desplegar. Cuando termina, las claves antiguas se pueden quitar.
"""

from django.core.management.base import BaseCommand

from apps.core import two_factor


class Command(BaseCommand):
    help = "Vuelve a cifrar los secretos de la verificación en dos pasos con la primera clave."

    def handle(self, *args, **options):
        count = two_factor.rotate_keys()
        self.stdout.write(self.style.SUCCESS(f"Secretos cifrados de nuevo: {count}."))
