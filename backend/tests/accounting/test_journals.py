"""Diarios: modelo, servicio y garantías de la base (migraciones 0010-0012).

Numeración sin huecos por empresa, diario y año; no se contabiliza en un diario
desactivado (salvo reversiones, ver test_reversal.py); el código no cambia; los diarios
no se borran; aislamiento por empresa.
"""

import datetime

import pytest
from django.core.management import call_command
from django.db import DatabaseError, transaction

from apps.accounting import services
from apps.accounting.models import Journal, JournalEntry, Sequence
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Company, Role
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    UNIQUE_VIOLATION,
    db_accepts,
    db_rejects,
    line,
    member_of_active_company,
    od_journal,
    post,
    raw_entry,
    raw_line,
    series_key,
    simple_entry,
    sql,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx_a(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


def _sales(admin):
    return services.create_journal(code="VEN", name="Ventas", user=admin)


# --------------------------------------------------------------- diario por defecto


def test_every_new_company_gets_the_default_od_journal_with_audit(company_a):
    with company_context(company_a):
        journal = Journal.objects.get()
        log = AuditLog.objects.get(object_type="accounting.Journal")
    assert (journal.code, journal.name, journal.is_active) == ("OD", "Operaciones diversas", True)
    assert log.action == AuditAction.CREATE
    assert log.object_id == str(journal.pk)
    assert log.user is None
    assert log.changes == {"code": "OD", "name": "Operaciones diversas"}


def test_company_created_in_another_company_context_gets_its_own_journal(company_a):
    """La señal abre el contexto de la empresa nueva: el diario no cae en la activa."""
    with company_context(company_a):
        other = Company.all_objects.create(name="Otra")
        assert list(Journal.objects.values_list("code", flat=True)) == ["OD"]
    with company_context(other):
        assert Journal.objects.get().company_id == other.pk


def test_only_the_default_journal_is_seeded(make_user):
    """Los nombres de los diarios son convención, no norma: solo se crea "OD"."""
    make_user("jefe@example.com")
    call_command(
        "create_company", "Bata SA", "--admin-email", "jefe@example.com", "--subdomain", "bata-sa"
    )
    company = Company.all_objects.get(name="Bata SA")
    with company_context(company):
        assert list(Journal.objects.values_list("code", flat=True)) == ["OD"]


# --------------------------------------------------------------- crear y modificar


def test_create_journal_normalizes_code_and_leaves_audit(ctx_a, admin_a):
    journal = services.create_journal(code=" ven ", name=" Ventas ", user=admin_a)
    assert (journal.code, journal.name, journal.is_active) == ("VEN", "Ventas", True)
    log = AuditLog.objects.get(object_type="accounting.Journal", object_id=str(journal.pk))
    assert (log.action, log.user, log.changes) == (
        AuditAction.CREATE,
        admin_a,
        {"code": "VEN", "name": "Ventas"},
    )


@pytest.mark.parametrize("code", ["", "V", "1AB", "VENTAS", "VE-N", "VÉN", "V N", "ΑΒ"])
def test_create_journal_rejects_invalid_codes(ctx_a, admin_a, code):
    with pytest.raises(AccountingError, match="2 a 5"):
        services.create_journal(code=code, name="X", user=admin_a)
    assert Journal.objects.count() == 1


@pytest.mark.parametrize("code", ["OD", "VE", "BAN1", "A2345"])
def test_create_journal_accepts_valid_codes(ctx_a, admin_a, code):
    if code == "OD":
        with pytest.raises(AccountingError, match="Ya existe el diario OD"):
            services.create_journal(code=code, name="X", user=admin_a)
    else:
        assert services.create_journal(code=code, name="X", user=admin_a).code == code


@pytest.mark.parametrize("name", ["", "   ", None, "x" * 101])
def test_create_journal_rejects_invalid_names(ctx_a, admin_a, name):
    with pytest.raises(AccountingError):
        services.create_journal(code="VEN", name=name, user=admin_a)


def test_same_code_is_allowed_in_another_company(company_a, company_b, admin_a, admin_b):
    with company_context(company_a):
        _sales(admin_a)
    with company_context(company_b):
        assert _sales(admin_b).code == "VEN"


def test_rename_journal_keeps_code_and_leaves_audit(ctx_a, admin_a):
    journal = _sales(admin_a)
    services.rename_journal(journal, name="Ventas nacionales", user=admin_a)
    journal.refresh_from_db()
    assert (journal.code, journal.name) == ("VEN", "Ventas nacionales")
    log = AuditLog.objects.get(
        object_type="accounting.Journal", object_id=str(journal.pk), action=AuditAction.UPDATE
    )
    assert log.changes == {"name": ["Ventas", "Ventas nacionales"]}


def test_rename_to_the_same_name_leaves_no_audit(ctx_a, admin_a):
    journal = _sales(admin_a)
    services.rename_journal(journal, name="Ventas", user=admin_a)
    assert not AuditLog.objects.filter(action=AuditAction.UPDATE).exists()


def test_deactivate_and_activate_journal_leave_audit(ctx_a, admin_a):
    journal = _sales(admin_a)
    services.set_journal_active(journal, is_active=False, user=admin_a)
    services.set_journal_active(journal, is_active=False, user=admin_a)  # sin cambios
    services.set_journal_active(journal, is_active=True, user=admin_a)
    logs = AuditLog.objects.filter(action=AuditAction.UPDATE).order_by("id")
    assert [log.changes for log in logs] == [
        {"is_active": [True, False]},
        {"is_active": [False, True]},
    ]


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_only_admin_manages_journals(ctx_a, admin_a, role):
    journal = _sales(admin_a)
    user = member_of_active_company(role)
    with pytest.raises(NotAuthorizedError):
        services.create_journal(code="COM", name="Compras", user=user)
    with pytest.raises(NotAuthorizedError):
        services.rename_journal(journal, name="Otro", user=user)
    with pytest.raises(NotAuthorizedError):
        services.set_journal_active(journal, is_active=False, user=user)
    journal.refresh_from_db()
    assert (journal.name, journal.is_active) == ("Ventas", True)
    assert Journal.objects.count() == 2


def test_journal_services_require_a_user(ctx_a):
    with pytest.raises(NotAuthorizedError):
        services.create_journal(code="COM", name="Compras", user=None)


# ------------------------------------------------------------ numeración por diario


def test_each_journal_has_its_own_series_per_year(ctx_a, admin_a):
    sales = _sales(admin_a)
    od1 = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    ven1 = simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=sales)
    od2 = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    ven2 = simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=sales)
    ven_2025 = simple_entry(
        admin_a, ctx_a["571"], ctx_a["701"], journal=sales, date=datetime.date(2025, 6, 1)
    )
    assert [e.number for e in (od1, ven1, od2, ven2, ven_2025)] == [
        "OD-2026-000001",
        "VEN-2026-000001",
        "OD-2026-000002",
        "VEN-2026-000002",
        "VEN-2025-000001",
    ]
    od = od_journal()
    assert {s.key: s.last_value for s in Sequence.objects.all()} == {
        f"journal_entry:{od.pk}:2026": 2,
        f"journal_entry:{sales.pk}:2026": 2,
        f"journal_entry:{sales.pk}:2025": 1,
        f"entry_registration:{od1.fiscal_year_id}": 4,
        f"entry_registration:{ven_2025.fiscal_year_id}": 1,
        "entry_posting": 5,
    }
    # Número de registro: común a todos los diarios, por ejercicio y en orden de registro
    # (0021); el de contabilización, global.
    assert [e.registration_number for e in (od1, ven1, od2, ven2, ven_2025)] == [1, 2, 3, 4, 1]
    assert [e.posting_number for e in (od1, ven1, od2, ven2, ven_2025)] == [1, 2, 3, 4, 5]


