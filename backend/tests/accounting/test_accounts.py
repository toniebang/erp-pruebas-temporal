"""Plan de cuentas: jerarquía por prefijo, códigos, unicidad y garantías en la base."""

import pytest
from django.db import IntegrityError, transaction

from apps.accounting import services
from apps.accounting.models import Account
from apps.accounting.services import AccountingError
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    UNIQUE_VIOLATION,
    db_accepts,
    db_rejects,
    member_of_active_company,
    raw_account,
    simple_entry,
    sql,
)

pytestmark = pytest.mark.django_db


def _create(code, user=None, name=None):
    user = user or member_of_active_company()
    return services.create_account(code=code, name=name or f"Cuenta {code}", user=user)


def _parent_code(code):
    account = Account.objects.get(code=code)
    return account.parent.code if account.parent_id else None


# --------------------------------------------------------------------------- jerarquía


def test_parent_is_the_existing_account_with_the_longest_code_prefix(company_a):
    with company_context(company_a):
        _create("6")
        _create("601")
        _create("6011")
        _create("7")
        assert _parent_code("6") is None
        assert _parent_code("601") == "6"
        assert _parent_code("6011") == "601"
        assert _parent_code("7") is None


def test_account_without_any_prefix_account_has_no_parent(company_a):
    with company_context(company_a):
        _create("601")
        assert _parent_code("601") is None


def test_inserting_intermediate_account_reassigns_existing_children(company_a, admin_a):
    with company_context(company_a):
        _create("6")
        _create("6011")
        _create("6012")
        _create("6021")
        intermediate = _create("601", user=admin_a)
        assert _parent_code("601") == "6"
        assert _parent_code("6011") == "601"
        assert _parent_code("6012") == "601"
        assert _parent_code("6021") == "6"  # no empieza por 601
        log = AuditLog.objects.get(object_type="accounting.Account", object_id=str(intermediate.pk))
        assert sorted(log.changes["adopted_children"]) == ["6011", "6012"]


def test_inserting_intermediate_root_account_adopts_parentless_accounts(company_a):
    with company_context(company_a):
        _create("6011")
        _create("6012")
        _create("6")
        assert _parent_code("6011") == "6"
        assert _parent_code("6012") == "6"


def test_intermediate_account_does_not_adopt_grandchildren_directly(company_a):
    with company_context(company_a):
        _create("6011")
        _create("60111")
        _create("601")
        assert _parent_code("6011") == "601"
        assert _parent_code("60111") == "6011"


# --------------------------------------------------------------------------- código


@pytest.mark.parametrize("code", ["60A", "", "  ", "6-01", "6.01", "６０１", "601 1", "-601"])
def test_account_code_must_be_ascii_digits_only(company_a, code):
    with company_context(company_a), pytest.raises(AccountingError):
        _create(code)


def test_account_code_surrounding_spaces_are_stripped(company_a):
    with company_context(company_a):
        assert _create(" 601 ").code == "601"


def test_account_name_is_required(company_a):
    with company_context(company_a), pytest.raises(AccountingError):
        services.create_account(code="601", name="   ", user=member_of_active_company())


def test_database_rejects_non_digit_account_code(company_a):
    with company_context(company_a):
        assert db_rejects(lambda: raw_account(company_a.pk, "60A")) == CHECK_VIOLATION
        assert db_rejects(lambda: raw_account(company_a.pk, "")) == CHECK_VIOLATION
        db_accepts(lambda: raw_account(company_a.pk, "601"))


def test_orm_save_with_non_digit_code_is_rejected_by_database(company_a):
    with company_context(company_a), pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.create(code="ABC", name="x")


def test_account_code_is_unique_within_a_company(company_a):
    with company_context(company_a):
        _create("601")
        with pytest.raises(AccountingError):
            _create("601")
        assert db_rejects(lambda: raw_account(company_a.pk, "601")) == UNIQUE_VIOLATION


def test_same_account_code_can_exist_in_different_companies(company_a, company_b):
    with company_context(company_a):
        a = _create("601")
    with company_context(company_b):
        b = _create("601")
    assert a.pk != b.pk
    assert (a.company_id, b.company_id) == (company_a.pk, company_b.pk)


# --------------------------------------------------------------------------- inmutables


def test_database_forbids_changing_account_code(company_a):
    with company_context(company_a):
        account = _create("601")
        state = db_rejects(
            lambda: sql("UPDATE accounting_account SET code = '602' WHERE id = %s", [account.pk])
        )
        assert state == CHECK_VIOLATION


def test_database_forbids_moving_account_to_another_company(company_a, company_b):
    with company_context(company_a):
        account = _create("601")
        state = db_rejects(
            lambda: sql(
                "UPDATE accounting_account SET company_id = %s WHERE id = %s",
                [company_b.pk, account.pk],
            )
        )
        # El trigger de guarda se ejecuta antes que la comprobación de la RLS.
        assert state == CHECK_VIOLATION


