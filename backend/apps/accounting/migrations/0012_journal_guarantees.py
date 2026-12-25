"""Diarios (3/3), número de registro, fechas y justificante: garantías en Postgres.

1. ``journal``, ``registration_number`` y ``document_reference`` obligatorios; CHECK
   ``entry_document_reference`` (al menos un carácter que no sea espacio) y
   ``entry_registration_positive``; FK compuesta (company_id, journal_id).
2. Numeración por empresa, diario y año: la única (company, year, sequence_number) se
   sustituye por (company, journal, year, sequence_number);
   ``accounting_entry_number_guard`` busca la serie ``journal_entry:{journal_id}:{año}``
   y ``accounting_sequence_used`` comprueba al confirmar que el último número de cada
   serie tiene su asiento en ese diario (y rechaza series de asientos con otro formato).
3. Número de registro (decisión del usuario; la norma que lo exigiría está POR
   VERIFICAR): única (company, registration_number); el número de guarda exige que sea
   el que acaba de dar la secuencia ``entry_registration`` y además max + 1 de los
   asientos de la empresa; ``accounting_sequence_used`` exige al confirmar que el último
   número dado tiene su asiento (sin huecos). Inmutable como todo el asiento.
4. ``accounting_entry_guard`` (BEFORE INSERT de asiento; por nombre va después de
   ``accounting_entry_company_lock`` y antes de ``accounting_entry_number_guard``):
   - Fecha del asiento y del justificante no posteriores a hoy en Africa/Malabo
     (``now()``: inicio de la transacción, igual que el servicio). La zona debe
     coincidir con ``settings.TIME_ZONE`` (lo comprueba una prueba).
   - El diario existe en la empresa (si no, 23503) y se bloquea FOR SHARE (desactivarlo
     espera a los asientos en curso); si está desactivado, solo se admiten reversiones.
   - Reversión: mismo diario que el original. Su justificante es propio (decisión del
     usuario): no se compara con el del original.

DESPLIEGUE: con la aplicación parada (ver backend/README.md y la 0010).

Reversible solo si no se pierde información: la última operación (la primera al
revertir) se niega si hay diarios distintos de "OD" o asientos con justificante propio.
"""

import django.db.models.deletion
from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, same_company_fk

ENTRY = "accounting_journalentry"
SEQUENCE = "accounting_sequence"
JOURNAL = "accounting_journal"
ENTRY_PREFIX = "journal_entry:"
REGISTRATION_KEY = "entry_registration"
# Debe coincidir con settings.TIME_ZONE (tests/accounting/test_dates_documents.py).
TIME_ZONE = "Africa/Malabo"
LEGACY_DOCUMENT_REFERENCE = "Sin justificante (asiento anterior a los diarios)"

# ------------------------------------------------------------- numeración por diario

NUMBER_GUARD_V2 = f"""
CREATE OR REPLACE FUNCTION accounting_entry_number_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_last bigint;
    v_registration bigint;
    v_next bigint;
BEGIN
    IF NEW.year <> extract(year FROM NEW.date) THEN
        RAISE EXCEPTION 'El año del número (%) no coincide con la fecha (%)', NEW.year, NEW.date
            USING ERRCODE = '23514';
    END IF;

    -- Número de registro: el que acaba de dar la secuencia de la empresa y, además, el
    -- siguiente al mayor ya registrado (la secuencia bloqueada serializa a los demás).
    SELECT last_value INTO v_registration FROM {SEQUENCE}
     WHERE company_id = NEW.company_id AND key = '{REGISTRATION_KEY}';
    SELECT coalesce(max(registration_number), 0) + 1 INTO v_next FROM {ENTRY}
     WHERE company_id = NEW.company_id;
    IF v_registration IS NULL OR NEW.registration_number IS DISTINCT FROM v_registration
       OR NEW.registration_number IS DISTINCT FROM v_next THEN
        RAISE EXCEPTION 'El número de registro % no es el siguiente (%)',
            NEW.registration_number, v_next USING ERRCODE = '23514';
    END IF;

    SELECT last_value INTO v_last FROM {SEQUENCE}
     WHERE company_id = NEW.company_id
       AND key = '{ENTRY_PREFIX}' || NEW.journal_id || ':' || NEW.year;
    IF v_last IS NULL OR NEW.sequence_number <> v_last THEN
        RAISE EXCEPTION 'El número % no es el que acaba de asignar la secuencia',
            NEW.sequence_number USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
"""

# Versión de la 0004 (con el search_path que le fijó la 0005), para revertir.
NUMBER_GUARD_V1 = f"""
CREATE OR REPLACE FUNCTION accounting_entry_number_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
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
"""

SEQUENCE_USED_V2 = f"""
CREATE OR REPLACE FUNCTION accounting_sequence_used() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_journal bigint;
    v_year int;
    v_exists boolean;
BEGIN
    IF NEW.key = '{REGISTRATION_KEY}' THEN
        PERFORM set_config('app.company_id', NEW.company_id::text, true);
        SELECT EXISTS (
            SELECT 1 FROM {ENTRY}
             WHERE company_id = NEW.company_id AND registration_number = NEW.last_value
        ) INTO v_exists;
        PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
        IF NOT v_exists THEN
            RAISE EXCEPTION 'Número de registro % asignado sin asiento (hueco)', NEW.last_value
                USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    IF NOT starts_with(NEW.key, '{ENTRY_PREFIX}') THEN
        RETURN NULL;
    END IF;
    -- Falla cerrado: una serie de asientos con otro formato no tiene asientos posibles.
    IF NEW.key !~ '^{ENTRY_PREFIX}[0-9]{{1,18}}:[0-9]{{1,4}}$' THEN
        RAISE EXCEPTION 'Serie % no válida: se espera {ENTRY_PREFIX}<diario>:<año>', NEW.key
            USING ERRCODE = '23514';
    END IF;
    v_journal := split_part(NEW.key, ':', 2)::bigint;
    v_year := split_part(NEW.key, ':', 3)::int;
    PERFORM set_config('app.company_id', NEW.company_id::text, true);
    SELECT EXISTS (
        SELECT 1 FROM {ENTRY}
         WHERE company_id = NEW.company_id
           AND journal_id = v_journal
           AND year = v_year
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
"""

