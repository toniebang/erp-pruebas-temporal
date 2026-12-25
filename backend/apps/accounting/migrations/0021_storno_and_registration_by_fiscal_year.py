"""Función 4a-bis (1): corrección por storno y número de registro por ejercicio.

Respuestas del contador local (15-12-2026; decisión del usuario del 16-12-2026, que
sustituye D-023). Los criterios del storno son provisionales hasta la segunda consulta
(``docs/respuestas-contador/consulta-2-aclaraciones.md``, preguntas 1.1-1.5): POR
VERIFICAR.

A. Storno (sustituye la reversión con Debe y Haber intercambiados)
   - ``JournalEntryLine.is_storno`` (``false`` por defecto, también en la base): la
     línea es de una corrección. Una CHECK de la línea no ve su asiento, así que el
     dato se copia en la línea (desnormalizado) y ``accounting_line_guard`` (V7) exige al
     insertar que coincida con ``reversal_of_id IS NOT NULL`` del asiento. Así el signo
     queda en CHECK declarativas, visibles en el modelo y comprobadas fila a fila:
     * ``line_amounts_sign`` (sustituye ``line_amounts_non_negative``): >= 0 en las
       líneas normales y <= 0 en las de storno.
     * ``line_one_side``: un solo lado distinto de cero, positivo o negativo según
       ``is_storno``.
     * ``line_foreign_currency_complete``: ``amount_currency`` con el mismo signo.
   - ``accounting_check_entry`` (V5, diferida): la reversión es el storno exacto del
     original: mismas líneas, cuentas, columnas, moneda, tipo de cambio y tercero, con
     Debe, Haber e importe en moneda cambiados de signo. El cuadre (Σ Debe = Σ Haber)
     no cambia: en el storno ambas sumas son negativas.
   - Datos existentes: NO se tocan. Las reversiones anteriores (columnas intercambiadas,
     importes positivos) quedan con ``is_storno = false`` (la columna nueva tiene valor
     por defecto: no se reescribe ninguna fila) y siguen cumpliendo las CHECK de las
     líneas normales. Son válidas como histórico; se distinguen por su forma.

B. Número de registro por ejercicio (sustituye D-023; P9 del contador)
   - ``JournalEntry.fiscal_year`` (FK compuesta a la empresa): ejercicio que contiene la
     fecha. ``JournalEntry.posting_number``: la serie global de la empresa que antes era
     ``registration_number`` (orden absoluto de contabilización, foto fija de los
     informes).
   - Única (company, fiscal_year, registration_number) en lugar de (company,
     registration_number); única (company, posting_number); ambos >= 1.
   - Secuencias: ``entry_posting`` (global) y ``entry_registration:<ejercicio>`` (una por
     ejercicio, empieza en 1). La antigua ``entry_registration`` desaparece.
   - ``accounting_entry_number_guard`` (V3): el ejercicio es el que contiene la fecha; el
     número de contabilización y el de registro son los que acaban de dar sus series y
     el máximo + 1 (de la empresa y del ejercicio, respectivamente).
   - ``accounting_sequence_used`` (V3): al confirmar, el último número de cada serie
     tiene su asiento (sin huecos); las series ``entry_registration*`` con otro formato
     se rechazan (falla cerrado).

Relleno de los datos existentes (sin renumerar):
   - Renumerar rompería la inmutabilidad: el número de registro ya figura en informes
     emitidos, en la auditoría de cada asiento y, si algún periodo está cerrado, en
     registros que deben ser inalterables. Por eso cada asiento conserva su
     ``registration_number``; ``posting_number`` recibe el mismo valor (copia exacta) y
     ``fiscal_year`` el ejercicio que contiene su fecha (dato derivado, no cambia nada de
     lo registrado). La serie de cada ejercicio con asientos sigue desde su máximo: la
     regla "vuelve a 1" se aplica a los ejercicios sin asientos al migrar. En un ejercicio
     con asientos anteriores la serie puede no empezar en 1 y tener saltos (si se
     contabilizó en dos ejercicios a la vez); su continuidad está en ``posting_number``.
   - Se comprueba antes que la serie global no tiene huecos y que su secuencia acaba en
     el último número; si no, FALLA sin tocar nada.
   - Todo asiento debe caer en un ejercicio de su empresa: si alguno no lo está, la
     migración FALLA con un mensaje (crear antes los ejercicios con el comando
     ``create_fiscal_year``; ver backend/README.md).
   - Auditoría por empresa (sin usuario: es la migración), con el resumen.
   - Como la 0011: lo ejecuta el dueño, empresa a empresa con ``app.company_id`` (la RLS
     se sigue aplicando), y desactiva SOLO dentro de esta transacción el trigger que
     prohíbe UPDATE en los asientos y los dos de las secuencias; los reactiva tras
     ``SET CONSTRAINTS ALL IMMEDIATE``.

Reversible solo sin pérdida de información: al revertir, la primera operación se niega
si hay líneas de storno o algún asiento con número de registro distinto de su número de
contabilización (series ya reiniciadas por ejercicio).
"""

