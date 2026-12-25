"""Intentos de saltarse las reglas de terceros por SQL directo (rol de la aplicación):
``accounting_line_guard`` (V6), ``accounting_check_entry`` (V4, espejo con tercero), FK
compuesta (company_id, party_id) y la tabla de líneas de solo inserción."""

import pytest
from django.db import DatabaseError, transaction

from apps.core.tenancy import company_context
from apps.parties import services as party_services

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    D,
    db_accepts,
    db_rejects,
    line,
    post,
    raw_entry,
    sql,
)
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db


@pytest.fixture
def ledger(company_a, admin_a):
    return make_party_ledger(company_a, admin_a)


@pytest.fixture
def party(company_a, admin_a, ledger):
    with company_context(company_a):
        return make_party(admin_a)


def raw_party_line(company_id, entry_id, line_no, account_id, debit="0", credit="0", party_id=None):
    # is_storno: copia de "el asiento es una reversión" (migración 0021).
    is_storno = bool(
        sql(
            "SELECT reversal_of_id IS NOT NULL FROM accounting_journalentry WHERE id = %s",
            [entry_id],
        )[0][0]
    )
    sql(
        "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, account_id, "
        "debit, credit, description, party_id, is_storno) "
        "VALUES (%s, %s, %s, %s, %s, %s, '', %s, %s)",
        [company_id, entry_id, line_no, account_id, D(debit), D(credit), party_id, is_storno],
    )


def _entry(company, user, ledger, *, party_411, party_701=None, reversal_of_id=None, storno=False):
    """Asiento 411 (Debe) / 701 (Haber) por SQL; ``storno``: los mismos importes en
    negativo, en la misma columna (corrección, migración 0021)."""

    def run():
        entry_id = raw_entry(company.pk, user.pk, reversal_of_id=reversal_of_id)
        amount = "-100" if storno else "100"
        raw_party_line(company.pk, entry_id, 1, ledger["411"].pk, amount, "0", party_411)
        raw_party_line(company.pk, entry_id, 2, ledger["701"].pk, "0", amount, party_701)
        return entry_id

    return run


def test_valid_raw_entry_with_party_is_accepted(company_a, admin_a, ledger, party):
    with company_context(company_a):
        db_accepts(_entry(company_a, admin_a, ledger, party_411=party.pk))


def test_line_without_party_on_required_account_is_rejected(company_a, admin_a, ledger):
    with company_context(company_a):
        assert db_rejects(_entry(company_a, admin_a, ledger, party_411=None)) == CHECK_VIOLATION


def test_party_on_non_required_account_is_rejected(company_a, admin_a, ledger, party):
    with company_context(company_a):
        state = db_rejects(
            _entry(company_a, admin_a, ledger, party_411=party.pk, party_701=party.pk)
        )
        assert state == CHECK_VIOLATION


def test_party_of_another_company_is_rejected(company_a, company_b, admin_a, admin_b, ledger):
    with company_context(company_b):
        foreign = make_party(admin_b, "Cliente de B")
    with company_context(company_a):
        state = db_rejects(_entry(company_a, admin_a, ledger, party_411=foreign.pk))
        assert state in (CHECK_VIOLATION, FK_VIOLATION)


def test_composite_fk_rejects_other_company_party_even_without_the_trigger_check():
    """La FK compuesta existe y apunta a (company_id, id) de parties_party."""
    rows = sql(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'accounting_journalentryline_party_id_same_company'"
    )
    assert rows and "(company_id, party_id)" in rows[0][0]
    assert "parties_party(company_id, id)" in rows[0][0]


def test_nonexistent_party_is_rejected(company_a, admin_a, ledger):
    with company_context(company_a):
        state = db_rejects(_entry(company_a, admin_a, ledger, party_411=10**12))
        assert state in (CHECK_VIOLATION, FK_VIOLATION)


