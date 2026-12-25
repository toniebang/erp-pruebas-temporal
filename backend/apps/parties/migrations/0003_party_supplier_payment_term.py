"""Plazo de pago como proveedor de un tercero (función 6b, decisión del usuario):
``supplier_payment_term_days``. Lo usan las facturas de compra para calcular el
vencimiento; ``payment_term_days`` sigue siendo el plazo como cliente (no se renombra).

Columna nueva, nullable y sin valor por defecto: no toca los datos existentes. CHECK de
rango (0 a 999 días, como el plazo de cliente). La aplicación puede hacer UPDATE de la
columna (permiso de columna, como el resto de campos editables).

Reversible: al revertir se retira el permiso y se borra la columna. Para no perder en
silencio el plazo de los terceros que lo tengan, la reversión se niega si algún tercero
tiene plazo como proveedor.
"""

from django.db import migrations, models

from apps.core.rls import _app_role

PARTY = "parties_party"
COLUMN = "supplier_payment_term_days"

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
                    WHERE company_id = v_company.id AND {COLUMN} IS NOT NULL) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir sin perder información: hay terceros con plazo de pago como proveedor';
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
        ("parties", "0002_party_payment_term"),
    ]

    operations = [
        migrations.AddField(
            model_name="party",
            name="supplier_payment_term_days",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="plazo de pago como proveedor (días)"
            ),
        ),
        migrations.AddConstraint(
            model_name="party",
            constraint=models.CheckConstraint(
                condition=models.Q(("supplier_payment_term_days__isnull", True))
                | models.Q(
                    ("supplier_payment_term_days__gte", 0),
                    ("supplier_payment_term_days__lte", 999),
                ),
                name="party_supplier_payment_term_range",
            ),
        ),
        migrations.RunPython(grant_column, revoke_column),
        # La última: al revertir se ejecuta la primera, con la columna aún presente.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
