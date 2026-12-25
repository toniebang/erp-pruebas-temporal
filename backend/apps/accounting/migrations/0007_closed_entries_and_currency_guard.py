"""Asientos cerrados, reversiones en cuentas desactivadas y moneda base inmutable.

1. ``accounting_line_guard`` (BEFORE INSERT de línea):
   - Asiento cerrado: la línea debe tener line_no en 1..line_count del asiento. Con la
     unicidad (company, entry, line_no) no se pueden añadir líneas a un asiento ya
     contabilizado, ni en la misma transacción ni en otra posterior.
   - Las reversiones quedan exentas de "cuenta activa" (decisión del usuario, opción a),
     pero solo en cuentas que ya estaban en el asiento revertido. "Sin subcuentas" se
     sigue exigiendo siempre.
2. ``accounting_check_entry`` (diferida, al confirmar): el asiento tiene exactamente
   line_count líneas. Además bloquea la empresa FOR SHARE antes de leer su moneda base,
   para que un cambio de moneda concurrente no se cruce con el asiento.
3. ``accounting_company_currency_guard`` (BEFORE UPDATE en core_company): no se puede
   cambiar la moneda base de una empresa que ya tiene asientos.

Todas con search_path fijo (ver apps/core/rls.py).
"""

from django.db import migrations

from apps.core.rls import FUNCTION_SEARCH_PATH

ACCOUNT = "accounting_account"
ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"
COMPANY = "core_company"
SCALE_SQL = "CASE {col} WHEN 'XAF' THEN 0 ELSE 2 END"

# ---------------------------------------------------------------- accounting_line_guard

LINE_GUARD_V3 = f"""
CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_active boolean;
    v_line_count int;
    v_reversal_of bigint;
BEGIN
    -- El asiento se inserta antes que sus líneas: aquí ya es visible (misma empresa,
    -- RLS). Si no se encuentra, la FK compuesta (company_id, entry_id) rechaza la fila.
    SELECT line_count, reversal_of_id INTO v_line_count, v_reversal_of
      FROM {ENTRY} WHERE id = NEW.entry_id AND company_id = NEW.company_id;
    IF v_line_count IS NOT NULL AND (NEW.line_no < 1 OR NEW.line_no > v_line_count) THEN
        RAISE EXCEPTION 'El asiento % está cerrado: solo admite las líneas 1 a % (línea %)',
            NEW.entry_id, v_line_count, NEW.line_no USING ERRCODE = '23514';
    END IF;

    -- FOR SHARE: espera a quien esté creando una subcuenta o desactivando la cuenta.
    SELECT is_active INTO v_active FROM {ACCOUNT} WHERE id = NEW.account_id FOR SHARE;
    IF v_active IS NULL THEN
        RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    -- Una reversión anula un asiento ya registrado: puede usar una cuenta desactivada
    -- después, siempre que esa cuenta esté en el asiento que revierte.
    IF NOT v_active AND NOT (
        v_reversal_of IS NOT NULL AND EXISTS (
            SELECT 1 FROM {LINE}
             WHERE company_id = NEW.company_id
               AND entry_id = v_reversal_of
               AND account_id = NEW.account_id
        )
    ) THEN
        RAISE EXCEPTION 'La cuenta % está desactivada', NEW.account_id USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.account_id) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas: no admite movimientos', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
"""

# Versión de la 0004 (con search_path fijo, como la dejó la 0005), para revertir.
LINE_GUARD_V2 = f"""
CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_active boolean;
BEGIN
    -- FOR SHARE: espera a quien esté creando una subcuenta o desactivando la cuenta.
    SELECT is_active INTO v_active FROM {ACCOUNT} WHERE id = NEW.account_id FOR SHARE;
    IF v_active IS NULL THEN
        RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    IF NOT v_active THEN
        RAISE EXCEPTION 'La cuenta % está desactivada', NEW.account_id USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.account_id) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas: no admite movimientos', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
"""

# --------------------------------------------------------------- accounting_check_entry


