"""Diarios (2/3): datos. Cada empresa existente recibe el diario "OD" (Operaciones
diversas) y todos sus asientos pasan a él.

- Numeración: NO se renumera nada. La serie por (empresa, año) pasa a ser la serie por
  (empresa, diario OD, año) con los mismos números. Antes se comprueba que cada serie
  no tiene huecos (número = row_number() por año) y que su secuencia acaba en el último
  número; si no, la migración FALLA sin tocar nada: hay que investigarlo a mano. Las
  secuencias ``journal_entry:{año}`` se sustituyen por ``journal_entry:{diario}:{año}``
  con el mismo último número.
- Número de registro: se asigna por empresa en el orden (created_at, id), de 1 a N, y
  la secuencia ``entry_registration`` queda en N.
- Justificante: los asientos anteriores no tenían; se rellena con
  ``LEGACY_DOCUMENT_REFERENCE`` (el servicio no deja usar ese texto en asientos nuevos).
  ``document_date`` queda vacío.
- Auditoría, por empresa (sin usuario: es la migración): "create" del diario y "update"
  del diario con el resumen de lo migrado (número de asientos, rango de números de
  registro, rango de cada serie y justificante asignado).

Lo ejecuta el dueño. Las tablas son de solo inserción y con RLS forzada: se fija
``app.company_id`` empresa a empresa (la RLS se sigue aplicando) y se desactivan, solo
dentro de esta transacción, el trigger que prohíbe UPDATE en los asientos y los dos de
las secuencias (que solo dejan avanzar de uno en uno y exigen el asiento). Antes de
reactivarlos se ejecutan las comprobaciones diferidas pendientes (SET CONSTRAINTS ALL
IMMEDIATE): Postgres no deja alterar una tabla con eventos de trigger pendientes. Una
prueba comprueba que ningún trigger queda desactivado.

Reversible: deja los asientos sin diario, número de registro ni justificante, restaura
las secuencias por año y borra los diarios, con auditoría ("update" con el resumen y
"delete" del diario; la auditoría es de solo inserción). La 0012 comprueba antes que
no se pierde información.
"""

from django.db import migrations

ENTRY = "accounting_journalentry"
SEQUENCE = "accounting_sequence"
JOURNAL = "accounting_journal"
AUDIT = "core_auditlog"
MIGRATION = "accounting.0011_journals_backfill"
LEGACY_DOCUMENT_REFERENCE = "Sin justificante (asiento anterior a los diarios)"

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
    v_journal bigint;
    v_count bigint;
    v_series jsonb;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);

        -- Sin renumerar: cada serie anual debe ser 1..N sin huecos ...
        IF EXISTS (
            SELECT 1 FROM (
                SELECT sequence_number,
                       row_number() OVER (PARTITION BY year ORDER BY sequence_number) AS rn
                  FROM {ENTRY} WHERE company_id = v_company.id
            ) n WHERE n.rn <> n.sequence_number
        ) THEN
            RAISE EXCEPTION 'Empresa %: la numeración de asientos tiene huecos o repetidos; no se migra (revisar a mano)', v_company.id;
        END IF;
        -- ... y su secuencia debe acabar exactamente en el último número.
        IF EXISTS (
            SELECT 1 FROM {SEQUENCE}
             WHERE company_id = v_company.id
               AND ((starts_with(key, 'journal_entry:')
                     AND key !~ '^journal_entry:[0-9]{{1,4}}$')
                    OR key = 'entry_registration')
        ) THEN
            RAISE EXCEPTION 'Empresa %: hay secuencias de asientos con un formato inesperado; no se migra (revisar a mano)', v_company.id;
        END IF;
        IF EXISTS (
            SELECT 1
              FROM (SELECT year, max(sequence_number) AS last
                      FROM {ENTRY} WHERE company_id = v_company.id GROUP BY year) e
              FULL JOIN (SELECT substr(key, 15)::int AS year, last_value AS last
                           FROM {SEQUENCE}
                          WHERE company_id = v_company.id
                            AND starts_with(key, 'journal_entry:')) s
                ON s.year = e.year
             WHERE e.last IS DISTINCT FROM s.last
        ) THEN
            RAISE EXCEPTION 'Empresa %: las secuencias de asientos no coinciden con los asientos; no se migra (revisar a mano)', v_company.id;
        END IF;

        INSERT INTO {JOURNAL} (company_id, code, name, is_active, created_at)
             VALUES (v_company.id, 'OD', 'Operaciones diversas', true, now())
          RETURNING id INTO v_journal;
        INSERT INTO {AUDIT} (company_id, user_id, action, object_type, object_id, changes,
                             created_at)
             VALUES (v_company.id, NULL, 'create', 'accounting.Journal', v_journal::text,
                     jsonb_build_object('code', 'OD', 'name', 'Operaciones diversas',
                                        'migration', '{MIGRATION}'),
                     now());

        UPDATE {ENTRY} e
           SET journal_id = v_journal,
               document_reference = '{LEGACY_DOCUMENT_REFERENCE}',
               registration_number = r.rn
          FROM (SELECT id, row_number() OVER (ORDER BY created_at, id) AS rn
                  FROM {ENTRY} WHERE company_id = v_company.id) r
         WHERE e.id = r.id;
        GET DIAGNOSTICS v_count = ROW_COUNT;

        DELETE FROM {SEQUENCE}
         WHERE company_id = v_company.id AND starts_with(key, 'journal_entry:');
        INSERT INTO {SEQUENCE} (company_id, key, last_value)
             SELECT v_company.id, 'journal_entry:' || v_journal || ':' || year,
                    max(sequence_number)
               FROM {ENTRY} WHERE company_id = v_company.id
              GROUP BY year;
        IF v_count > 0 THEN
            INSERT INTO {SEQUENCE} (company_id, key, last_value)
                 VALUES (v_company.id, 'entry_registration', v_count);
        END IF;

        SELECT jsonb_object_agg(year::text, jsonb_build_array(1, last))
          INTO v_series
          FROM (SELECT year, max(sequence_number) AS last
                  FROM {ENTRY} WHERE company_id = v_company.id GROUP BY year) y;
        INSERT INTO {AUDIT} (company_id, user_id, action, object_type, object_id, changes,
                             created_at)
             VALUES (v_company.id, NULL, 'update', 'accounting.Journal', v_journal::text,
                     jsonb_build_object(
                         'migration', '{MIGRATION}',
                         'entries_assigned', v_count,
                         'registration_numbers',
                             CASE WHEN v_count > 0 THEN jsonb_build_array(1, v_count) END,
                         'series', coalesce(v_series, '{{}}'::jsonb),
                         'document_reference', '{LEGACY_DOCUMENT_REFERENCE}'),
                     now());
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
END;
$$;
{ENABLE}
"""

# La 0012 (al revertirse, antes que esta) ya comprobó que cada empresa solo tiene el
# diario "OD" y que los justificantes son el texto fijo: no se pierde nada.
BACKWARD = f"""
{DISABLE}
DO $$
DECLARE
    v_prev text := current_setting('app.company_id', true);
    v_company record;
    v_journal record;
    v_count bigint;
