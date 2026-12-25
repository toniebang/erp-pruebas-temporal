"""Última actividad por membresía (D-195, estado «en línea» de la pantalla Usuarios).

Columna nueva y nullable, sin valor por defecto: en Postgres es un cambio de catálogo (sin
reescribir la tabla). Reversible: deshacerla solo borra este dato de actividad, que se
vuelve a rellenar con el uso.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0016_auditlog_export_action"),
    ]

    operations = [
        migrations.AddField(
            model_name="membership",
            name="last_seen_at",
            field=models.DateTimeField(editable=False, null=True, verbose_name="última actividad"),
        ),
    ]
