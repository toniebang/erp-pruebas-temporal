"""Acceso al dashboard de Inicio por membresía (D-186, función C).

Columna nueva NOT NULL con DEFAULT false en la base (``db_default``): en Postgres 11+ es
un cambio de catálogo (sin reescribir la tabla) y las filas existentes quedan sin acceso
(los administradores lo tienen siempre, sin mirar la columna). El DEFAULT de la base
permite además que una versión anterior del código siga insertando membresías durante el
despliegue. Reversible: deshacerla solo borra los accesos concedidos, que el
administrador puede volver a conceder (no hay datos contables).
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0018_session_company"),
    ]

    operations = [
        migrations.AddField(
            model_name="membership",
            name="can_view_dashboard",
            field=models.BooleanField(
                db_default=False, default=False, verbose_name="puede ver el dashboard"
            ),
        ),
    ]
