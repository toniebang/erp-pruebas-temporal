"""Segunda barrera: la RLS de Postgres, probada con SQL directo (sin el manager de Django)."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.tenancy import company_context

pytestmark = pytest.mark.django_db

# insufficient_privilege: lo devuelven tanto la RLS como la falta de permisos.
# Se compara el código y no el mensaje, que depende del idioma del servidor.
RLS_VIOLATION = "42501"


def _sqlstate(excinfo):
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def _visible_object_types():
    with connection.cursor() as cursor:
        cursor.execute("SELECT object_type FROM core_auditlog ORDER BY object_type")
        return [row[0] for row in cursor.fetchall()]


def _raw_sql_in_savepoint(sql, params=None):
    """Ejecuta SQL en un savepoint para que un error no rompa la transacción de la prueba."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)


def _raw_insert(company_id):
    _raw_sql_in_savepoint(
        "INSERT INTO core_auditlog "
        "(company_id, action, object_type, object_id, changes, created_at) "
        "VALUES (%s, 'create', 'x', '1', '{}', now())",
        [company_id],
    )


def test_rls_without_active_company_shows_no_rows(audit_rows):
    assert _visible_object_types() == []


def test_rls_only_shows_rows_of_active_company(audit_rows, company_a, company_b):
    # Cada empresa tiene además la auditoría de su diario "OD" (se crea con la empresa).
    with company_context(company_a):
        assert _visible_object_types() == ["accounting.Journal", "test.A"]
    with company_context(company_b):
        assert _visible_object_types() == ["accounting.Journal", "test.B"]


def test_rls_rejects_insert_into_another_company(company_a, company_b):
    with company_context(company_a), pytest.raises(DatabaseError) as excinfo:
        _raw_insert(company_b.pk)
    assert _sqlstate(excinfo) == RLS_VIOLATION


def test_rls_rejects_insert_without_active_company(company_a):
    with pytest.raises(DatabaseError) as excinfo:
        _raw_insert(company_a.pk)
    assert _sqlstate(excinfo) == RLS_VIOLATION


def test_rls_allows_insert_into_active_company(company_a):
    with company_context(company_a):
        _raw_insert(company_a.pk)
        assert _visible_object_types() == ["accounting.Journal", "x"]


def test_auditlog_update_is_denied_to_app_role(audit_rows, company_a):
    with company_context(company_a), pytest.raises(DatabaseError) as excinfo:
        _raw_sql_in_savepoint("UPDATE core_auditlog SET object_id = 'x'")
    assert _sqlstate(excinfo) == RLS_VIOLATION


def test_auditlog_delete_is_denied_to_app_role(audit_rows, company_a):
    with company_context(company_a), pytest.raises(DatabaseError) as excinfo:
        _raw_sql_in_savepoint("DELETE FROM core_auditlog")
    assert _sqlstate(excinfo) == RLS_VIOLATION


def test_auditlog_truncate_is_denied_to_app_role(audit_rows):
    with pytest.raises(DatabaseError) as excinfo:
        _raw_sql_in_savepoint("TRUNCATE core_auditlog")
    assert _sqlstate(excinfo) == RLS_VIOLATION
