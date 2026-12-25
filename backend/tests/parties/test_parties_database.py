"""Garantías de la base para ``parties_party`` (migración parties 0001), por SQL directo
con el rol de la aplicación: RLS, sin borrado ni vaciado, UPDATE solo de columnas
editables, campos de creación inmutables, unicidad con la empresa y CHECK de formato."""

import pytest
from django.db import DatabaseError, transaction

from apps.core.tenancy import company_context
from apps.parties.models import Party
from tests.accounting.helpers import (
    CHECK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    UNIQUE_VIOLATION,
    db_accepts,
    db_rejects,
    sql,
)
from tests.accounting.party_data import make_party

pytestmark = pytest.mark.django_db


def _insert(
    company_id, user_id, *, name="Directo", code="", tax_id="", country="GQ", kind="company"
):
    return lambda: sql(
        "INSERT INTO parties_party (company_id, code, name, trade_name, kind, is_customer, "
        "is_supplier, tax_id, country, legal_form, trade_register_number, address, city, "
        "email, phone, notes, is_active, created_at, created_by_id) VALUES "
        "(%s, %s, %s, '', %s, true, false, %s, %s, '', '', '', '', '', '', '', true, now(), %s)",
        [company_id, code, name, kind, tax_id, country, user_id],
    )


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def test_table_has_forced_rls_and_app_role_cannot_delete_or_truncate():
    enabled, forced = sql(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'parties_party'"
    )[0]
    assert enabled and forced
    can = sql(
        "SELECT has_table_privilege(current_user, 'parties_party', 'DELETE'), "
        "has_table_privilege(current_user, 'parties_party', 'TRUNCATE'), "
        "has_table_privilege(current_user, 'parties_party', 'UPDATE'), "
        "has_table_privilege(current_user, 'parties_party', 'INSERT')"
    )[0]
    assert can == (False, False, False, True)


@pytest.mark.parametrize(
    ("column", "allowed"),
    [
        ("name", True),
        ("code", True),
        ("tax_id", True),
        ("is_active", True),
        ("notes", True),
        ("company_id", False),
        ("created_at", False),
        ("created_by_id", False),
        ("id", False),
    ],
)
def test_column_update_privileges(column, allowed):
    (granted,) = sql(
        "SELECT has_column_privilege(current_user, 'parties_party', %s, 'UPDATE')", [column]
    )[0]
    assert granted is allowed


def test_delete_and_truncate_are_rejected(company_a, admin_a):
    with company_context(company_a):
        party = make_party(admin_a)
        state = _sqlstate(lambda: sql("DELETE FROM parties_party WHERE id = %s", [party.pk]))
        assert state == INSUFFICIENT_PRIVILEGE
        assert _sqlstate(lambda: sql("TRUNCATE parties_party")) == INSUFFICIENT_PRIVILEGE
        assert Party.objects.filter(pk=party.pk).exists()


@pytest.mark.parametrize(
    "assignment",
    ["company_id = company_id", "created_by_id = created_by_id", "created_at = now()"],
)
def test_update_of_creation_columns_is_rejected(company_a, admin_a, assignment):
    with company_context(company_a):
        party = make_party(admin_a)
        state = _sqlstate(
            lambda: sql(f"UPDATE parties_party SET {assignment} WHERE id = %s", [party.pk])  # noqa: S608
        )
        assert state == INSUFFICIENT_PRIVILEGE


def test_editable_columns_can_be_updated_by_sql(company_a, admin_a):
    with company_context(company_a):
        party = make_party(admin_a)
        db_accepts(lambda: sql("UPDATE parties_party SET city = 'Bata' WHERE id = %s", [party.pk]))
        party.refresh_from_db()
        assert party.city == "Bata"


def test_guard_trigger_exists_for_update_delete_and_truncate():
    triggers = dict(
        sql(
            "SELECT tgname, tgenabled FROM pg_trigger "
            "WHERE tgrelid = 'parties_party'::regclass AND NOT tgisinternal"
        )
    )
    assert triggers.keys() >= {"parties_party_guard", "parties_party_no_truncate"}
    assert "D" not in triggers.values()


def test_rls_hides_other_company_rows(company_a, company_b, admin_a):
    with company_context(company_a):
        party = make_party(admin_a)
    with company_context(company_b):
        assert sql("SELECT id FROM parties_party WHERE id = %s", [party.pk]) == []
        sql("UPDATE parties_party SET name = 'Robado' WHERE id = %s", [party.pk])
    with company_context(company_a):
        party.refresh_from_db()
        assert party.name == "Cliente Uno SA"


def test_insert_into_another_company_is_rejected_by_rls(company_a, company_b, admin_a):
    with company_context(company_a):
        state = _sqlstate(_insert(company_b.pk, admin_a.pk))
        assert state == INSUFFICIENT_PRIVILEGE  # 42501: WITH CHECK de la política


@pytest.mark.parametrize(
    ("fields", "state"),
    [
        ({"name": "   "}, CHECK_VIOLATION),
        ({"name": " 　"}, CHECK_VIOLATION),
        ({"code": "cli1"}, CHECK_VIOLATION),
        ({"code": "-X"}, CHECK_VIOLATION),
        ({"tax_id": "abc"}, CHECK_VIOLATION),
        ({"tax_id": "AB C"}, CHECK_VIOLATION),
        ({"tax_id": "ÑIF"}, CHECK_VIOLATION),
        ({"country": "gq"}, CHECK_VIOLATION),
        ({"country": "G1"}, CHECK_VIOLATION),
        ({"kind": "other"}, CHECK_VIOLATION),
    ],
)
def test_check_constraints(company_a, admin_a, fields, state):
    with company_context(company_a):
        assert db_rejects(_insert(company_a.pk, admin_a.pk, **fields)) == state


@pytest.mark.parametrize("value", ["A\nB", "A\x07", "AB\u202e", "A\u200bB"])
def test_anif_code_rejects_control_and_format_characters_by_sql(company_a, admin_a, value):
    with company_context(company_a):
        party = make_party(admin_a)
        state = _sqlstate(
            lambda: sql("UPDATE parties_party SET anif_code = %s WHERE id = %s", [value, party.pk])
        )
        assert state == CHECK_VIOLATION


def test_anif_code_column_is_updatable_by_the_app(company_a, admin_a):
    with company_context(company_a):
        party = make_party(admin_a)
        db_accepts(
            lambda: sql("UPDATE parties_party SET anif_code = 'ANIF-1' WHERE id = %s", [party.pk])
        )
        party.refresh_from_db()
        assert party.anif_code == "ANIF-1"


def test_valid_raw_insert_is_accepted(company_a, admin_a):
    with company_context(company_a):
        db_accepts(_insert(company_a.pk, admin_a.pk, code="C-1", tax_id="AB-12/3"))


def test_unique_code_and_tax_id_per_company_only_when_set(company_a, company_b, admin_a, admin_b):
    with company_context(company_a):
        db_accepts(_insert(company_a.pk, admin_a.pk, code="C1", tax_id="N1"))
        assert db_rejects(_insert(company_a.pk, admin_a.pk, code="C1")) == UNIQUE_VIOLATION
        assert db_rejects(_insert(company_a.pk, admin_a.pk, tax_id="N1")) == UNIQUE_VIOLATION
        db_accepts(_insert(company_a.pk, admin_a.pk))
        db_accepts(_insert(company_a.pk, admin_a.pk))
    with company_context(company_b):
        db_accepts(_insert(company_b.pk, admin_b.pk, code="C1", tax_id="N1"))