def test_database_allows_renaming_account_with_update(company_a):
    """Control positivo: el rol de la aplicación sí puede actualizar otros campos."""
    with company_context(company_a):
        account = _create("601")
        db_accepts(
            lambda: sql("UPDATE accounting_account SET name = 'Otra' WHERE id = %s", [account.pk])
        )


def test_database_forbids_deleting_accounts(company_a):
    with company_context(company_a):
        account = _create("601")
        state = db_rejects(
            lambda: sql("DELETE FROM accounting_account WHERE id = %s", [account.pk])
        )
        assert state == INSUFFICIENT_PRIVILEGE


def test_database_forbids_deleting_sequences(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        assert db_rejects(lambda: sql("DELETE FROM accounting_sequence")) == INSUFFICIENT_PRIVILEGE


# --------------------------------------------------------------------------- movimientos


def test_service_rejects_subaccount_of_account_with_movements(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        with pytest.raises(AccountingError):
            _create("6011")
        assert not Account.objects.filter(code="6011").exists()


def test_database_rejects_subaccount_of_account_with_movements(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        parent_id = ledger_a["601"].pk
        state = db_rejects(lambda: raw_account(company_a.pk, "6011", parent_id))
        assert state == CHECK_VIOLATION


def test_database_rejects_reparenting_under_account_with_movements(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        child = Account.objects.create(code="6019", name="Hija")  # sin padre
        state = db_rejects(
            lambda: sql(
                "UPDATE accounting_account SET parent_id = %s WHERE id = %s",
                [ledger_a["601"].pk, child.pk],
            )
        )
        assert state == CHECK_VIOLATION


def test_creating_parent_above_account_with_movements_is_allowed(company_a, ledger_a, admin_a):
    """Una cuenta con movimientos puede pasar a tener padre (sigue siendo hoja)."""
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        _create("60")
        assert _parent_code("601") == "60"


def test_database_rejects_parent_whose_code_is_not_a_prefix(company_a):
    with company_context(company_a):
        parent = _create("601")
        state = db_rejects(lambda: raw_account(company_a.pk, "7011", parent.pk))
        assert state == CHECK_VIOLATION
        db_accepts(lambda: raw_account(company_a.pk, "6011", parent.pk))


def test_database_rejects_update_to_non_prefix_parent(company_a):
    with company_context(company_a):
        parent = _create("601")
        other = _create("7011")
        state = db_rejects(
            lambda: sql(
                "UPDATE accounting_account SET parent_id = %s WHERE id = %s",
                [parent.pk, other.pk],
            )
        )
        assert state == CHECK_VIOLATION


def test_database_rejects_account_as_its_own_parent(company_a):
    with company_context(company_a):
        account = _create("601")
        state = db_rejects(
            lambda: sql("UPDATE accounting_account SET parent_id = id WHERE id = %s", [account.pk])
        )
        assert state == CHECK_VIOLATION


def test_database_rejects_parent_from_another_company(company_a, company_b):
    with company_context(company_b):
        foreign_parent = _create("601")
    with company_context(company_a):
        state = db_rejects(lambda: raw_account(company_a.pk, "6011", foreign_parent.pk))
        assert state == CHECK_VIOLATION  # la RLS oculta el padre al trigger de guarda


# --------------------------------------------------------------------------- auditoría


def test_rename_account_changes_name_and_leaves_audit(company_a, admin_a):
    with company_context(company_a):
        account = _create("601", name="Compras")
        services.rename_account(account, name="Compras de mercaderías", user=admin_a)
        account.refresh_from_db()
        assert account.name == "Compras de mercaderías"
        log = AuditLog.objects.get(action=AuditAction.UPDATE, object_id=str(account.pk))
        assert log.user == admin_a
        assert log.object_type == "accounting.Account"
        assert log.changes == {"name": ["Compras", "Compras de mercaderías"]}


def test_rename_account_to_same_name_leaves_no_audit(company_a, admin_a):
    with company_context(company_a):
        account = _create("601", name="Compras")
        services.rename_account(account, name=" Compras ", user=admin_a)
        assert not AuditLog.objects.filter(action=AuditAction.UPDATE).exists()


def test_rename_account_rejects_empty_name(company_a, admin_a):
    with company_context(company_a):
        account = _create("601")
        with pytest.raises(AccountingError):
            services.rename_account(account, name="  ", user=admin_a)


def test_deactivate_and_reactivate_account_leave_audit(company_a, admin_a):
    with company_context(company_a):
        account = _create("601")
        services.set_account_active(account, is_active=False, user=admin_a)
        account.refresh_from_db()
        assert account.is_active is False
        services.set_account_active(account, is_active=True, user=admin_a)
        account.refresh_from_db()
        assert account.is_active is True
        logs = list(AuditLog.objects.filter(action=AuditAction.UPDATE).order_by("id"))
        assert [log.changes for log in logs] == [
            {"is_active": [True, False]},
            {"is_active": [False, True]},
        ]
        assert all(log.user == admin_a for log in logs)
