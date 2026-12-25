"""Numeración correlativa garantizada por Postgres (migración 0004), con SQL directo."""

import pytest

from apps.accounting import services
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    db_accepts,
    db_rejects,
    raw_entry,
    raw_line,
    series_key,
    simple_entry,
    sql,
)


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


def _balanced_raw_entry(company, user, ledger, **entry_kwargs):
    def run():
        entry_id = raw_entry(company.pk, user.pk, **entry_kwargs)
        raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
        raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
        return entry_id

    return run


def test_entry_with_number_not_given_by_sequence_is_rejected(company_a, ctx_a, admin_a):
    assert (
        db_rejects(_balanced_raw_entry(company_a, admin_a, ctx_a, number=900001)) == CHECK_VIOLATION
    )


def test_entry_with_number_from_sequence_is_accepted(company_a, ctx_a, admin_a):
    db_accepts(_balanced_raw_entry(company_a, admin_a, ctx_a))


def test_entry_year_must_match_its_date(company_a, ctx_a, admin_a):
    run = _balanced_raw_entry(company_a, admin_a, ctx_a, year=2026, date="2025-12-05")
    assert db_rejects(run) == CHECK_VIOLATION


def test_entry_reusing_an_already_used_number_is_rejected(company_a, ctx_a, admin_a):
    first = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])  # la secuencia avanza a 2
    run = _balanced_raw_entry(company_a, admin_a, ctx_a, number=first.sequence_number)
    assert db_rejects(run) == CHECK_VIOLATION


def test_sequence_can_only_advance_one_by_one(ctx_a, admin_a):
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])

    def jump():
        sql("UPDATE accounting_sequence SET last_value = last_value + 5")

    assert db_rejects(jump) == CHECK_VIOLATION


def test_sequence_cannot_go_backwards(ctx_a, admin_a):
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])

    def back():
        sql("UPDATE accounting_sequence SET last_value = last_value - 1")

    assert db_rejects(back) == CHECK_VIOLATION


def test_new_sequence_must_start_at_one(company_a, ctx_a):
    def insert():
        sql(
            "INSERT INTO accounting_sequence (company_id, key, last_value) VALUES (%s, %s, 7)",
            [company_a.pk, series_key(2025)],
        )

    assert db_rejects(insert) == CHECK_VIOLATION


def test_number_taken_without_entry_is_a_gap_rejected_at_commit(ctx_a):
    """Tomar un número de asiento y no crear el asiento deja un hueco: se rechaza al
    confirmar (aquí, al forzar las comprobaciones diferidas)."""
    assert db_rejects(lambda: services._next_number(series_key(2026))) == CHECK_VIOLATION


def test_other_series_are_not_checked_for_entries(ctx_a):
    """La comprobación de huecos solo aplica a las series de asientos."""
    db_accepts(lambda: services._next_number("other_document:2026"))
