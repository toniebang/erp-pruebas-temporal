"""Permite varios stornos equilibrados y un único cierre por asiento."""

from importlib import import_module

from django.db import migrations, models

PREVIOUS = import_module(
    "apps.accounting.migrations.0021_storno_and_registration_by_fiscal_year"
).CHECK_ENTRY_V5

# Conservar el espejo exacto de 0021 para la reversión completa tradicional.
# Los stornos con asignaciones se validan contra el acumulado por línea de origen.
EXTRA = """
        PERFORM pg_advisory_xact_lock(v_reversal_of);
        IF EXISTS (
            SELECT 1 FROM accounting_journalentry r
            JOIN accounting_journalentryline l ON l.entry_id = r.id
            WHERE r.reversal_of_id = v_reversal_of AND l.original_line_no IS NOT NULL
        ) OR EXISTS (
            SELECT 1 FROM accounting_journalentry WHERE id = p_entry AND is_partial
        ) THEN
            IF EXISTS (
                SELECT 1 FROM accounting_journalentryline
                WHERE entry_id = v_reversal_of AND currency IS NOT NULL
            ) OR EXISTS (
                SELECT 1 FROM accounting_journalentry r
                JOIN accounting_journalentryline l ON l.entry_id = r.id
                JOIN accounting_journalentry a ON a.id = v_reversal_of
                LEFT JOIN accounting_journalentryline o
                  ON o.entry_id = a.id AND o.line_no = l.original_line_no
                WHERE r.reversal_of_id = a.id AND (
                    o.id IS NULL OR l.currency IS NOT NULL OR l.account_id <> o.account_id
                    OR l.party_id IS DISTINCT FROM o.party_id
                    OR r.fiscal_year_id <> a.fiscal_year_id OR r.journal_id <> a.journal_id
                )
            ) OR EXISTS (
                SELECT 1 FROM accounting_journalentryline
                WHERE entry_id = p_entry GROUP BY original_line_no HAVING count(*) > 1
            ) THEN
                RAISE EXCEPTION 'Invalid storno allocation' USING ERRCODE = '23514';
            END IF;
            WITH used AS (
                SELECT l.original_line_no, sum(l.debit) AS debit, sum(l.credit) AS credit
                FROM accounting_journalentry r
                JOIN accounting_journalentryline l ON l.entry_id = r.id
                WHERE r.reversal_of_id = v_reversal_of
                GROUP BY l.original_line_no
            ), remaining AS (
                SELECT o.debit + coalesce(u.debit,0) AS debit,
                       o.credit + coalesce(u.credit,0) AS credit
                FROM accounting_journalentryline o
                LEFT JOIN used u ON u.original_line_no = o.line_no
                WHERE o.entry_id = v_reversal_of
            )
            SELECT bool_or(debit < 0 OR credit < 0) OR
                   bool_or(debit > 0 OR credit > 0) IS DISTINCT FROM
                   (SELECT is_partial FROM accounting_journalentry WHERE id = p_entry)
            INTO v_not_mirror FROM remaining;
            v_orig_count := v_lines;
        END IF;
"""
MARKER = "          INTO v_not_mirror;"
assert PREVIOUS.count(MARKER) == 1
UPDATED = PREVIOUS.replace(MARKER, MARKER + EXTRA)


class Migration(migrations.Migration):
    dependencies = [("accounting", "0022_manual_operation_date")]

    operations = [
        migrations.RemoveConstraint(
            model_name="journalentry",
            name="entry_reversed_once",
        ),
        migrations.AddField(
            model_name="journalentry",
            name="is_partial",
            field=models.BooleanField(
                db_default=False, default=False, verbose_name="storno parcial"
            ),
        ),
        migrations.AddField(
            model_name="journalentryline",
            name="original_line_no",
            field=models.PositiveSmallIntegerField(null=True, verbose_name="línea de origen"),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_partial", False)),
                fields=("company", "reversal_of"),
                name="entry_reversed_once",
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentry",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("is_partial", False), ("reversal_of__isnull", False), _connector="OR"
                ),
                name="partial_requires_original",
            ),
        ),
        migrations.AddConstraint(
            model_name="journalentryline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("original_line_no__isnull", True), ("is_storno", True), _connector="OR"
                ),
                name="original_line_only_on_storno",
            ),
        ),
        migrations.RunSQL(UPDATED, PREVIOUS),
    ]