def test_entry_in_inactive_journal_is_rejected_by_the_service(ctx_a, admin_a):
    sales = _sales(admin_a)
    services.set_journal_active(sales, is_active=False, user=admin_a)
    with pytest.raises(AccountingError, match="El diario VEN está desactivado"):
        simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=sales)
    assert JournalEntry.objects.count() == 0
    assert not Sequence.objects.exists()


def test_service_rejects_a_journal_of_another_company(company_a, company_b, ctx_a, admin_a):
    with company_context(company_b):
        foreign = od_journal()
    with pytest.raises(AccountingError, match="El diario no existe en esta empresa"):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], journal=foreign)
    assert JournalEntry.objects.count() == 0


def test_service_rejects_a_missing_journal(ctx_a, admin_a):
    with pytest.raises(AccountingError, match="El diario no existe en esta empresa"):
        services.create_entry(
            journal=None,
            date=DAY,
            description="Sin diario",
            document_reference="X",
            lines=[line(ctx_a["601"], debit="1"), line(ctx_a["571"], credit="1")],
            user=admin_a,
        )


def test_service_rereads_the_journal_state(ctx_a, admin_a):
    """Un objeto Journal desactualizado (activo en memoria) no engaña al servicio."""
    sales = _sales(admin_a)
    stale = Journal.objects.get(pk=sales.pk)
    services.set_journal_active(sales, is_active=False, user=admin_a)
    assert stale.is_active
    with pytest.raises(AccountingError, match="desactivado"):
        simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=stale)


# ------------------------------------------------------------- garantías en la base


def _balanced_raw(company, user, ledger, **entry_kwargs):
    def run():
        entry_id = raw_entry(company.pk, user.pk, **entry_kwargs)
        raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
        raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
        return entry_id

    return run


def test_database_accepts_entry_in_its_journal_series(company_a, ctx_a, admin_a):
    sales = _sales(admin_a)
    db_accepts(_balanced_raw(company_a, admin_a, ctx_a, journal_id=sales.pk))
    assert JournalEntry.objects.get().journal_id == sales.pk