import importlib

import django.db.models.deletion
from django.db import migrations, models

from apps.core.rls import FUNCTION_SEARCH_PATH, same_company_fk

ENTRY = "accounting_journalentry"
LINE = "accounting_journalentryline"
SEQUENCE = "accounting_sequence"
FISCAL_YEAR = "accounting_fiscalyear"
AUDIT = "core_auditlog"
MIGRATION = "accounting.0021_storno_and_registration_by_fiscal_year"
ENTRY_PREFIX = "journal_entry:"
POSTING_KEY = "entry_posting"
REGISTRATION_KEY = "entry_registration"  # antigua serie global (hasta la 0020)
REGISTRATION_PREFIX = "entry_registration:"  # una por ejercicio (desde la 0021)

_m0012 = importlib.import_module("apps.accounting.migrations.0012_journal_guarantees")
_m0018 = importlib.import_module("apps.accounting.migrations.0018_parties_subsidiary_ledger")

# ------------------------------------------------------------------------ A. storno


def _line_guard_v7() -> str:
    """V6 (0018) + ``is_storno`` coherente con el asiento."""
    sql = _m0018.LINE_GUARD_V6
    anchor = (
        "            NEW.entry_id, v_line_count, NEW.line_no USING ERRCODE = '23514';\n"
        "    END IF;\n"
    )
    assert sql.count(anchor) == 1, "accounting_line_guard de la 0018 ha cambiado."
    check = (
        "    -- Storno (0021): solo las líneas de una corrección llevan importes negativos y\n"
        "    -- todas las suyas los llevan. is_storno es copia de reversal_of_id IS NOT NULL\n"
        "    -- (las CHECK de la línea no ven el asiento).\n"
        "    IF NEW.is_storno IS DISTINCT FROM (v_reversal_of IS NOT NULL) THEN\n"
        "        RAISE EXCEPTION 'Línea % del asiento %: is_storno debe ser % (solo las "
        "líneas de una corrección llevan importes negativos)',\n"
        "            NEW.line_no, NEW.entry_id, (v_reversal_of IS NOT NULL)\n"
        "            USING ERRCODE = '23514';\n"
        "    END IF;\n"
    )
    return sql.replace(anchor, anchor + "\n" + check)


LINE_GUARD_V7 = _line_guard_v7()


def _check_entry_v5() -> str:
    """V4 (0018) con el storno: el original con Debe, Haber e importe en moneda cambiados
    de signo (misma columna) es exactamente la reversión."""
    sql = _m0018.CHECK_ENTRY_V4
    original = (
        "SELECT line_no, account_id, credit, debit,\n"
        "                          currency, amount_currency, exchange_rate, party_id\n"
    )
    storno = (
        "SELECT line_no, account_id, -debit, -credit,\n"
        "                          currency, -amount_currency, exchange_rate, party_id\n"
    )
    assert sql.count(original) == 2, "La comprobación del espejo de la 0018 ha cambiado."
    sql = sql.replace(original, storno)
    message = "'Asiento %: no es el espejo exacto del asiento %'"
    assert sql.count(message) == 1
    sql = sql.replace(
        message,
        "'Asiento %: no es el storno exacto (mismas líneas y columnas, importes en "
        "negativo) del asiento %'",
    )
    comment_old = (
        "        -- Espejo: las líneas del original con Debe y Haber intercambiados son\n"
        "        -- exactamente las de la reversión (EXCEPT en ambos sentidos; trata NULL = NULL).\n"
    )
    assert sql.count(comment_old) == 1
    return sql.replace(
        comment_old,
        "        -- Storno (0021): las líneas del original con Debe, Haber e importe en moneda\n"
        "        -- en negativo (misma columna) son exactamente las de la reversión (EXCEPT\n"
        "        -- en ambos sentidos; trata NULL = NULL).\n",
    )


