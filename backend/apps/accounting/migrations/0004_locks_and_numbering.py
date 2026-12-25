"""Bloqueos contra carreras y numeración correlativa garantizada por Postgres.

1. Carrera "asiento en una cuenta" frente a "crear una subcuenta suya": los triggers
   bloquean la cuenta (FOR SHARE al contabilizar, FOR UPDATE al colgarle una subcuenta)
   y comprueban después, con lo ya confirmado por la otra transacción.
2. Numeración: la secuencia solo avanza de uno en uno; un asiento debe llevar el número
   que la secuencia acaba de dar (y el año de su fecha); y al confirmar, todo número
   dado por la secuencia debe tener su asiento (sin huecos).
"""

from django.db import migrations

ACCOUNT = "accounting_account"
SEQUENCE = "accounting_sequence"
ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"
ENTRY_PREFIX = "journal_entry:"

ACCOUNT_GUARD_V2 = f"""
CREATE OR REPLACE FUNCTION accounting_account_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_parent_code text;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.code <> OLD.code OR NEW.company_id <> OLD.company_id) THEN
        RAISE EXCEPTION 'El código y la empresa de una cuenta no se pueden cambiar'
            USING ERRCODE = '23514';
    END IF;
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

LINE_GUARD_V2 = f"""
CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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

# Versión anterior de las dos funciones (para revertir la migración).
ACCOUNT_GUARD_V1 = ACCOUNT_GUARD_V2.replace(
    "WHERE id = NEW.parent_id FOR UPDATE;", "WHERE id = NEW.parent_id;"
)
LINE_GUARD_V1 = LINE_GUARD_V2.replace(
    "WHERE id = NEW.account_id FOR SHARE;", "WHERE id = NEW.account_id;"
)

NUMBERING = f"""
CREATE FUNCTION accounting_sequence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.last_value <> 1 THEN
        RAISE EXCEPTION 'Una secuencia nueva empieza en 1' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.company_id <> OLD.company_id OR NEW.key <> OLD.key
                             OR NEW.last_value <> OLD.last_value + 1) THEN
        RAISE EXCEPTION 'Una secuencia solo puede avanzar de uno en uno'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_sequence_guard BEFORE INSERT OR UPDATE ON {SEQUENCE}
    FOR EACH ROW EXECUTE FUNCTION accounting_sequence_guard();

CREATE FUNCTION accounting_entry_number_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_last bigint;
BEGIN
    IF NEW.year <> extract(year FROM NEW.date) THEN
        RAISE EXCEPTION 'El año del número (%) no coincide con la fecha (%)', NEW.year, NEW.date
            USING ERRCODE = '23514';
    END IF;
    SELECT last_value INTO v_last FROM {SEQUENCE}
     WHERE company_id = NEW.company_id AND key = '{ENTRY_PREFIX}' || NEW.year;
    IF v_last IS NULL OR NEW.sequence_number <> v_last THEN
        RAISE EXCEPTION 'El número % no es el que acaba de asignar la secuencia',
            NEW.sequence_number USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_entry_number_guard BEFORE INSERT ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_number_guard();

-- Al confirmar: el último número dado por una serie de asientos tiene su asiento.
CREATE FUNCTION accounting_sequence_used() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_exists boolean;
BEGIN
    IF NOT starts_with(NEW.key, '{ENTRY_PREFIX}') THEN
        RETURN NULL;
    END IF;
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT EXISTS (
        SELECT 1 FROM {ENTRY}
         WHERE company_id = NEW.company_id
           AND year = substr(NEW.key, length('{ENTRY_PREFIX}') + 1)::int
           AND sequence_number = NEW.last_value
    ) INTO v_exists;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF NOT v_exists THEN
        RAISE EXCEPTION 'Serie %: el número % se asignó sin asiento (hueco)',
            NEW.key, NEW.last_value USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER accounting_sequence_used AFTER INSERT OR UPDATE ON {SEQUENCE}
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION accounting_sequence_used();
"""

NUMBERING_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_sequence_used ON {SEQUENCE};
DROP FUNCTION IF EXISTS accounting_sequence_used();
DROP TRIGGER IF EXISTS accounting_entry_number_guard ON {ENTRY};
DROP FUNCTION IF EXISTS accounting_entry_number_guard();
DROP TRIGGER IF EXISTS accounting_sequence_guard ON {SEQUENCE};
DROP FUNCTION IF EXISTS accounting_sequence_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0003_foreign_currency_check_not_null")]

    operations = [
        migrations.RunSQL(ACCOUNT_GUARD_V2, reverse_sql=ACCOUNT_GUARD_V1),
        migrations.RunSQL(LINE_GUARD_V2, reverse_sql=LINE_GUARD_V1),
        migrations.RunSQL(NUMBERING, reverse_sql=NUMBERING_REVERSE),
    ]