def test_database_rejects_number_taken_from_another_journal_series(company_a, ctx_a, admin_a):
    """El número debe ser el que acaba de dar la serie de SU diario."""
    sales = _sales(admin_a)

    def run():
        number = services._next_number(series_key(2026))  # serie del OD
        entry_id = raw_entry(
            company_a.pk, admin_a.pk, number=number, journal_id=sales.pk, year=2026
        )
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, debit="100")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, credit="100")

    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_entry_in_inactive_journal(company_a, ctx_a, admin_a):
    sales = _sales(admin_a)
    services.set_journal_active(sales, is_active=False, user=admin_a)
    run = _balanced_raw(company_a, admin_a, ctx_a, journal_id=sales.pk)
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_entry_in_journal_of_another_company(company_a, company_b, ctx_a, admin_a):
    """La RLS oculta el diario ajeno: el trigger falla cerrado (23503), y la FK
    compuesta (company_id, journal_id) lo rechazaría igualmente."""
    with company_context(company_b):
        foreign = od_journal().pk
    run = _balanced_raw(company_a, admin_a, ctx_a, journal_id=foreign)
    assert db_rejects(run) == FK_VIOLATION


def test_database_rejects_entry_without_journal(company_a, ctx_a, admin_a):
    def run():
        sql(
            "INSERT INTO accounting_journalentry "
            "(company_id, journal_id, year, sequence_number, date, description, "
            " document_reference, line_count, created_by_id, created_at) "
            "VALUES (%s, NULL, 2026, 1, '2026-03-01', 'X', 'X', 2, %s, now())",
            [company_a.pk, admin_a.pk],
        )

    assert db_rejects(run) in (FK_VIOLATION, "23502")  # guarda o NOT NULL


def test_database_rejects_malformed_entry_series(ctx_a):
    """Una serie de asientos con otro formato (p. ej. la antigua por año) se rechaza al
    confirmar."""
    assert db_rejects(lambda: services._next_number("journal_entry:2026")) == CHECK_VIOLATION


@pytest.mark.parametrize("code", ["V", "ven", "1AB", "VEN_1", "VE N"])  # >5: varchar(5)
def test_database_rejects_invalid_journal_codes(company_a, ctx_a, code):
    def run():
        sql(
            "INSERT INTO accounting_journal (company_id, code, name, is_active, created_at) "
            "VALUES (%s, %s, 'X', true, now())",
            [company_a.pk, code],
        )

    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_duplicate_journal_code(company_a, ctx_a):
    def run():
        sql(
            "INSERT INTO accounting_journal (company_id, code, name, is_active, created_at) "
            "VALUES (%s, 'OD', 'Duplicado', true, now())",
            [company_a.pk],
        )

    assert db_rejects(run) == UNIQUE_VIOLATION


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE accounting_journal SET code = 'XX'",
        "UPDATE accounting_journal SET company_id = %(other)s",
    ],
)
def test_database_keeps_journal_code_and_company(company_a, company_b, ctx_a, statement):
    """La aplicación solo tiene UPDATE de name e is_active (0010); para el dueño queda
    el trigger accounting_journal_guard."""
    od = od_journal()
    run = lambda: sql(statement, {"other": company_b.pk})  # noqa: E731
    assert db_rejects(run) == INSUFFICIENT_PRIVILEGE
    od.refresh_from_db()
    assert (od.code, od.company_id) == ("OD", company_a.pk)


def test_database_allows_renaming_and_deactivating_a_journal(ctx_a):
    db_accepts(lambda: sql("UPDATE accounting_journal SET name = 'Diversas', is_active = false"))


@pytest.mark.parametrize(
    "statement", ["DELETE FROM accounting_journal", "TRUNCATE accounting_journal"]
)
def test_journals_cannot_be_deleted(ctx_a, statement):
    assert db_rejects(lambda: sql(statement)) == INSUFFICIENT_PRIVILEGE
    assert Journal.objects.count() == 1


def test_journals_are_isolated_by_rls(company_a, company_b, ctx_a, admin_a):
    _sales(admin_a)
    assert sql("SELECT code FROM accounting_journal ORDER BY code") == [("OD",), ("VEN",)]
    with company_context(company_b):
        assert sql("SELECT code FROM accounting_journal") == [("OD",)]
        assert list(Journal.objects.values_list("code", flat=True)) == ["OD"]


def test_journal_with_entries_cannot_be_deleted_by_the_owner_either(ctx_a, admin_a):
    """PROTECT en Django; y la FK de la base (aunque se tuviera DELETE)."""
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    with pytest.raises(Exception), transaction.atomic():  # noqa: B017, PT011
        od_journal().delete()
    assert Journal.objects.count() == 1


def test_orm_save_cannot_change_journal_code(ctx_a):
    od = od_journal()
    od.code = "XX"
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        od.save()  # UPDATE de todas las columnas: sin privilegio
    assert excinfo.value.__cause__.sqlstate == INSUFFICIENT_PRIVILEGE


def test_post_entry_in_new_journal_with_lines(ctx_a, admin_a):
    sales = _sales(admin_a)
    entry = post(
        admin_a,
        [line(ctx_a["571"], debit="900"), line(ctx_a["701"], credit="900")],
        journal=sales,
    )
    assert (entry.journal.code, entry.number) == ("VEN", "VEN-2026-000001")
