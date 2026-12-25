"""Justificante del asiento de una factura de compra (función 6b).

El asiento de una factura de compra lleva como justificante el número que puso el
PROVEEDOR (decisión del usuario). Ese número puede tener la forma reservada a las
facturas de venta de la empresa (D-090/D-096; p. ej. un proveedor que también numera
"FV-2026-000123"). ``accounting_invoice_reference_reserved`` (0019) lo rechazaba siempre
salvo que el asiento fuera el de una factura de VENTA emitida con ese número.

Desde esta migración también se acepta si el asiento es el de una factura de COMPRA
registrada de su empresa cuyo número del proveedor es exactamente ese justificante
(``invoicing_purchaseinvoice.journal_entry_id``). Un asiento manual o una reversión con
esa forma se sigue rechazando igual. La regla de "se parece" no cambia.

Reversible sin pérdida de datos: al revertir se restaura la función de la 0019. Depende
de invoicing 0004 (lee la tabla de facturas de compra).
"""

from django.db import migrations

from apps.core.rls import FUNCTION_SEARCH_PATH

ENTRY = "accounting_journalentry"
INVOICE = "invoicing_invoice"
PURCHASE = "invoicing_purchaseinvoice"
DASHES = "".join(chr(c) for c in (*range(0x2010, 0x2016), 0x2212))
HYPHENS = "-" * len(DASHES)


def _function(with_purchases: bool) -> str:
    purchase_clause = (
        f"""
        OR EXISTS (
            SELECT 1 FROM {PURCHASE}
             WHERE company_id = NEW.company_id AND journal_entry_id = NEW.id
               AND status = 'registered' AND supplier_invoice_number = NEW.document_reference
        )"""
        if with_purchases
        else ""
    )
    return f"""
CREATE OR REPLACE FUNCTION accounting_invoice_reference_reserved() RETURNS trigger
LANGUAGE plpgsql SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text;
    v_ok boolean;
BEGIN
    IF upper(btrim(translate(NEW.document_reference, '{DASHES}', '{HYPHENS}')))
       !~ '^FV[-_./[:space:]]*[0-9]{{4}}[-_./[:space:]]*[0-9]{{6,}}$' THEN
        RETURN NULL;
    END IF;
    v_prev := current_setting('app.company_id', true);
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT EXISTS (
        SELECT 1 FROM {INVOICE}
         WHERE company_id = NEW.company_id AND journal_entry_id = NEW.id
           AND status = 'issued' AND number = NEW.document_reference
    ){purchase_clause} INTO v_ok;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF NOT v_ok THEN
        RAISE EXCEPTION 'El justificante % se parece a un número de factura de venta (reservado): el asiento % no es el de una factura emitida con ese número',
            NEW.document_reference, NEW.id USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0019_invoice_reference_reserved"),
        ("invoicing", "0004_purchase_guarantees"),
    ]

    operations = [migrations.RunSQL(_function(True), reverse_sql=_function(False))]