CHECK_ENTRY_V5 = _check_entry_v5()

# ------------------------------------------------------- B. registro por ejercicio

NUMBER_GUARD_V3 = f"""
CREATE OR REPLACE FUNCTION accounting_entry_number_guard() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_last bigint;
    v_fiscal_year bigint;
    v_given bigint;
    v_next bigint;
BEGIN
    IF NEW.year <> extract(year FROM NEW.date) THEN
        RAISE EXCEPTION 'El año del número (%) no coincide con la fecha (%)', NEW.year, NEW.date
            USING ERRCODE = '23514';
    END IF;

    -- Ejercicio: el que contiene la fecha del asiento.
    SELECT id INTO v_fiscal_year FROM {FISCAL_YEAR}
     WHERE company_id = NEW.company_id AND start_date <= NEW.date AND end_date >= NEW.date;
    IF v_fiscal_year IS NULL OR NEW.fiscal_year_id IS DISTINCT FROM v_fiscal_year THEN
        RAISE EXCEPTION 'El ejercicio % no es el que contiene la fecha % (%)',
            NEW.fiscal_year_id, NEW.date, v_fiscal_year USING ERRCODE = '23514';
    END IF;

    -- Número de contabilización: el que acaba de dar la serie global de la empresa y el
    -- siguiente al mayor (la serie bloqueada serializa a los demás).
    SELECT last_value INTO v_given FROM {SEQUENCE}
     WHERE company_id = NEW.company_id AND key = '{POSTING_KEY}';
    SELECT coalesce(max(posting_number), 0) + 1 INTO v_next FROM {ENTRY}
     WHERE company_id = NEW.company_id;
    IF v_given IS NULL OR NEW.posting_number IS DISTINCT FROM v_given
       OR NEW.posting_number IS DISTINCT FROM v_next THEN
        RAISE EXCEPTION 'El número de contabilización % no es el siguiente (%)',
            NEW.posting_number, v_next USING ERRCODE = '23514';
    END IF;

    -- Número de registro: el que acaba de dar la serie del ejercicio y el siguiente al
    -- mayor del ejercicio (vuelve a 1 en cada ejercicio).
    SELECT last_value INTO v_given FROM {SEQUENCE}
     WHERE company_id = NEW.company_id AND key = '{REGISTRATION_PREFIX}' || v_fiscal_year;
    SELECT coalesce(max(registration_number), 0) + 1 INTO v_next FROM {ENTRY}
     WHERE company_id = NEW.company_id AND fiscal_year_id = v_fiscal_year;
    IF v_given IS NULL OR NEW.registration_number IS DISTINCT FROM v_given
       OR NEW.registration_number IS DISTINCT FROM v_next THEN
        RAISE EXCEPTION 'El número de registro % no es el siguiente del ejercicio (%)',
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

SEQUENCE_USED_V3 = f"""
CREATE OR REPLACE FUNCTION accounting_sequence_used() RETURNS trigger LANGUAGE plpgsql
SET search_path = {FUNCTION_SEARCH_PATH} AS $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_journal bigint;
    v_year int;
    v_fiscal_year bigint;
    v_exists boolean;
