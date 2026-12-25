"""Fecha de entrega de la factura de venta (P30, respuestas del contador).

1. Columna ``delivery_date`` (``date``, NULL). Las facturas existentes, también las
   emitidas, quedan con NULL: ``ADD COLUMN`` sin DEFAULT no ejecuta triggers de fila, así
   que no choca con la inmutabilidad de las emitidas (``invoicing_invoice_guard``).
2. Permiso de UPDATE de la columna para el rol de la aplicación (la tabla tiene UPDATE por
   columnas desde la 0002). Inmutable desde la emisión: ``invoicing_invoice_guard`` ya
   rechaza CUALQUIER UPDATE de una factura emitida (23514), también de esta columna; no
   hace falta tocar el trigger.
3. Sin CHECK propio: la fecha puede ser anterior o posterior a la de emisión y el plazo
   máximo entre entrega y factura (15 días según el contador) solo genera un aviso, POR
   VERIFICAR (pregunta 8.1 de la segunda consulta).

Reversible sin pérdida de datos: al revertir se retira el permiso y se borra la columna;
la reversión se niega si alguna factura tiene fecha de entrega (se perdería).
"""

from django.db import migrations, models

from apps.core.rls import _app_role

COMPANY = "core_company"
INVOICE = "invoicing_invoice"
COLUMN = "delivery_date"

REVERT_GUARD = f"""
LOCK TABLE {INVOICE} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_found boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM {COMPANY} ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {INVOICE}
                    WHERE company_id = v_company.id AND {COLUMN} IS NOT NULL) THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir sin perder información: hay facturas de venta con fecha de entrega';
    END IF;
END;
$$;
"""


def grant_column(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'GRANT UPDATE ("{COLUMN}") ON "{INVOICE}" TO {role}')


def revoke_column(apps, schema_editor):
    role = _app_role(schema_editor)
    schema_editor.execute(f'REVOKE UPDATE ("{COLUMN}") ON "{INVOICE}" FROM {role}')


class Migration(migrations.Migration):
    dependencies = [
        ("invoicing", "0009_issuer_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="delivery_date",
            field=models.DateField(blank=True, null=True, verbose_name="fecha de entrega"),
        ),
        migrations.RunPython(grant_column, revoke_column),
        # La última: al revertir se ejecuta la primera, con la columna aún presente.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
