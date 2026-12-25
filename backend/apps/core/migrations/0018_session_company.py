"""Empresa de cada refresh emitido (D-195, revisión de seguridad B2/B3): la lista de
Usuarios filtra las sesiones abiertas por empresa en SQL.

Tabla nueva y vacía: los refresh ya emitidos no tienen fila y no cuentan como sesión
abierta (caducan en un día como mucho; ver apps.core.activity). Reversible: deshacerla
borra la tabla, que solo contiene esta referencia (los tokens siguen en
OutstandingToken). Los permisos del rol de la aplicación llegan por los privilegios por
defecto de core 0002.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0017_membership_last_seen'),
        ('token_blacklist', '0013_alter_blacklistedtoken_options_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='SessionCompany',
            fields=[
                ('outstanding', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name='session_company', serialize=False, to='token_blacklist.outstandingtoken')),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='core.company')),
            ],
            options={
                'verbose_name': 'empresa de la sesión',
                'verbose_name_plural': 'empresas de las sesiones',
            },
        ),
    ]
