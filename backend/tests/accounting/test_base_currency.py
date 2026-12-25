"""La moneda base de una empresa no cambia si ya tiene asientos (servicio y Postgres).

Sus importes están en la moneda base: cambiarla reinterpretaría todos los asientos.
"""

import pytest

from apps.accounting import services
from apps.accounting.services import AccountingError
from apps.core.models import AuditAction, AuditLog, Company, Currency
from apps.core.tenancy import company_context

from .helpers import CHECK_VIOLATION, db_accepts, db_rejects, simple_entry, sql

pytestmark = pytest.mark.django_db


@pytest.fixture
def with_entry(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    return company_a


def _set_currency_sql(company, currency):
    return lambda: sql(
        "UPDATE core_company SET base_currency = %s WHERE id = %s", [currency, company.pk]
    )


def test_service_changes_currency_of_company_without_entries(company_a, admin_a):
    with company_context(company_a):
        company = services.change_base_currency(currency=Currency.EUR, user=admin_a)
        assert company.base_currency == Currency.EUR
        log = AuditLog.objects.get(object_type="core.Company", object_id=str(company_a.pk))
        assert log.action == AuditAction.UPDATE
        assert log.changes == {"base_currency": ["XAF", "EUR"]}
    company_a.refresh_from_db()
    assert company_a.base_currency == Currency.EUR


def test_service_rejects_currency_change_of_company_with_entries(with_entry, admin_a):
    with company_context(with_entry), pytest.raises(AccountingError, match="asientos"):
        services.change_base_currency(currency=Currency.EUR, user=admin_a)
    with_entry.refresh_from_db()
    assert with_entry.base_currency == Currency.XAF


def test_service_rejects_unknown_currency(company_a, admin_a):
    with company_context(company_a), pytest.raises(AccountingError, match="no admitida"):
        services.change_base_currency(currency="GBP", user=admin_a)


def test_database_rejects_currency_change_of_company_with_entries(with_entry):
    with company_context(with_entry):
        assert db_rejects(_set_currency_sql(with_entry, "EUR")) == CHECK_VIOLATION


@pytest.mark.parametrize("active", ["none", "other"])
def test_update_outside_its_own_context_reveals_nothing(with_entry, company_a, company_b, active):
    """RLS de core_company (core 0006): fuera de su propio contexto, el UPDATE afecta a
    0 filas sin error, tenga o no asientos la empresa: el trigger no llega a ejecutarse
    y no revela si los tiene."""

    def attempt(company):
        return sql(
            "WITH u AS (UPDATE core_company SET base_currency = 'EUR' WHERE id = %s "
            "RETURNING 1) SELECT count(*) FROM u",
            [company.pk],
        )[0][0]

    # company_a tiene asientos (with_entry); company_b no.
    if active == "none":
        results = (attempt(company_a), attempt(company_b))
    else:
        with company_context(company_b):
            results = (attempt(company_a), 0)
    assert results == (0, 0)
    for company in (company_a, company_b):
        company.refresh_from_db()
        assert company.base_currency == Currency.XAF


def test_orm_save_with_new_currency_is_rejected(with_entry):
    with company_context(with_entry):
        company = Company.objects.get(pk=with_entry.pk)
        company.base_currency = Currency.USD
        assert db_rejects(company.save) == CHECK_VIOLATION


def test_database_allows_currency_change_without_entries(company_a):
    with company_context(company_a):
        db_accepts(_set_currency_sql(company_a, "EUR"))
    company_a.refresh_from_db()
    assert company_a.base_currency == Currency.EUR


def test_database_allows_other_changes_of_company_with_entries(with_entry):
    with company_context(with_entry):
        db_accepts(
            lambda: sql(
                "UPDATE core_company SET name = 'Nuevo nombre' WHERE id = %s", [with_entry.pk]
            )
        )
    with_entry.refresh_from_db()
    assert with_entry.name == "Nuevo nombre"


def test_trigger_restores_the_active_company(company_a):
    """El trigger fija app.company_id a la empresa modificada para consultar sus
    asientos; después debe dejar la empresa activa como estaba."""
    with company_context(company_a):
        sql("UPDATE core_company SET base_currency = 'EUR' WHERE id = %s", [company_a.pk])
        assert sql("SELECT current_setting('app.company_id', true)")[0][0] == str(company_a.pk)
