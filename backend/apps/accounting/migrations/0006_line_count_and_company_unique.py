"""Asientos cerrados (line_count) y restricciones únicas que incluyen la empresa.

- ``line_count``: se añade nullable, se rellena con el número de líneas de cada asiento
  existente y se hace NOT NULL. No se pierde ningún dato: el valor es derivado.
- ``entry_reversed_once`` y ``line_unique_number`` pasan a incluir ``company``.
- CHECKs nuevas: line_count >= 2 y line_no >= 1.

El relleno lo ejecuta el dueño: tiene que saltarse la RLS forzada y el trigger que
prohíbe UPDATE en los asientos, ambos solo durante esta transacción de migración.
"""

from django.db import migrations, models

ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"

BACKFILL = f"""
ALTER TABLE {ENTRY} DISABLE TRIGGER {ENTRY}_no_update_delete;
ALTER TABLE {ENTRY} NO FORCE ROW LEVEL SECURITY;
ALTER TABLE {LINE} NO FORCE ROW LEVEL SECURITY;
UPDATE {ENTRY} e
   SET line_count = (SELECT count(*) FROM {LINE} l WHERE l.entry_id = e.id)
 WHERE line_count IS NULL;
ALTER TABLE {LINE} FORCE ROW LEVEL SECURITY;
ALTER TABLE {ENTRY} FORCE ROW LEVEL SECURITY;
ALTER TABLE {ENTRY} ENABLE TRIGGER {ENTRY}_no_update_delete;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0005_harden_functions"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="journalentry",
            name="entry_reversed_once",
        ),
        migrations.RemoveConstraint(
            model_name="journalentryline",
            name="line_unique_number",
        ),
        migrations.AddField(
            model_name="journalentry",
            name="line_count",
            field=models.PositiveSmallIntegerField(null=True, verbose_name="número de líneas"),
        ),
        migrations.RunSQL(BACKFILL, reverse_sql=migrations.RunSQL.noop),
        migrations.AlterField(
            model_name="journalentry",
            name="line_count",
            field=models.PositiveSmallIntegerField(verbose_name="número de líneas"),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(
                fields=("company", "reversal_of"), name="entry_reversed_once"
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(
                condition=models.Q(("line_count__gte", 2)), name="entry_line_count_min"
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentryline",
            constraint=models.UniqueConstraint(
                fields=("company", "entry", "line_no"), name="line_unique_number"
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentryline",
            constraint=models.CheckConstraint(
                condition=models.Q(("line_no__gte", 1)), name="line_no_positive"
            ),
        ),
    ]
