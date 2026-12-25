"""Reversiones espejo, bloqueo de la empresa al insertar asientos y fallar cerrado.

1. ``accounting_check_entry`` (diferida): si el asiento es una reversión, la base exige
   que sea el espejo exacto del original: mismo número de líneas y, línea a línea,
   misma cuenta, moneda, importe en moneda y tipo de cambio, con Debe y Haber
   intercambiados; el original no es a su vez una reversión; la fecha no es anterior.
   Además falla si el asiento no se encuentra y compara con IS DISTINCT FROM.
2. ``accounting_entry_company_lock`` (BEFORE INSERT de asiento): bloquea la empresa
   FOR SHARE, como hace el servicio, para que un cambio de moneda base por SQL directo
   espere a los asientos en curso (y su trigger los vea). Orden: empresa -> cuentas
   (las cuentas se bloquean al insertar las líneas, que van después del asiento).
3. ``accounting_line_guard``: falla cerrado si el asiento de la línea no se encuentra
   (antes lo dejaba en manos de la FK compuesta). SQLSTATE 23503 (foreign_key_violation),
   que es lo que significa: la línea apunta a un asiento que no existe en su empresa.
"""

import importlib

from django.db import migrations

from apps.core.rls import FUNCTION_SEARCH_PATH

ACCOUNT = "accounting_account"
ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"
COMPANY = "core_company"
SCALE_SQL = "CASE {col} WHEN 'XAF' THEN 0 ELSE 2 END"

_m0007 = importlib.import_module(
    "apps.accounting.migrations.0007_closed_entries_and_currency_guard"
)

LINE_GUARD_V4 = f"""
CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_active boolean;
    v_line_count int;
    v_reversal_of bigint;
BEGIN
    -- El asiento se inserta antes que sus líneas y es de la misma empresa (RLS).
    SELECT line_count, reversal_of_id INTO v_line_count, v_reversal_of
      FROM {ENTRY} WHERE id = NEW.entry_id AND company_id = NEW.company_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El asiento % no existe en esta empresa', NEW.entry_id
            USING ERRCODE = '23503';
    END IF;
    IF NEW.line_no < 1 OR NEW.line_no > v_line_count THEN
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

CHECK_ENTRY_V3 = f"""
CREATE OR REPLACE FUNCTION accounting_check_entry(p_company bigint, p_entry bigint)
RETURNS void LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_base text;
    v_lines int;
    v_expected int;
    v_date date;
    v_reversal_of bigint;
    v_orig_count int;
    v_orig_date date;
    v_orig_reversal_of bigint;
    v_not_mirror boolean := false;
    v_debit numeric;
    v_credit numeric;
    v_bad_scale int;
    v_bad_currency int;
BEGIN
    -- Los triggers diferidos se ejecutan al confirmar, cuando la empresa activa puede
    -- haberse restaurado ya: se fija la del propio asiento para que la RLS deje ver
    -- sus líneas (y las del original, de la misma empresa por la FK compuesta).
    PERFORM set_config('app.company_id', p_company::text, true);
    SELECT base_currency INTO v_base FROM {COMPANY} WHERE id = p_company FOR SHARE;
    SELECT line_count, date, reversal_of_id INTO v_expected, v_date, v_reversal_of
      FROM {ENTRY} WHERE id = p_entry AND company_id = p_company;
    IF NOT FOUND THEN
        PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
        RAISE EXCEPTION 'Asiento %: no existe en la empresa %', p_entry, p_company
            USING ERRCODE = '23514';
    END IF;
    SELECT count(*),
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

    IF v_reversal_of IS NOT NULL THEN
        SELECT line_count, date, reversal_of_id
          INTO v_orig_count, v_orig_date, v_orig_reversal_of
          FROM {ENTRY} WHERE id = v_reversal_of AND company_id = p_company;
        -- Espejo: las líneas del original con Debe y Haber intercambiados son
        -- exactamente las de la reversión (EXCEPT en ambos sentidos; trata NULL = NULL).
        SELECT EXISTS (
                   SELECT line_no, account_id, credit, debit,
                          currency, amount_currency, exchange_rate
                     FROM {LINE} WHERE entry_id = v_reversal_of
                   EXCEPT
                   SELECT line_no, account_id, debit, credit,
                          currency, amount_currency, exchange_rate
                     FROM {LINE} WHERE entry_id = p_entry
               )
            OR EXISTS (
                   SELECT line_no, account_id, debit, credit,
                          currency, amount_currency, exchange_rate
                     FROM {LINE} WHERE entry_id = p_entry
                   EXCEPT
                   SELECT line_no, account_id, credit, debit,
                          currency, amount_currency, exchange_rate
                     FROM {LINE} WHERE entry_id = v_reversal_of
               )
          INTO v_not_mirror;
    END IF;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);

    IF v_lines < 2 THEN
        RAISE EXCEPTION 'Asiento %: necesita al menos 2 líneas (tiene %)', p_entry, v_lines
            USING ERRCODE = '23514';
    END IF;
    IF v_lines IS DISTINCT FROM v_expected THEN
        RAISE EXCEPTION 'Asiento %: tiene % líneas y declara %', p_entry, v_lines, v_expected
            USING ERRCODE = '23514';
    END IF;
    IF v_debit <> v_credit THEN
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
    IF v_reversal_of IS NOT NULL THEN
        IF v_orig_count IS NULL THEN
            RAISE EXCEPTION 'Asiento %: el asiento revertido % no existe', p_entry, v_reversal_of
                USING ERRCODE = '23514';
        END IF;
        IF v_orig_reversal_of IS NOT NULL THEN
            RAISE EXCEPTION 'Asiento %: el asiento % ya es una reversión; no se puede revertir',
                p_entry, v_reversal_of USING ERRCODE = '23514';
        END IF;
        IF v_date < v_orig_date THEN
            RAISE EXCEPTION 'Asiento %: la reversión no puede ser anterior al original (%)',
                p_entry, v_orig_date USING ERRCODE = '23514';
        END IF;
        IF v_lines IS DISTINCT FROM v_orig_count OR v_not_mirror THEN
            RAISE EXCEPTION 'Asiento %: no es el espejo exacto del asiento %',
                p_entry, v_reversal_of USING ERRCODE = '23514';
        END IF;
    END IF;
END;
$$;
"""

ENTRY_COMPANY_LOCK = f"""
CREATE FUNCTION accounting_entry_company_lock() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
BEGIN
    -- Igual que el servicio: los asientos de una empresa no se esperan entre sí, pero un
    -- cambio de su moneda base (UPDATE) espera a que terminen y después los ve.
    PERFORM 1 FROM {COMPANY} WHERE id = NEW.company_id FOR SHARE;
    RETURN NEW;
END;
$$;
-- Su nombre lo ordena antes que accounting_entry_number_guard: primero la empresa.
CREATE TRIGGER accounting_entry_company_lock BEFORE INSERT ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_company_lock();
"""

ENTRY_COMPANY_LOCK_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_entry_company_lock ON {ENTRY};
DROP FUNCTION IF EXISTS accounting_entry_company_lock();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0007_closed_entries_and_currency_guard")]

    operations = [
        migrations.RunSQL(LINE_GUARD_V4, reverse_sql=_m0007.LINE_GUARD_V3),
        migrations.RunSQL(CHECK_ENTRY_V3, reverse_sql=_m0007._check_entry(closed=True)),
        migrations.RunSQL(ENTRY_COMPANY_LOCK, reverse_sql=ENTRY_COMPANY_LOCK_REVERSE),
    ]
