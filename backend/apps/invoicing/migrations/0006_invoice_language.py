"""Idioma de la factura de venta (impresión en PDF; decisión del usuario).

1. Columna ``language`` obligatoria con ``DEFAULT 'es'`` en la base. Las facturas
   existentes (también las emitidas) reciben ``es``: el ``ADD COLUMN ... DEFAULT`` de
   Postgres rellena las filas sin ejecutar triggers de fila, así que no choca con la
   inmutabilidad de las emitidas (``invoicing_invoice_guard``). El DEFAULT se queda: un
   INSERT por SQL que no indique el idioma recibe ``es``.
2. CHECK ``invoice_language_valid``: solo los idiomas de ``InvoiceLanguage`` (hoy ``es``
   y ``fr``). La lista es ampliable (el inglés llegará en una función propia): añadir un
   idioma a ``InvoiceLanguage`` hace que ``makemigrations`` genere una migración que
   sustituye este CHECK (RemoveConstraint + AddConstraint), sin tocar los datos.
3. Permiso de UPDATE de la columna para el rol de la aplicación (la tabla tiene UPDATE
   por columnas desde la 0002). Inmutable desde la emisión: ``invoicing_invoice_guard``
   ya rechaza CUALQUIER UPDATE de una factura emitida (23514), también de esta columna;
   no hace falta tocar el trigger.

Reversible sin pérdida de datos: al revertir se retira el permiso y se borra la columna;
la reversión se niega si alguna factura está en francés (se perdería el idioma).
"""

from django.db import migrations, models

from apps.core.rls import _app_role

COMPANY = "core_company"
INVOICE = "invoicing_invoice"
COLUMN = "language"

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
                    WHERE company_id = v_company.id AND {COLUMN} <> 'es') THEN
            v_found := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_found THEN
        RAISE EXCEPTION 'No se puede revertir sin perder información: hay facturas de venta en francés';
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
        ("invoicing", "0005_purchase_review_fixes"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="language",
            field=models.CharField(
                choices=[("es", "Español"), ("fr", "Français")],
                db_default="es",
                default="es",
                max_length=2,
                verbose_name="idioma",
            ),
        ),
        migrations.AddConstraint(
            model_name="invoice",
            constraint=models.CheckConstraint(
                condition=models.Q(("language__in", ["es", "fr"])),
                name="invoice_language_valid",
            ),
        ),
        migrations.RunPython(grant_column, revoke_column),
        # La última: al revertir se ejecuta la primera, con la columna aún presente.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
