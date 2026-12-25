"""Código ANIF: el CHECK de la base rechaza el mismo conjunto de caracteres que el
servicio (``apps.core.text.CONTROL_CHARS_DB_REGEX``: Cc, Cf, Zl, Zp y rellenos
invisibles). La 0004 dejaba pasar algunos (U+2028, U+2060, U+00AD...), hallazgo de las
pruebas de ataque. Solo cambia el CHECK; reversible (vuelve al de la 0004).
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('parties', '0004_party_anif_code'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='party',
            name='party_anif_code_no_control',
        ),
        migrations.AddConstraint(
            model_name='party',
            constraint=models.CheckConstraint(condition=models.Q(('anif_code__regex', '[\\u0001-\\u001f\\u007f-\\u009f\\u00ad\\u034f\\u0600-\\u0605\\u061c\\u06dd\\u070f\\u0890-\\u0891\\u08e2\\u115f-\\u1160\\u17b4-\\u17b5\\u180b-\\u180f\\u200b-\\u200f\\u2028-\\u202e\\u2060-\\u2064\\u2066-\\u206f\\u2800\\u3164\\ufe00-\\ufe0f\\ufeff\\uffa0\\ufff9-\\ufffb\\U000110bd\\U000110cd\\U00013430-\\U00013438\\U00016fe4\\U0001bca0-\\U0001bca3\\U0001d159\\U0001d173-\\U0001d17a\\U000e0001\\U000e0020-\\U000e007f\\U000e0100-\\U000e01ef]'), _negated=True), name='party_anif_code_no_control'),
        ),
    ]
