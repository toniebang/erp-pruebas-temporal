"""Garantías contables en Postgres (además de las de los servicios de Python).

Errores de reglas contables con SQLSTATE 23514 (check_violation) para poder distinguirlos.
"""

from django.db import migrations

from apps.core.rls import (
    enable_company_rls,
    make_append_only,
    revoke_from_app_role,
    same_company_fk,
)

ACCOUNT = "accounting_account"
SEQUENCE = "accounting_sequence"
ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"

# Decimales por moneda según ISO 4217 (XAF 0; EUR y USD 2).
SCALE_SQL = "CASE {col} WHEN 'XAF' THEN 0 ELSE 2 END"

ACCOUNT_GUARD = f"""
CREATE FUNCTION accounting_account_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_parent_code text;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.code <> OLD.code OR NEW.company_id <> OLD.company_id) THEN
        RAISE EXCEPTION 'El código y la empresa de una cuenta no se pueden cambiar'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.parent_id IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id) THEN
        SELECT code INTO v_parent_code FROM {ACCOUNT} WHERE id = NEW.parent_id;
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
CREATE TRIGGER accounting_account_guard BEFORE INSERT OR UPDATE ON {ACCOUNT}
    FOR EACH ROW EXECUTE FUNCTION accounting_account_guard();
"""

LINE_GUARD = f"""
CREATE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_active boolean;
BEGIN
    SELECT is_active INTO v_active FROM {ACCOUNT} WHERE id = NEW.account_id;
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
CREATE TRIGGER accounting_line_guard BEFORE INSERT ON {LINE}
    FOR EACH ROW EXECUTE FUNCTION accounting_line_guard();
"""

BALANCE_CHECK = f"""
CREATE FUNCTION accounting_check_entry(p_company bigint, p_entry bigint)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_base text;
    v_lines int;
    v_debit numeric;
    v_credit numeric;
    v_bad_scale int;
    v_bad_currency int;
BEGIN
    -- Los triggers diferidos se ejecutan al confirmar, cuando la empresa activa puede
    -- haberse restaurado ya: se fija la del propio asiento para que la RLS deje ver
    -- sus líneas, y después se restaura.
    PERFORM set_config('app.company_id', p_company::text, true);
    SELECT base_currency INTO v_base FROM core_company WHERE id = p_company;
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
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);

    IF v_lines < 2 THEN
        RAISE EXCEPTION 'Asiento %: necesita al menos 2 líneas (tiene %)', p_entry, v_lines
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
END;
$$;

CREATE FUNCTION accounting_balance_trigger() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = '{ENTRY}' THEN
        PERFORM accounting_check_entry(NEW.company_id, NEW.id);
    ELSE
        PERFORM accounting_check_entry(NEW.company_id, NEW.entry_id);
    END IF;
    RETURN NULL;
END;
$$;

-- Diferidos: se comprueban al confirmar la transacción, cuando ya están todas las líneas.
CREATE CONSTRAINT TRIGGER accounting_entry_balanced AFTER INSERT ON {ENTRY}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_balance_trigger();
CREATE CONSTRAINT TRIGGER accounting_line_balanced AFTER INSERT ON {LINE}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_balance_trigger();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0001_initial"),
        ("core", "0003_auditlog_rls_append_only"),
    ]

    operations = [
        # Aislamiento por empresa.
        *(enable_company_rls(t) for t in (ACCOUNT, SEQUENCE, ENTRY, LINE)),
        # Nada apunta a otra empresa.
        same_company_fk(ACCOUNT, "parent_id", ACCOUNT),
        same_company_fk(ENTRY, "reversal_of_id", ENTRY),
        same_company_fk(LINE, "entry_id", ENTRY),
        same_company_fk(LINE, "account_id", ACCOUNT),
        # Cuentas y secuencias no se borran.
        revoke_from_app_role(ACCOUNT, "DELETE, TRUNCATE"),
        revoke_from_app_role(SEQUENCE, "DELETE, TRUNCATE"),
        # Asientos y líneas inmutables.
        *make_append_only(ENTRY),
        *make_append_only(LINE),
        migrations.RunSQL(
            ACCOUNT_GUARD,
            reverse_sql=f"""
                DROP TRIGGER IF EXISTS accounting_account_guard ON {ACCOUNT};
                DROP FUNCTION IF EXISTS accounting_account_guard();
            """,
        ),
        migrations.RunSQL(
            LINE_GUARD,
            reverse_sql=f"""
                DROP TRIGGER IF EXISTS accounting_line_guard ON {LINE};
                DROP FUNCTION IF EXISTS accounting_line_guard();
            """,
        ),
        migrations.RunSQL(
            BALANCE_CHECK,
            reverse_sql=f"""
                DROP TRIGGER IF EXISTS accounting_line_balanced ON {LINE};
                DROP TRIGGER IF EXISTS accounting_entry_balanced ON {ENTRY};
                DROP FUNCTION IF EXISTS accounting_balance_trigger();
                DROP FUNCTION IF EXISTS accounting_check_entry(bigint, bigint);
            """,
        ),
    ]
