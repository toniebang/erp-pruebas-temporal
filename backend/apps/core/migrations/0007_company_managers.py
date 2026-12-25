"""Company.objects solo ve la empresa activa; Company.all_objects (manager por defecto)
para los usos explícitos. Solo cambia el estado de Django: no ejecuta SQL."""

import django.db.models.manager
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0006_company_rls'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='company',
            options={'default_manager_name': 'all_objects', 'verbose_name': 'empresa', 'verbose_name_plural': 'empresas'},
        ),
        migrations.AlterModelManagers(
            name='company',
            managers=[
                ('all_objects', django.db.models.manager.Manager()),
            ],
        ),
    ]
