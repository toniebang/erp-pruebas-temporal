"""Diarios (1/3): modelo ``Journal`` y campos nuevos de los asientos, aún opcionales.

- ``accounting_journal``: RLS por empresa; la aplicación no puede borrar ni vaciar la
  tabla y solo puede hacer UPDATE de ``name`` e ``is_active``; un trigger impide además
  cambiar ``code``, ``company_id``, ``id`` y ``created_at`` a cualquier rol (el código
  forma parte del número visible de los asientos).
- ``JournalEntry.journal``, ``registration_number``, ``document_reference`` y
  ``document_date``: se añaden nullable; la 0011 los rellena y la 0012 los hace
  obligatorios y añade sus garantías.
- La restricción única antigua (company, year, sequence_number) se mantiene hasta la
  0012, que la sustituye por la que incluye el diario.

DESPLIEGUE: 0010-0012 se aplican con la aplicación PARADA (ver backend/README.md). Entre
la 0010 y la 0012 los triggers de numeración siguen siendo los antiguos y los campos
nuevos no son obligatorios: un asiento creado en esa ventana quedaría sin diario.

Reversible: al revertir se borran los campos y el modelo; la 0012 se niega a revertir
si eso perdiera información (diarios distintos de "OD" o justificantes propios).
"""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

from apps.core.rls import (
    FUNCTION_SEARCH_PATH,
    enable_company_rls,
    restrict_app_update_to_columns,
    revoke_from_app_role,
)

JOURNAL = "accounting_journal"

JOURNAL_GUARD = f"""
CREATE FUNCTION accounting_journal_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF NEW.code IS DISTINCT FROM OLD.code
       OR NEW.company_id IS DISTINCT FROM OLD.company_id
       OR NEW.id IS DISTINCT FROM OLD.id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'El código, la empresa, el id y la creación de un diario no cambian'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_journal_guard BEFORE UPDATE ON {JOURNAL}
    FOR EACH ROW EXECUTE FUNCTION accounting_journal_guard();
"""

JOURNAL_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_journal_guard ON {JOURNAL};
DROP FUNCTION IF EXISTS accounting_journal_guard();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0009_entry_line_count_max"),
        ("core", "0007_company_managers"),
    ]

    operations = [
        migrations.CreateModel(
            name="Journal",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=5, validators=[django.core.validators.RegexValidator("^[A-Z][A-Z0-9]{1,4}$", "El código del diario tiene de 2 a 5 letras mayúsculas o dígitos y empieza por letra.")], verbose_name="código")),
                ("name", models.CharField(max_length=100, verbose_name="nombre")),
                ("is_active", models.BooleanField(default=True, verbose_name="activo")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="creado")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="core.company")),
            ],
            options={
                "verbose_name": "diario",
                "verbose_name_plural": "diarios",
                "ordering": ["code"],
                "constraints": [
                    models.UniqueConstraint(fields=("company", "code"), name="journal_unique_code"),
                    models.UniqueConstraint(fields=("company", "id"), name="journal_unique_company_id"),
                    models.CheckConstraint(condition=models.Q(("code__regex", "^[A-Z][A-Z0-9]{1,4}$")), name="journal_code_format"),
                ],
            },
        ),
        enable_company_rls(JOURNAL),
        revoke_from_app_role(JOURNAL, "DELETE, TRUNCATE"),
        restrict_app_update_to_columns(JOURNAL, ("name", "is_active")),
        migrations.RunSQL(JOURNAL_GUARD, reverse_sql=JOURNAL_GUARD_REVERSE),
        migrations.AddField(
            model_name="journalentry",
            name="journal",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="accounting.journal", verbose_name="diario"),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="registration_number",
            field=models.PositiveIntegerField(null=True, verbose_name="número de registro"),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="document_reference",
            field=models.CharField(max_length=100, null=True, verbose_name="referencia del justificante"),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="document_date",
            field=models.DateField(blank=True, null=True, verbose_name="fecha del justificante"),
        ),
        migrations.AlterModelOptions(
            name="journalentry",
            options={
                "ordering": ["year", "journal_id", "sequence_number"],
                "verbose_name": "asiento",
                "verbose_name_plural": "asientos",
            },
        ),
    ]
