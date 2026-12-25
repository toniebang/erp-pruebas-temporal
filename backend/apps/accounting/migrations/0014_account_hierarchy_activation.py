"""Jerarquía y activación de cuentas (decisiones del usuario), en ``accounting_account_guard``.

Además de lo anterior (código y empresa inmutables, padre por prefijo, sin subcuentas bajo
una cuenta con movimientos, sin pasar a "solo agrupación" con movimientos):
- Una cuenta solo se desactiva si todas sus hijas directas ya están desactivadas. Por
  recursión el subárbol entero queda inactivo, y con saldo 0 (D-016).
- No se crean subcuentas (ni se cuelga una cuenta) bajo un padre desactivado.
- Una cuenta solo se reactiva si su padre está activo.
- Una cuenta con subcuentas no puede pasar a admitir movimientos (``allows_posting``).

Bloqueos (sin carreras entre transacciones):
- Alta o cambio de padre: el trigger bloquea el padre FOR UPDATE (ya lo hacía).
- Reactivación: bloquea el padre FOR SHARE antes de comprobar que está activo.
- Desactivación: el propio UPDATE bloquea la cuenta; las altas y reactivaciones de hijas,
  que bloquean ese mismo padre, esperan o son esperadas, y la comprobación de hijas activas
  (una consulta nueva dentro del trigger) ve las ya confirmadas.

Reversible: al revertir se restaura la versión de la 0013.
"""

import importlib

from django.db import migrations

from apps.core.rls import FUNCTION_SEARCH_PATH

ACCOUNT = "accounting_account"
LINE = "accounting_journalentryline"

_m0013 = importlib.import_module("apps.accounting.migrations.0013_account_allows_posting")

ACCOUNT_GUARD_V4 = f"""
CREATE OR REPLACE FUNCTION accounting_account_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_parent_code text;
    v_parent_active boolean;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.code <> OLD.code OR NEW.company_id <> OLD.company_id) THEN
        RAISE EXCEPTION 'El código y la empresa de una cuenta no se pueden cambiar'
            USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.allows_posting AND NOT NEW.allows_posting
       AND EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.id) THEN
        RAISE EXCEPTION 'La cuenta % tiene movimientos: debe seguir admitiéndolos', NEW.code
            USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND NOT OLD.allows_posting AND NEW.allows_posting
       AND EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.id) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas: solo puede agrupar', NEW.code
            USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.is_active AND NOT NEW.is_active
       AND EXISTS (SELECT 1 FROM {ACCOUNT} WHERE parent_id = NEW.id AND is_active) THEN
        RAISE EXCEPTION 'La cuenta % tiene subcuentas activas: no se puede desactivar', NEW.code
            USING ERRCODE = '23514';
    END IF;
    IF NEW.parent_id IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id) THEN
        -- FOR UPDATE: espera a los asientos en curso sobre el padre (FOR SHARE) y a quien
        -- lo esté desactivando.
        SELECT code, is_active INTO v_parent_code, v_parent_active
          FROM {ACCOUNT} WHERE id = NEW.parent_id FOR UPDATE;
        IF v_parent_code IS NULL OR v_parent_code = NEW.code
           OR NOT starts_with(NEW.code, v_parent_code) THEN
            RAISE EXCEPTION 'El código % no empieza por el de su cuenta padre', NEW.code
                USING ERRCODE = '23514';
        END IF;
        IF EXISTS (SELECT 1 FROM {LINE} WHERE account_id = NEW.parent_id) THEN
            RAISE EXCEPTION 'La cuenta % ya tiene movimientos: no admite subcuentas', v_parent_code
                USING ERRCODE = '23514';
        END IF;
        IF NOT v_parent_active THEN
            RAISE EXCEPTION 'La cuenta % está desactivada: no admite subcuentas', v_parent_code
                USING ERRCODE = '23514';
        END IF;
    ELSIF TG_OP = 'UPDATE' AND NEW.parent_id IS NOT NULL
          AND NOT OLD.is_active AND NEW.is_active THEN
        -- FOR SHARE: espera a quien esté desactivando el padre.
        SELECT is_active INTO v_parent_active
          FROM {ACCOUNT} WHERE id = NEW.parent_id FOR SHARE;
        IF v_parent_active IS NOT TRUE THEN
            RAISE EXCEPTION 'La cuenta padre de % está desactivada: reactívala antes', NEW.code
                USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0013_account_allows_posting")]

    operations = [
        migrations.RunSQL(ACCOUNT_GUARD_V4, reverse_sql=_m0013._account_guard(allows_posting=True)),
    ]
