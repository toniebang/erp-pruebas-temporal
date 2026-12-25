"""Primera barrera: el manager y el contexto de empresa en Python."""

import pytest
from django.db import connection

from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import (
    DB_SETTING,
    NoActiveCompanyError,
    _activate,
    company_context,
    get_current_company_id,
)


def _db_company_setting():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting(%s, true)", [DB_SETTING])
        return cursor.fetchone()[0] or None


@pytest.mark.django_db
def test_tenant_manager_without_active_company_raises(audit_rows):
    with pytest.raises(NoActiveCompanyError):
        list(AuditLog.objects.all())


@pytest.mark.django_db
def test_tenant_manager_only_returns_rows_of_active_company(audit_rows, company_a):
    row_a, _ = audit_rows
    with company_context(company_a):
        rows = list(AuditLog.objects.all())
    # Además de row_a, la auditoría del diario "OD" de company_a (se crea con la empresa).
    assert row_a in rows
    assert {r.company_id for r in rows} == {company_a.pk}
    assert sorted(r.object_type for r in rows) == ["accounting.Journal", "test.A"]


@pytest.mark.django_db
def test_tenant_save_assigns_active_company(company_a):
    with company_context(company_a):
        row = AuditLog.objects.create(action=AuditAction.CREATE, object_type="t", object_id="1")
    assert row.company_id == company_a.pk


@pytest.mark.django_db
def test_tenant_save_rejects_row_of_another_company(company_a, company_b):
    with company_context(company_a), pytest.raises(PermissionError):
        AuditLog.objects.create(
            company=company_b, action=AuditAction.CREATE, object_type="t", object_id="1"
        )


@pytest.mark.django_db
def test_tenant_save_without_active_company_raises(company_a):
    with pytest.raises(NoActiveCompanyError):
        AuditLog(company=company_a, action=AuditAction.CREATE, object_type="t").save()


@pytest.mark.django_db
def test_company_context_restores_previous_company_in_python_and_db(company_a, company_b):
    with company_context(company_a):
        with company_context(company_b):
            assert get_current_company_id() == company_b.pk
            assert _db_company_setting() == str(company_b.pk)
        assert get_current_company_id() == company_a.pk
        assert _db_company_setting() == str(company_a.pk)
    assert get_current_company_id() is None
    assert _db_company_setting() is None


@pytest.mark.django_db
def test_company_context_is_cleared_after_exception(company_a):
    with pytest.raises(ZeroDivisionError), company_context(company_a):
        1 / 0  # noqa: B018
    assert get_current_company_id() is None
    assert _db_company_setting() is None


@pytest.mark.django_db
def test_activation_outside_transaction_raises(company_a, monkeypatch):
    from django.db import connections

    monkeypatch.setattr(connections["default"], "in_atomic_block", False)
    with pytest.raises(RuntimeError):
        _activate(company_a)


@pytest.mark.django_db
def test_residual_python_company_is_not_inherited(company_a, company_b):
    """Si quedó una empresa fijada en Python sin su transacción, no se reutiliza."""
    from apps.core import tenancy

    token = tenancy._current_company_id.set(company_a.pk)  # simula un contexto huérfano
    try:
        with pytest.raises(RuntimeError, match="residual"), company_context(company_b):
            pass
    finally:
        tenancy._current_company_id.reset(token)


@pytest.mark.django_db
def test_company_context_resets_python_context_even_if_db_reset_fails(company_a, monkeypatch):
    """Si restaurar la empresa en Postgres falla al salir (transacción rota), el hilo no
    debe quedarse con una empresa residual."""
    from apps.core import tenancy

    real = tenancy._set_db_company
    calls = {"n": 0}

    def failing_on_exit(company_id):
        calls["n"] += 1
        if calls["n"] == 2:  # 1ª llamada: activar; 2ª: restaurar al salir
            raise RuntimeError("base de datos rota")
        real(company_id)

    monkeypatch.setattr(tenancy, "_set_db_company", failing_on_exit)
    with pytest.raises(RuntimeError, match="rota"), company_context(company_a):
        pass
    assert get_current_company_id() is None
