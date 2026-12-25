"""Auditoría (regla 6) y aislamiento multiempresa (regla 4) de la contabilidad."""

import pytest

from apps.accounting import services
from apps.accounting.models import Account, JournalEntry, JournalEntryLine, Sequence
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import NoActiveCompanyError, company_context

from .helpers import (
    INSUFFICIENT_PRIVILEGE,
    db_rejects,
    raw_account,
    reverse_entry,
    simple_entry,
    sql,
)

pytestmark = pytest.mark.django_db

TABLES = [
    "accounting_account",
    "accounting_sequence",
    "accounting_journalentry",
    "accounting_journalentryline",
]


# --------------------------------------------------------------------------- auditoría


def test_create_account_leaves_audit_in_active_company(company_a, company_b, admin_a):
    with company_context(company_a):
        services.create_account(code="6", name="Compras", user=admin_a)
        account = services.create_account(code="601", name="Mercaderías", user=admin_a)
        log = AuditLog.objects.get(object_type="accounting.Account", object_id=str(account.pk))
        assert log.company_id == company_a.pk
        assert log.user == admin_a
        assert log.action == AuditAction.CREATE
        assert log.created_at is not None
        assert log.changes == {
            "code": "601",
            "name": "Mercaderías",
            "parent": "6",
            "adopted_children": [],
            "allows_posting": True,
            "requires_party": False,
        }
    with company_context(company_b):
        assert not AuditLog.objects.filter(object_type="accounting.Account").exists()


def test_create_entry_leaves_audit_in_active_company(company_a, company_b, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="2500")
        log = AuditLog.objects.get(object_type="accounting.JournalEntry", object_id=str(entry.pk))
        assert log.company_id == company_a.pk
        assert log.user == admin_a
        assert log.action == AuditAction.CREATE
        assert log.changes == {
            "number": "OD-2026-000001",
            "registration_number": 1,
            "fiscal_year": entry.fiscal_year_id,
            "posting_number": 1,
            "journal": "OD",
            "date": "2026-03-01",
            "description": "Asiento de prueba",
            "document_reference": "FAC-2026-0001",
            "document_date": None,
            "reversal_of": None,
            "lines": [
                {
                    "account": "601",
                    "debit": "2500",
                    "credit": "0",
                    "currency": None,
                    "amount_currency": None,
                    "exchange_rate": None,
                    "party": None,
                },
                {
                    "account": "571",
                    "debit": "0",
                    "credit": "2500",
                    "currency": None,
                    "amount_currency": None,
                    "exchange_rate": None,
                    "party": None,
                },
            ],
        }
    with company_context(company_b):
        assert not AuditLog.objects.filter(object_type="accounting.JournalEntry").exists()


def test_failed_entry_leaves_no_audit(company_a, ledger_a, admin_a):
    with company_context(company_a):
        before = AuditLog.objects.count()
        with pytest.raises(services.AccountingError):
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="-1")
        assert AuditLog.objects.count() == before


# --------------------------------------------------------------------------- aislamiento


@pytest.fixture
def data_a(company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        reverse_entry(entry, date=entry.date, user=admin_a)
    return entry


def test_company_b_does_not_see_accounting_data_of_a_through_orm(data_a, company_b):
    with company_context(company_b):
        assert not Account.objects.exists()
        assert not JournalEntry.objects.exists()
        assert not JournalEntryLine.objects.exists()
        assert not Sequence.objects.exists()
        with pytest.raises(JournalEntry.DoesNotExist):
            JournalEntry.objects.get(pk=data_a.pk)


@pytest.mark.parametrize("table", TABLES)
def test_company_b_does_not_see_accounting_data_of_a_through_raw_sql(
    data_a, company_a, company_b, table
):
    with company_context(company_a):
        assert sql(f"SELECT count(*) FROM {table}")[0][0] > 0  # noqa: S608
    with company_context(company_b):
        assert sql(f"SELECT count(*) FROM {table}") == [(0,)]  # noqa: S608
        # Ni filtrando explícitamente por la empresa ajena.
        rows = sql(f"SELECT count(*) FROM {table} WHERE company_id = %s", [company_a.pk])  # noqa: S608
        assert rows == [(0,)]


@pytest.mark.parametrize("table", TABLES)
def test_accounting_data_is_invisible_without_active_company(data_a, table):
    assert sql(f"SELECT count(*) FROM {table}") == [(0,)]  # noqa: S608


def test_accounting_managers_fail_without_active_company(data_a):
    for model in (Account, JournalEntry, JournalEntryLine, Sequence):
        with pytest.raises(NoActiveCompanyError):
            list(model.objects.all())


def test_company_b_cannot_modify_accounts_of_a(data_a, company_a, company_b, ledger_a):
    account = ledger_a["601"]
    with company_context(company_b):
        rows = sql(
            "UPDATE accounting_account SET name = 'hackeada' WHERE id = %s RETURNING id",
            [account.pk],
        )
        assert rows == []  # la RLS oculta la fila: no se actualiza nada
        with pytest.raises(PermissionError):
            account.name = "hackeada"
            account.save()
    with company_context(company_a):
        account.refresh_from_db()
        assert account.name == "Compras de mercaderías"


def test_company_b_cannot_insert_account_for_company_a(company_a, company_b):
    with company_context(company_b):
        assert db_rejects(lambda: raw_account(company_a.pk, "601")) == INSUFFICIENT_PRIVILEGE


def test_company_b_cannot_rename_or_deactivate_account_of_a(data_a, company_b, ledger_a, admin_b):
    with company_context(company_b):
        with pytest.raises(Account.DoesNotExist):
            services.rename_account(ledger_a["601"], name="x", user=admin_b)
        with pytest.raises(Account.DoesNotExist):
            services.set_account_active(ledger_a["601"], is_active=False, user=admin_b)
