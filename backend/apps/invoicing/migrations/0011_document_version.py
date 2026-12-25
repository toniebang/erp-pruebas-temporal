"""Control de concurrencia optimista de los borradores de facturas de venta y de compra
(hallazgo menor 5 de la revisión de seguridad de la F6).

1. Columna ``version`` (entero, NOT NULL, DEFAULT 1 también en la base) en
   ``invoicing_invoice`` e ``invoicing_purchaseinvoice``. Las filas existentes, también
   las emitidas o registradas, quedan con 1: ``ADD COLUMN`` con DEFAULT constante no
   reescribe la tabla ni ejecuta triggers de fila, así que no choca con la inmutabilidad
   (``invoicing_invoice_guard``, ``invoicing_purchase_invoice_guard``).
2. CHECK ``version >= 1``.
3. Permiso de UPDATE de la columna para el rol de la aplicación (las dos tablas tienen
   UPDATE por columnas desde 0002 y 0004).
4. Trigger ``invoicing_*_version_guard`` (BEFORE INSERT OR UPDATE): una fila se crea con
   la versión 1 y cada UPDATE la deja igual o la sube exactamente en 1. Así nadie con el
   rol de la aplicación puede bajar ni saltar la versión (por ejemplo, devolverla a un
   valor antiguo para que un cliente desfasado vuelva a "coincidir"). Que SUBA en cada
   cambio lo garantizan los servicios, con la factura bloqueada (``FOR NO KEY UPDATE``);
   no se exige en la base porque los cambios de líneas no actualizan la fila de la
   factura por sí solos. Los triggers se ejecutan por orden de nombre: el guarda general
   (``..._guard``) va antes y ya rechaza todo UPDATE de una factura emitida o registrada.

Reversible: retira triggers, permisos, CHECK y columnas. Al revertir se pierde el valor
de ``version``, que es solo un testigo técnico de concurrencia sin significado contable
ni de negocio (decisión técnica); ningún otro dato se toca.
"""

from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, _app_role

TABLES = ("invoicing_invoice", "invoicing_purchaseinvoice")
COLUMN = "version"

GUARD = f"""
CREATE FUNCTION invoicing_document_version_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.version IS DISTINCT FROM 1 THEN
            RAISE EXCEPTION 'Una factura se crea con la versión 1' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.version IS DISTINCT FROM OLD.version
          AND NEW.version IS DISTINCT FROM OLD.version + 1 THEN
        RAISE EXCEPTION 'La versión de una factura solo sube de uno en uno'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER invoicing_invoice_version_guard BEFORE INSERT OR UPDATE ON invoicing_invoice
    FOR EACH ROW EXECUTE FUNCTION invoicing_document_version_guard();
CREATE TRIGGER invoicing_purchase_invoice_version_guard
    BEFORE INSERT OR UPDATE ON invoicing_purchaseinvoice
    FOR EACH ROW EXECUTE FUNCTION invoicing_document_version_guard();
"""  # noqa: S608 - solo se interpola la constante FUNCTION_SEARCH_PATH.

UNDO_GUARD = """
DROP TRIGGER IF EXISTS invoicing_purchase_invoice_version_guard ON invoicing_purchaseinvoice;
DROP TRIGGER IF EXISTS invoicing_invoice_version_guard ON invoicing_invoice;
DROP FUNCTION IF EXISTS invoicing_document_version_guard();
"""


def grant_column(apps, schema_editor):
    role = _app_role(schema_editor)
    for table in TABLES:
        schema_editor.execute(f'GRANT UPDATE ("{COLUMN}") ON "{table}" TO {role}')


def revoke_column(apps, schema_editor):
    role = _app_role(schema_editor)
    for table in TABLES:
        schema_editor.execute(f'REVOKE UPDATE ("{COLUMN}") ON "{table}" FROM {role}')


class Migration(migrations.Migration):
    dependencies = [
        ("invoicing", "0010_invoice_delivery_date"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="version",
            field=models.PositiveIntegerField(db_default=1, default=1, verbose_name="versión"),
        ),
        migrations.AddField(
            model_name="purchaseinvoice",
            name="version",
            field=models.PositiveIntegerField(db_default=1, default=1, verbose_name="versión"),
        ),
        migrations.AddConstraint(
            model_name="invoice",
            constraint=models.CheckConstraint(
                condition=models.Q(("version__gte", 1)), name="invoice_version_positive"
            ),
        ),
        migrations.AddConstraint(
            model_name="purchaseinvoice",
            constraint=models.CheckConstraint(
                condition=models.Q(("version__gte", 1)), name="purchase_invoice_version_positive"
            ),
        ),
        migrations.RunPython(grant_column, revoke_column),
        migrations.RunSQL(GUARD, reverse_sql=UNDO_GUARD),
    ]
