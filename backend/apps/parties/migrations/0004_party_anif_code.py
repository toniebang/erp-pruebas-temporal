"""Código ANIF de un tercero (respuesta del contador local, P27, 15-12-2026): el código de
la Agencia Nacional de Investigación Financiera es un identificador distinto del NIF, así
que va en un campo propio. Texto libre: su formato está POR VERIFICAR.

Columna nueva con valor por defecto vacío: no toca los datos existentes. La aplicación
puede hacer UPDATE de la columna (permiso de columna, como el resto de campos editables).

Reversible: al revertir se retira el permiso y se borra la columna. Para no perder en
silencio el dato, la reversión se niega si algún tercero tiene código ANIF.
"""

from django.db import migrations, models

from apps.core.rls import _app_role

PARTY = "parties_party"
COLUMN = "anif_code"

REVERT_GUARD = f"""
LOCK TABLE {PARTY} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {PARTY}
                    WHERE company_id = v_company.id AND {COLUMN} <> '') THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir sin perder información: hay terceros con código ANIF';
    END IF;
END;
$$;
"""


def grant_column(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'GRANT UPDATE ("{COLUMN}") ON "{PARTY}" TO {role}')


def revoke_column(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'REVOKE UPDATE ("{COLUMN}") ON "{PARTY}" FROM {role}')


class Migration(migrations.Migration):
    dependencies = [
        ("parties", "0003_party_supplier_payment_term"),
    ]

    operations = [
        migrations.AddField(
            model_name="party",
            name="anif_code",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=50, verbose_name="código ANIF"
            ),
        ),
        migrations.AddConstraint(
            model_name="party",
            constraint=models.CheckConstraint(
                condition=~models.Q(
                    ("anif_code__regex", "[[:cntrl:]\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
                ),
                name="party_anif_code_no_control",
            ),
        ),
        migrations.RunPython(grant_column, revoke_column),
        # La última: al revertir se ejecuta la primera, con la columna aún presente.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
