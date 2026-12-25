"""search_path fijo en todas las funciones de contabilidad creadas hasta la 0004.

Ver apps/core/migrations/0004_harden_functions.py (que además quita TEMPORARY).
"""

from django.db import migrations

from apps.core.rls import harden_functions


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0004_locks_and_numbering"),
        ("core", "0004_harden_functions"),
    ]

    operations = [
        harden_functions(
            "accounting_journalentry_append_only()",
            "accounting_journalentryline_append_only()",
            "accounting_account_guard()",
            "accounting_line_guard()",
            "accounting_check_entry(bigint, bigint)",
            "accounting_balance_trigger()",
            "accounting_sequence_guard()",
            "accounting_entry_number_guard()",
            "accounting_sequence_used()",
        ),
    ]
