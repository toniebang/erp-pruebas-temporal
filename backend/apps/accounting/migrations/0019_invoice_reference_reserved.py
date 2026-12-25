"""Justificante reservado a las facturas de venta (función 6a, decisión del usuario).

``accounting_invoice_reference_reserved`` (constraint trigger DIFERIDO sobre los
asientos): un asiento cuyo justificante SE PARECE a un número de factura de venta solo se
confirma si una factura EMITIDA de su empresa, con ese número EXACTO, apunta a él
(``invoicing_invoice.journal_entry_id``).

"Se parece" (D-096, forma completa): tras cambiar los guiones Unicode U+2010-U+2015 y el
signo menos U+2212 por "-", quitar espacios en los extremos y pasar a mayúsculas, cumple
``^FV[-_./[:space:]]*[0-9]{4}[-_./[:space:]]*[0-9]{6,}$`` ("fv-2026-000001",
"FV 2026 000001", "FV–2026–000001", "fv2026000123"...; con separadores opcionales, "FV" y
10 o más cifras seguidas también cuenta). "FV2026-123", "FV12345", "FV-2025-7" o
"fv 2026 45" pasan. No es idéntica a la del servicio: éste aplica además NFKC (caracteres
de ancho completo, etc.) y quita cualquier espacio Unicode de los extremos, cosas que la
base no hace: ``apps.accounting.services.looks_like_invoice_reference``. La emisión inserta el asiento y
después la factura en la misma transacción: por eso la comprobación es diferida (al
confirmar; la emisión la adelanta con SET CONSTRAINTS ... IMMEDIATE). Un asiento manual
o una reversión con ese justificante se rechaza (SQLSTATE 23514).

Asientos anteriores: el trigger solo mira los asientos que se insertan desde ahora; no
revisa los existentes. No hay producción y la facturación aún no estaba en ninguna base
con datos, así que no puede haber asientos manuales previos con un justificante FV ni,
por tanto, reversiones suyas.

Fija ``app.company_id`` a la empresa del asiento para leer las facturas (RLS forzada) y
lo restaura. ``search_path`` fijo.

Depende de invoicing 0002 (la tabla de facturas): es una regla de la facturación sobre la
tabla de asientos, como ``invoicing_entry_reversal_guard``. Reversible sin pérdida de
datos (solo quita el trigger).
"""

from django.db import migrations

from apps.core.rls import FUNCTION_SEARCH_PATH

ENTRY = "accounting_journalentry"
INVOICE = "invoicing_invoice"
# Guiones Unicode U+2010-U+2015 y signo menos U+2212, que se tratan como "-".
DASHES = "".join(chr(c) for c in (*range(0x2010, 0x2016), 0x2212))
HYPHENS = "-" * len(DASHES)

FORWARD = f"""
CREATE FUNCTION accounting_invoice_reference_reserved() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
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
    ) INTO v_ok;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF NOT v_ok THEN
        RAISE EXCEPTION 'El justificante % se parece a un número de factura de venta (reservado): el asiento % no es el de una factura emitida con ese número',
            NEW.document_reference, NEW.id USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER accounting_invoice_reference_reserved
    AFTER INSERT OR UPDATE OF document_reference ON {ENTRY}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION accounting_invoice_reference_reserved();
"""

REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_invoice_reference_reserved ON {ENTRY};
DROP FUNCTION IF EXISTS accounting_invoice_reference_reserved();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0018_parties_subsidiary_ledger"),
        ("invoicing", "0002_database_guarantees"),
    ]

    operations = [migrations.RunSQL(FORWARD, reverse_sql=REVERSE)]