BEGIN
    FOR v_company IN SELECT id FROM core_company ORDER BY id LOOP
        PERFORM set_config('app.company_id', v_company.id::text, true);

        DELETE FROM {SEQUENCE}
         WHERE company_id = v_company.id
           AND (starts_with(key, 'journal_entry:') OR key = 'entry_registration');
        INSERT INTO {SEQUENCE} (company_id, key, last_value)
             SELECT v_company.id, 'journal_entry:' || year, max(sequence_number)
               FROM {ENTRY} WHERE company_id = v_company.id
              GROUP BY year;

        UPDATE {ENTRY}
           SET journal_id = NULL, registration_number = NULL,
               document_reference = NULL, document_date = NULL
         WHERE company_id = v_company.id;
        GET DIAGNOSTICS v_count = ROW_COUNT;

        FOR v_journal IN SELECT id, code, name FROM {JOURNAL}
                          WHERE company_id = v_company.id LOOP
            INSERT INTO {AUDIT} (company_id, user_id, action, object_type, object_id,
                                 changes, created_at)
                 VALUES (v_company.id, NULL, 'update', 'accounting.Journal',
                         v_journal.id::text,
                         jsonb_build_object('migration', '{MIGRATION} (revertida)',
                                            'entries_unassigned', v_count),
                         now()),
                        (v_company.id, NULL, 'delete', 'accounting.Journal',
                         v_journal.id::text,
                         jsonb_build_object('code', v_journal.code, 'name', v_journal.name,
                                            'migration', '{MIGRATION} (revertida)'),
                         now());
        END LOOP;
        DELETE FROM {JOURNAL} WHERE company_id = v_company.id;
    END LOOP;
    PERFORM set_config('app.company_id', coalesce(v_prev, ''), true);
END;
$$;
{ENABLE}
"""


class Migration(migrations.Migration):
    # Explícito: desactiva triggers de seguridad y tiene que ser todo o nada. NO ejecutar
    # este SQL a mano ni con atomic = False: si fallara a medias, los triggers quedarían
    # desactivados (una prueba comprueba que no hay ninguno desactivado).
    atomic = True

    dependencies = [("accounting", "0010_journals")]

    operations = [migrations.RunSQL(FORWARD, reverse_sql=BACKWARD)]