def test_inactive_party_is_rejected_in_a_new_entry(company_a, admin_a, ledger, party):
    with company_context(company_a):
        party_services.set_party_active(party, is_active=False, user=admin_a)
        assert db_rejects(_entry(company_a, admin_a, ledger, party_411=party.pk)) == CHECK_VIOLATION


def test_raw_reversal_with_inactive_party_from_the_original_is_accepted(
    company_a, admin_a, ledger, party
):
    with company_context(company_a):
        original = post(
            admin_a,
            [line(ledger["411"], debit="100", party=party), line(ledger["701"], credit="100")],
            date=DAY,
        )
        # Por SQL: el saldo cero para desactivar (D-062) es regla del servicio, como en
        # las cuentas (D-014); aquí se prueba solo el trigger.
        sql("UPDATE parties_party SET is_active = false WHERE id = %s", [party.pk])
        db_accepts(
            _entry(
                company_a,
                admin_a,
                ledger,
                party_411=party.pk,
                reversal_of_id=original.pk,
                storno=True,
            )
        )


def test_raw_reversal_with_inactive_party_not_in_the_original_is_rejected(
    company_a, admin_a, ledger, party
):
    with company_context(company_a):
        other = make_party(admin_a, "Otro")
        original = post(
            admin_a,
            [line(ledger["411"], debit="100", party=other), line(ledger["701"], credit="100")],
        )
        party_services.set_party_active(party, is_active=False, user=admin_a)
        state = db_rejects(
            _entry(
                company_a,
                admin_a,
                ledger,
                party_411=party.pk,
                reversal_of_id=original.pk,
                storno=True,
            )
        )
        assert state == CHECK_VIOLATION


def test_reversal_mirror_mismatch_on_party_is_rejected(company_a, admin_a, ledger, party):
    """Mismas cuentas e importes, distinto tercero (ambos activos): no es el espejo."""
    with company_context(company_a):
        other = make_party(admin_a, "Otro cliente")
        original = post(
            admin_a,
            [line(ledger["411"], debit="100", party=party), line(ledger["701"], credit="100")],
        )
        state = db_rejects(
            _entry(
                company_a,
                admin_a,
                ledger,
                party_411=other.pk,
                reversal_of_id=original.pk,
                storno=True,
            )
        )
        assert state == CHECK_VIOLATION


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def test_party_of_an_existing_line_cannot_be_updated(company_a, admin_a, ledger, party):
    with company_context(company_a):
        other = make_party(admin_a, "Otro")
        entry = post(
            admin_a,
            [line(ledger["411"], debit="100", party=party), line(ledger["701"], credit="100")],
        )
        state = _sqlstate(
            lambda: sql(
                "UPDATE accounting_journalentryline SET party_id = %s WHERE entry_id = %s "
                "AND line_no = 1",
                [other.pk, entry.pk],
            )
        )
        assert state == INSUFFICIENT_PRIVILEGE
        assert entry.lines.get(line_no=1).party_id == party.pk


def test_party_cannot_be_deleted_even_with_lines(company_a, admin_a, ledger, party):
    with company_context(company_a):
        post(
            admin_a,
            [line(ledger["411"], debit="100", party=party), line(ledger["701"], credit="100")],
        )
        state = _sqlstate(lambda: sql("DELETE FROM parties_party WHERE id = %s", [party.pk]))
        assert state == INSUFFICIENT_PRIVILEGE


def test_line_table_is_still_append_only_with_the_new_column():
    can_update, can_delete = sql(
        "SELECT has_column_privilege(current_user, 'accounting_journalentryline', 'party_id', "
        "'UPDATE'), has_table_privilege(current_user, 'accounting_journalentryline', 'DELETE')"
    )[0]
    assert not can_update and not can_delete
    (can_insert,) = sql(
        "SELECT has_column_privilege(current_user, 'accounting_journalentryline', 'party_id', "
        "'INSERT')"
    )[0]
    assert can_insert