BEGIN
    IF NEW.key = '{POSTING_KEY}' THEN
        PERFORM set_config('app.company_id', NEW.company_id::text, true);
        SELECT EXISTS (
            SELECT 1 FROM {ENTRY}
             WHERE company_id = NEW.company_id AND posting_number = NEW.last_value
        ) INTO v_exists;
        PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
        IF NOT v_exists THEN
            RAISE EXCEPTION 'Número de contabilización % asignado sin asiento (hueco)',
                NEW.last_value USING ERRCODE = '23514';
        END IF;
        RETURN NULL;
    END IF;
    IF starts_with(NEW.key, '{REGISTRATION_KEY}') THEN
        -- Falla cerrado: la serie global antigua ya no existe y cualquier otro formato
        -- no tiene asientos posibles.
        IF NEW.key !~ '^{REGISTRATION_PREFIX}[0-9]{{1,18}}$' THEN
            RAISE EXCEPTION 'Serie % no válida: se espera {REGISTRATION_PREFIX}<ejercicio>',
                NEW.key USING ERRCODE = '23514';
        END IF;
        v_fiscal_year := split_part(NEW.key, ':', 2)::bigint;
        PERFORM set_config('app.company_id', NEW.company_id::text, true);
        SELECT EXISTS (
            SELECT 1 FROM {ENTRY}
             WHERE company_id = NEW.company_id
               AND fiscal_year_id = v_fiscal_year
               AND registration_number = NEW.last_value
        ) INTO v_exists;
        PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
        IF NOT v_exists THEN
            RAISE EXCEPTION 'Serie %: el número de registro % se asignó sin asiento (hueco)',
                NEW.key, NEW.last_value USING ERRCODE = '23514';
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

# ------------------------------------------------------------- relleno de los datos

DISABLE = f"""
ALTER TABLE {ENTRY} DISABLE TRIGGER {ENTRY}_no_update_delete;
ALTER TABLE {SEQUENCE} DISABLE TRIGGER accounting_sequence_guard;
ALTER TABLE {SEQUENCE} DISABLE TRIGGER accounting_sequence_used;
"""

ENABLE = f"""
SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE {SEQUENCE} ENABLE TRIGGER accounting_sequence_used;
ALTER TABLE {SEQUENCE} ENABLE TRIGGER accounting_sequence_guard;
ALTER TABLE {ENTRY} ENABLE TRIGGER {ENTRY}_no_update_delete;
"""

FORWARD = f"""
{DISABLE}
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_uncovered bigint;
    v_count bigint;
    v_last bigint;
    v_sequence bigint;
    v_series jsonb;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);

        -- Todo asiento dentro de un ejercicio de su empresa.
        SELECT count(*) INTO v_uncovered
          FROM {ENTRY} e
         WHERE e.company_id = v_company.id
           AND NOT EXISTS (SELECT 1 FROM {FISCAL_YEAR} f
                            WHERE f.company_id = e.company_id
                              AND e.date BETWEEN f.start_date AND f.end_date);
        IF v_uncovered > 0 THEN
            RAISE EXCEPTION 'Empresa %: % asientos no caen en ningún ejercicio; cree antes los ejercicios que los cubran (comando create_fiscal_year) y vuelva a migrar', v_company.id, v_uncovered;
        END IF;

        -- Sin renumerar: la serie global debe ser 1..N sin huecos y su secuencia acabar
        -- en N; no debe haber series con el formato nuevo.
        IF EXISTS (
            SELECT 1 FROM (
                SELECT registration_number,
                       row_number() OVER (ORDER BY registration_number) AS rn
                  FROM {ENTRY} WHERE company_id = v_company.id
            ) n WHERE n.rn <> n.registration_number
        ) THEN
            RAISE EXCEPTION 'Empresa %: los números de registro tienen huecos o repetidos; no se migra (revisar a mano)', v_company.id;
        END IF;
        SELECT count(*), coalesce(max(registration_number), 0) INTO v_count, v_last
          FROM {ENTRY} WHERE company_id = v_company.id;
        SELECT last_value INTO v_sequence FROM {SEQUENCE}
         WHERE company_id = v_company.id AND key = '{REGISTRATION_KEY}';
        IF coalesce(v_sequence, 0) <> v_last THEN
            RAISE EXCEPTION 'Empresa %: la secuencia de registro (%) no coincide con el último asiento (%); no se migra (revisar a mano)', v_company.id, v_sequence, v_last;
        END IF;
        IF EXISTS (SELECT 1 FROM {SEQUENCE}
                    WHERE company_id = v_company.id
                      AND (key = '{POSTING_KEY}'
                           OR starts_with(key, '{REGISTRATION_PREFIX}'))) THEN
            RAISE EXCEPTION 'Empresa %: ya hay secuencias con el formato nuevo; no se migra (revisar a mano)', v_company.id;
        END IF;

        UPDATE {ENTRY} e
           SET fiscal_year_id = f.id,
               posting_number = e.registration_number
          FROM {FISCAL_YEAR} f
         WHERE e.company_id = v_company.id
           AND f.company_id = e.company_id
           AND e.date BETWEEN f.start_date AND f.end_date;

        DELETE FROM {SEQUENCE}
         WHERE company_id = v_company.id AND key = '{REGISTRATION_KEY}';
        IF v_count > 0 THEN
            INSERT INTO {SEQUENCE} (company_id, key, last_value)
                 VALUES (v_company.id, '{POSTING_KEY}', v_last);
            INSERT INTO {SEQUENCE} (company_id, key, last_value)
                 SELECT v_company.id, '{REGISTRATION_PREFIX}' || fiscal_year_id,
                        max(registration_number)
                   FROM {ENTRY} WHERE company_id = v_company.id
                  GROUP BY fiscal_year_id;
            SELECT jsonb_object_agg(
                       fiscal_year_id::text,
                       jsonb_build_object('entries', n, 'first', lo, 'last', hi))
              INTO v_series
              FROM (SELECT fiscal_year_id, count(*) AS n,
                           min(registration_number) AS lo, max(registration_number) AS hi
                      FROM {ENTRY} WHERE company_id = v_company.id
                     GROUP BY fiscal_year_id) s;
            INSERT INTO {AUDIT} (company_id, user_id, action, object_type, object_id,
                                 changes, created_at)
                 VALUES (v_company.id, NULL, 'update', 'core.Company', v_company.id::text,
                         jsonb_build_object(
                             'migration', '{MIGRATION}',
                             'entries', v_count,
                             'posting_numbers', jsonb_build_array(1, v_last),
                             'registration_series_by_fiscal_year', v_series,
                             'renumbered', false),
                         now());
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
END;
$$;
{ENABLE}
"""

