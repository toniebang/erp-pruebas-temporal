"""Cuentas solo de agrupación: ``Account.allows_posting`` (decisión del usuario).

- Campo nuevo, ``true`` por defecto también en la base (``DEFAULT true``): las cuentas
  existentes y las creadas por SQL directo sin la columna siguen admitiendo movimientos.
- ``accounting_line_guard`` (V5): una línea de asiento en una cuenta con
  ``allows_posting = false`` se rechaza (23514), también en reversiones. Una reversión
  nunca lo necesita: las cuentas de un asiento tienen movimientos y una cuenta con
  movimientos no puede pasar a ``false`` (siguiente punto).
- ``accounting_account_guard`` (V3): una cuenta con movimientos no puede pasar a
  ``allows_posting = false``. El UPDATE espera a los asientos en curso sobre la cuenta
  (que la bloquean FOR SHARE) y el trigger ve después sus líneas confirmadas.

Reversible: al revertir se restauran las funciones anteriores y se borra la columna (las
cuentas solo de agrupación vuelven a admitir movimientos si no tienen subcuentas).
"""

import importlib

from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH

ACCOUNT = "accounting_account"
ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"

_m0008 = importlib.import_module("apps.accounting.migrations.0008_reversal_mirror_and_company_lock")

LINE_GUARD_V5 = f"""
CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_active boolean;
    v_allows_posting boolean;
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

    -- FOR SHARE: espera a quien esté creando una subcuenta, desactivando la cuenta o
    -- cambiando si admite movimientos.
    SELECT is_active, allows_posting INTO v_active, v_allows_posting
      FROM {ACCOUNT} WHERE id = NEW.account_id FOR SHARE;
    IF v_active IS NULL OR v_allows_posting IS NULL THEN
        RAISE EXCEPTION 'La cuenta % no existe en esta empresa', NEW.account_id
            USING ERRCODE = '23514';
    END IF;
    -- Sin excepción para reversiones: una cuenta con movimientos no puede dejar de
    -- admitirlos (accounting_account_guard).
    IF NOT v_allows_posting THEN
        RAISE EXCEPTION 'La cuenta % solo agrupa: no admite movimientos', NEW.account_id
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


def _account_guard(*, allows_posting: bool) -> str:
    posting_check = (
        f"""
    IF TG_OP = 'UPDATE' AND OLD.allows_posting AND NOT NEW.allows_posting
       AND EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.id) THEN
        RAISE EXCEPTION 'La cuenta % tiene movimientos: debe seguir admitiéndolos', NEW.code
            USING ERRCODE = '23514';
    END IF;"""
        if allows_posting
        else ""
    )
    return f"""
CREATE OR REPLACE FUNCTION accounting_account_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_parent_code text;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.code <> OLD.code OR NEW.company_id <> OLD.company_id) THEN
        RAISE EXCEPTION 'El código y la empresa de una cuenta no se pueden cambiar'
            USING ERRCODE = '23514';
    END IF;{posting_check}
    IF NEW.parent_id IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id) THEN
        -- FOR UPDATE: espera a los asientos en curso sobre el padre (FOR SHARE).
        SELECT code INTO v_parent_code FROM {ACCOUNT} WHERE id = NEW.parent_id FOR UPDATE;
        IF v_parent_code IS NULL OR v_parent_code = NEW.code
           OR NOT starts_with(NEW.code, v_parent_code) THEN
            RAISE EXCEPTION 'El código % no empieza por el de su cuenta padre', NEW.code
                USING ERRCODE = '23514';
        END IF;
        IF EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.parent_id) THEN
            RAISE EXCEPTION 'La cuenta % ya tiene movimientos: no admite subcuentas', v_parent_code
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0012_journal_guarantees")]

    operations = [
        migrations.AddField(
            model_name="account",
            name="allows_posting",
            field=models.BooleanField(
                db_default=True, default=True, verbose_name="admite movimientos"
            ),
        ),
        migrations.RunSQL(LINE_GUARD_V5, reverse_sql=_m0008.LINE_GUARD_V4),
        # La versión anterior (0004) se blindó con ALTER FUNCTION en la 0005: al revertir
        # se restaura con el mismo search_path fijo.
        migrations.RunSQL(
            _account_guard(allows_posting=True),
            reverse_sql=_account_guard(allows_posting=False),
        ),
    ]
