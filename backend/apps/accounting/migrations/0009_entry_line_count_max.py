"""Máximo de 500 líneas por asiento (CHECK line_count <= 500).

Como line_no está limitado a 1..line_count (migración 0007), también limita las líneas.
Reversible (quita la restricción). Si hubiera asientos con más líneas, la migración
falla sin tocar datos.
"""

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounting', '0008_reversal_mirror_and_company_lock'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='journalentry',
            constraint=models.CheckConstraint(condition=models.Q(('line_count__lte', 500)), name='entry_line_count_max'),
        ),
    ]
