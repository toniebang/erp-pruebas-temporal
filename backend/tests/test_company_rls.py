"""RLS de core_company (migración core 0006), por SQL directo con el rol de la aplicación.

SELECT e INSERT abiertos (la autenticación lee la empresa antes de fijarla); UPDATE solo
de la empresa activa; DELETE prohibido.
"""

import pytest
from django.contrib import admin
from django.db import DatabaseError, connection, transaction

from apps.core.models import Company
from apps.core.tenancy import company_context
from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

INSUFFICIENT_PRIVILEGE = "42501"


def _sql(statement, params=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def _rename(company, name):
    """UPDATE por SQL; devuelve cuántas filas cambió."""
    return _sql(
        "WITH u AS (UPDATE core_company SET name = %s WHERE id = %s RETURNING 1) "
        "SELECT count(*) FROM u",
        [name, company.pk],
    )[0][0]


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return excinfo.value.__cause__.sqlstate


def test_runs_as_application_role():
    assert _sql("SELECT current_user")[0][0] != "erp_owner"
    assert _sql("SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user")[0][0] is False


def test_rls_is_forced_on_core_company():
    enabled, forced = _sql(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'core_company'"
    )[0]
    assert enabled and forced


def test_all_companies_are_readable_without_active_company(company_a, company_b):
    ids = {row[0] for row in _sql("SELECT id FROM core_company")}
    assert {company_a.pk, company_b.pk} <= ids


@pytest.mark.parametrize("active", ["none", "other"])
def test_update_of_a_company_that_is_not_active_changes_nothing(company_a, company_b, active):
    if active == "none":
        assert _rename(company_a, "Hackeada") == 0
    else:
        with company_context(company_b):
            assert _rename(company_a, "Hackeada") == 0
    company_a.refresh_from_db()
    assert company_a.name == "Empresa A"


def test_update_of_the_active_company_is_allowed(company_a):
    with company_context(company_a):
        assert _rename(company_a, "Nuevo nombre") == 1
    company_a.refresh_from_db()
    assert company_a.name == "Nuevo nombre"


def test_active_company_cannot_be_turned_into_another_id(company_a, company_b):
    with company_context(company_a):
        assert (
            _sqlstate(
                lambda: _sql(
                    "UPDATE core_company SET id = %s WHERE id = %s", [10_000_000, company_a.pk]
                )
            )
            == INSUFFICIENT_PRIVILEGE
        )


@pytest.mark.parametrize("active", [False, True])
def test_delete_is_denied(company_a, active):
    def delete():
        _sql("DELETE FROM core_company WHERE id = %s", [company_a.pk])

    if active:
        with company_context(company_a):
            assert _sqlstate(delete) == INSUFFICIENT_PRIVILEGE
    else:
        assert _sqlstate(delete) == INSUFFICIENT_PRIVILEGE
    assert Company.all_objects.filter(pk=company_a.pk).exists()


def test_insert_is_allowed_without_active_company():
    _sql(INSERT_COMPANY_SQL, ["Nueva"])
    assert Company.all_objects.filter(name="Nueva").exists()


def test_orm_update_outside_context_does_not_touch_the_row(company_a):
    """Un UPDATE del ORM fuera de contexto no modifica la fila (0 filas)."""
    assert Company.all_objects.filter(pk=company_a.pk).update(name="Fuera de contexto") == 0
    company_a.refresh_from_db()
    assert company_a.name == "Empresa A"


def test_admin_saves_existing_company_inside_its_context(company_a):
    """El admin guarda una empresa existente dentro de su company_context."""
    model_admin = admin.site._registry[Company]
    company_a.name = "Desde el admin"
    model_admin.save_model(request=None, obj=company_a, form=None, change=True)
    company_a.refresh_from_db()
    assert company_a.name == "Desde el admin"