SEQUENCE_USED_V1 = f"""
CREATE OR REPLACE FUNCTION accounting_sequence_used() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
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
"""

# ---------------------------------------------------- diario, fechas y justificante

ENTRY_GUARD = f"""
CREATE FUNCTION accounting_entry_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_today date := (now() AT TIME ZONE '{TIME_ZONE}')::date;
    v_active boolean;
    v_orig_journal bigint;
BEGIN
    IF NEW.date > v_today THEN
        RAISE EXCEPTION 'La fecha del asiento (%) es posterior a hoy (%)', NEW.date, v_today
            USING ERRCODE = '23514';
    END IF;
    IF NEW.document_date > v_today THEN
        RAISE EXCEPTION 'La fecha del justificante (%) es posterior a hoy (%)',
            NEW.document_date, v_today USING ERRCODE = '23514';
    END IF;
    -- Texto reservado a los asientos migrados por la 0011 (que los actualiza, no los
    -- inserta): ningún asiento nuevo puede llevarlo, así REVERT_GUARD no se confunde.
    IF btrim(NEW.document_reference) = '{LEGACY_DOCUMENT_REFERENCE}' THEN
        RAISE EXCEPTION 'La referencia de justificante está reservada a los asientos migrados'
            USING ERRCODE = '23514';
    END IF;

    -- FOR SHARE: desactivar el diario (UPDATE) espera a los asientos en curso.
    SELECT is_active INTO v_active FROM {JOURNAL}
     WHERE id = NEW.journal_id AND company_id = NEW.company_id FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'El diario % no existe en esta empresa', NEW.journal_id
            USING ERRCODE = '23503';
    END IF;

    IF NEW.reversal_of_id IS NULL THEN
        IF NOT v_active THEN
            RAISE EXCEPTION 'El diario % está desactivado', NEW.journal_id
                USING ERRCODE = '23514';
        END IF;
    ELSE
        -- Las reversiones van al diario del original aunque esté desactivado. Su
        -- justificante es propio: no se compara con el del original.
        SELECT journal_id INTO v_orig_journal
          FROM {ENTRY} WHERE id = NEW.reversal_of_id AND company_id = NEW.company_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'El asiento revertido % no existe en esta empresa',
                NEW.reversal_of_id USING ERRCODE = '23503';
        END IF;
        IF NEW.journal_id IS DISTINCT FROM v_orig_journal THEN
            RAISE EXCEPTION 'La reversión debe ir al diario del asiento original (%)',
                v_orig_journal USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER accounting_entry_guard BEFORE INSERT ON {ENTRY}
    FOR EACH ROW EXECUTE FUNCTION accounting_entry_guard();
"""

ENTRY_GUARD_REVERSE = f"""
DROP TRIGGER IF EXISTS accounting_entry_guard ON {ENTRY};
DROP FUNCTION IF EXISTS accounting_entry_guard();
"""

# ------------------------------------------------------- reversión sin perder datos

# Al revertir (antes que todo lo demás): solo si cada empresa tiene únicamente el
# diario "OD" de la 0011 y ningún asiento tiene justificante propio.
REVERT_GUARD = f"""
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_lossy boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (
               SELECT 1 FROM {JOURNAL}
                WHERE company_id = v_company.id
                  AND (code <> 'OD' OR name <> 'Operaciones diversas' OR NOT is_active)
           )
           OR EXISTS (
               SELECT 1 FROM {ENTRY}
                WHERE company_id = v_company.id
                  AND (document_reference <> '{LEGACY_DOCUMENT_REFERENCE}'
                       OR document_date IS NOT NULL)
           ) THEN
            v_lossy := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_lossy THEN
        RAISE EXCEPTION 'No se puede revertir la migración de diarios sin perder información: hay diarios distintos de OD o asientos con justificante propio';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("accounting", "0011_journals_backfill")]

    operations = [
        migrations.AlterField(
            model_name="journalentry",
            name="journal",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="accounting.journal", verbose_name="diario"),
        ),
        migrations.AlterField(
            model_name="journalentry",
            name="registration_number",
            field=models.PositiveIntegerField(verbose_name="número de registro"),
        ),
        migrations.AlterField(
            model_name="journalentry",
            name="document_reference",
            field=models.CharField(max_length=100, verbose_name="referencia del justificante"),
        ),
        migrations.RemoveConstraint(
            model_name="journalentry",
            name="entry_unique_number",
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(fields=("company", "journal", "year", "sequence_number"), name="entry_unique_number"),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(fields=("company", "registration_number"), name="entry_unique_registration"),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(condition=models.Q(("registration_number__gte", 1)), name="entry_registration_positive"),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(condition=models.Q(("document_reference__regex", '[^\\t\\n\\v\\f\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]')), name="entry_document_reference"),
        ),
        same_company_fk(ENTRY, "journal_id", JOURNAL),
        migrations.RunSQL(NUMBER_GUARD_V2, reverse_sql=NUMBER_GUARD_V1),
        migrations.RunSQL(SEQUENCE_USED_V2, reverse_sql=SEQUENCE_USED_V1),
        migrations.RunSQL(ENTRY_GUARD, reverse_sql=ENTRY_GUARD_REVERSE),
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