# Al revertir, REVERT_GUARD ya comprobó que cada asiento conserva registration_number =
# posting_number: la serie global antigua se reconstruye sin perder nada.
BACKWARD = f"""
{DISABLE}
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_last bigint;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        SELECT max(posting_number) INTO v_last FROM {ENTRY} WHERE company_id = v_company.id;
        DELETE FROM {SEQUENCE}
         WHERE company_id = v_company.id
           AND (key = '{POSTING_KEY}' OR starts_with(key, '{REGISTRATION_PREFIX}'));
        IF v_last IS NOT NULL THEN
            INSERT INTO {SEQUENCE} (company_id, key, last_value)
                 VALUES (v_company.id, '{REGISTRATION_KEY}', v_last);
            INSERT INTO {AUDIT} (company_id, user_id, action, object_type, object_id,
                                 changes, created_at)
                 VALUES (v_company.id, NULL, 'update', 'core.Company', v_company.id::text,
                         jsonb_build_object('migration', '{MIGRATION} (revertida)',
                                            'registration_numbers',
                                                jsonb_build_array(1, v_last)),
                         now());
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
END;
$$;
{ENABLE}
"""

# Al revertir (antes que todo lo demás): solo si no hay storno ni series reiniciadas.
REVERT_GUARD = f"""
LOCK TABLE {ENTRY}, {LINE} IN SHARE ROW EXCLUSIVE MODE;
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_lossy boolean := false;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);
        IF EXISTS (SELECT 1 FROM {LINE} WHERE company_id = v_company.id AND is_storno)
           OR EXISTS (SELECT 1 FROM {ENTRY}
                       WHERE company_id = v_company.id
                         AND registration_number <> posting_number) THEN
            v_lossy := true;
        END IF;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
    IF v_lossy THEN
        RAISE EXCEPTION 'No se puede revertir la migración del storno y del registro por ejercicio sin perder información: hay correcciones en negativo o números de registro reiniciados por ejercicio';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    # Explícito: desactiva triggers de seguridad y tiene que ser todo o nada (ver la 0011).
    atomic = True

    dependencies = [("accounting", "0020_purchase_invoice_reference")]

    operations = [
        # ---------------------------------------------------------------- A. storno
        migrations.AddField(
            model_name="journalentryline",
            name="is_storno",
            field=models.BooleanField(
                db_default=False, default=False, verbose_name="línea de storno"
            ),
        ),
        migrations.RemoveConstraint(
            model_name="journalentryline", name="line_amounts_non_negative"
        ),
        migrations.RemoveConstraint(model_name="journalentryline", name="line_one_side"),
        migrations.RemoveConstraint(
            model_name="journalentryline", name="line_foreign_currency_complete"
        ),
        migrations.AddConstraint(
            model_name="journalentryline",
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('is_storno', False), ('debit__gte', 0), ('credit__gte', 0)), models.Q(('is_storno', True), ('debit__lte', 0), ('credit__lte', 0)), _connector='OR'), name='line_amounts_sign'),
        ),
        migrations.AddConstraint(
            model_name="journalentryline",
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('is_storno', False), models.Q(models.Q(('debit__gt', 0), ('credit', 0)), models.Q(('debit', 0), ('credit__gt', 0)), _connector='OR')), models.Q(('is_storno', True), models.Q(models.Q(('debit__lt', 0), ('credit', 0)), models.Q(('debit', 0), ('credit__lt', 0)), _connector='OR')), _connector='OR'), name='line_one_side'),
        ),
        migrations.AddConstraint(
            model_name="journalentryline",
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('currency__isnull', True), ('amount_currency__isnull', True), ('exchange_rate__isnull', True)), models.Q(('currency__isnull', False), ('amount_currency__isnull', False), ('exchange_rate__isnull', False), ('currency__in', ['XAF', 'EUR', 'USD']), models.Q(models.Q(('is_storno', False), ('amount_currency__gt', 0)), models.Q(('is_storno', True), ('amount_currency__lt', 0)), _connector='OR'), ('exchange_rate__gt', 0)), _connector='OR'), name='line_foreign_currency_complete'),
        ),
        migrations.RunSQL(LINE_GUARD_V7, reverse_sql=_m0018.LINE_GUARD_V6),
        migrations.RunSQL(CHECK_ENTRY_V5, reverse_sql=_m0018.CHECK_ENTRY_V4),
        # ------------------------------------------------ B. registro por ejercicio
        migrations.AddField(
            model_name="journalentry",
            name="fiscal_year",
            field=models.ForeignKey(
                db_index=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="accounting.fiscalyear",
                verbose_name="ejercicio",
            ),
        ),
        migrations.AddField(
            model_name="journalentry",
            name="posting_number",
            field=models.PositiveIntegerField(null=True, verbose_name="número de contabilización"),
        ),
        migrations.RunSQL(FORWARD, reverse_sql=BACKWARD),
        migrations.AlterField(
            model_name="journalentry",
            name="fiscal_year",
            field=models.ForeignKey(
                db_index=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="accounting.fiscalyear",
                verbose_name="ejercicio",
            ),
        ),
        migrations.AlterField(
            model_name="journalentry",
            name="posting_number",
            field=models.PositiveIntegerField(verbose_name="número de contabilización"),
        ),
        same_company_fk(ENTRY, "fiscal_year_id", FISCAL_YEAR),
        migrations.RemoveConstraint(model_name="journalentry", name="entry_unique_registration"),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(
                fields=("company", "fiscal_year", "registration_number"),
                name="entry_unique_registration",
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(
                fields=("company", "posting_number"), name="entry_unique_posting"
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(
                condition=models.Q(("posting_number__gte", 1)), name="entry_posting_positive"
            ),
        ),
        migrations.RunSQL(NUMBER_GUARD_V3, reverse_sql=_m0012.NUMBER_GUARD_V2),
        migrations.RunSQL(SEQUENCE_USED_V3, reverse_sql=_m0012.SEQUENCE_USED_V2),
        # Al revertir, lo primero: se niega si se perdería información.
        migrations.RunSQL(migrations.RunSQL.noop, reverse_sql=REVERT_GUARD),
    ]