def _check_entry(closed: bool) -> str:
    """closed=True: versión nueva (line_count y bloqueo de la empresa); False: la de 0002."""
    lock = " FOR SHARE" if closed else ""
    declare = "    v_expected int;\n" if closed else ""
    read_expected = (
        f"    SELECT line_count INTO v_expected FROM {ENTRY} WHERE id = p_entry;\n" if closed else ""
    )
    check_expected = (
        """    IF v_lines <> v_expected THEN
        RAISE EXCEPTION 'Asiento %: tiene % líneas y declara %', p_entry, v_lines, v_expected
            USING ERRCODE = '23514';
    END IF;
"""
        if closed
        else ""
    )
    return f"""
CREATE OR REPLACE FUNCTION accounting_check_entry(p_company bigint, p_entry bigint)
RETURNS void LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_base text;
    v_lines int;
{declare}    v_debit numeric;
    v_credit numeric;
    v_bad_scale int;
    v_bad_currency int;
BEGIN
    -- Los triggers diferidos se ejecutan al confirmar, cuando la empresa activa puede
    -- haberse restaurado ya: se fija la del propio asiento para que la RLS deje ver
    -- sus líneas, y después se restaura.
    PERFORM set_config('app.company_id', p_company::text, true);
    SELECT base_currency INTO v_base FROM {COMPANY} WHERE id = p_company{lock};
{read_expected}    SELECT count(*),
           coalesce(sum(debit), 0),
           coalesce(sum(credit), 0),
           count(*) FILTER (
               WHERE debit <> round(debit, {SCALE_SQL.format(col="v_base")})
                  OR credit <> round(credit, {SCALE_SQL.format(col="v_base")})
                  OR amount_currency <> round(amount_currency, {SCALE_SQL.format(col="currency")})
           ),
           count(*) FILTER (WHERE currency = v_base)
      INTO v_lines, v_debit, v_credit, v_bad_scale, v_bad_currency
      FROM {LINE} WHERE entry_id = p_entry;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);

    IF v_lines < 2 THEN
        RAISE EXCEPTION 'Asiento %: necesita al menos 2 líneas (tiene %)', p_entry, v_lines
            USING ERRCODE = '23514';
    END IF;
{check_expected}    IF v_debit <> v_credit THEN
        RAISE EXCEPTION 'Asiento %: descuadrado (Debe %, Haber %)', p_entry, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;
    IF v_bad_scale > 0 THEN
        RAISE EXCEPTION 'Asiento %: importes con más decimales de los que admite la moneda',
            p_entry USING ERRCODE = '23514';
    END IF;
    IF v_bad_currency > 0 THEN
        RAISE EXCEPTION 'Asiento %: la moneda extranjera no puede ser la moneda base', p_entry
            USING ERRCODE = '23514';
    END IF;
END;
$$;
"""


# ---------------------------------------------------- accounting_company_currency_guard

# Sin SECURITY DEFINER: la RLS de los asientos está FORZADA, así que también se aplica al
# dueño de la función; ejecutarla como dueño no permitiría ver los asientos. Se usa el
# mismo patrón que los triggers diferidos: fijar app.company_id a la empresa que se
# modifica, consultar y restaurar el valor anterior.
COMPANY_CURRENCY_GUARD = f"""
CREATE FUNCTION accounting_company_currency_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text;
    v_has_entries boolean;
BEGIN
    IF NEW.base_currency IS NOT DISTINCT FROM OLD.base_currency THEN
        RETURN NEW;
    END IF;
    v_prev := current_setting('app.company_id', true);
    PERFORM set_config('app.company_id', OLD.id::text, true);
    SELECT EXISTS (SELECT 1 FROM {ENTRY} WHERE company_id = OLD.id) INTO v_has_entries;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_has_entries THEN
        RAISE EXCEPTION 'La empresa % ya tiene asientos: no se puede cambiar su moneda base',
            OLD.id USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_company_currency_guard BEFORE UPDATE ON {COMPANY}
    FOR EACH ROW EXECUTE FUNCTION accounting_company_currency_guard();
"""

COMPANY_CURRENCY_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_company_currency_guard ON {COMPANY};
DROP FUNCTION IF EXISTS accounting_company_currency_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0006_line_count_and_company_unique")]

    operations = [
        migrations.RunSQL(LINE_GUARD_V3, reverse_sql=LINE_GUARD_V2),
        migrations.RunSQL(_check_entry(closed=True), reverse_sql=_check_entry(closed=False)),
        migrations.RunSQL(COMPANY_CURRENCY_GUARD, reverse_sql=COMPANY_CURRENCY_GUARD_REVERSE),
    ]
