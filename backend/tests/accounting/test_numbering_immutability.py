"""Numeración correlativa sin huecos (regla 5) e inmutabilidad de asientos (regla 3)."""

import datetime
import threading

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounting import services
from apps.accounting.models import Journal, JournalEntry, Sequence
from apps.core.tenancy import company_context

from .helpers import (
    DOCUMENT,
    INSUFFICIENT_PRIVILEGE,
    db_rejects,
    od_journal,
    simple_entry,
    sql,
)

pytestmark = pytest.mark.django_db


class Boom(Exception):
    pass


def _numbers():
    return [
        e.number
        for e in JournalEntry.objects.select_related("journal").order_by("year", "sequence_number")
    ]


# --------------------------------------------------------------------------- numeración


def test_entries_are_numbered_correlatively_per_company_journal_and_year(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_a):
        e1 = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        e2 = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        e3 = simple_entry(admin_a, ledger_a["601"], ledger_a["571"], date=datetime.date(2025, 1, 1))
        e4 = simple_entry(
            admin_a, ledger_a["601"], ledger_a["571"], date=datetime.date(2026, 1, 31)
        )
        od = od_journal()
    with company_context(company_b):
        b1 = simple_entry(admin_b, ledger_b["601"], ledger_b["571"])
    assert [e1.number, e2.number, e3.number, e4.number] == [
        "OD-2026-000001",
        "OD-2026-000002",
        "OD-2025-000001",
        "OD-2026-000003",
    ]
    assert b1.number == "OD-2026-000001"
    with company_context(company_a):
        assert {s.key: s.last_value for s in Sequence.objects.all()} == {
            f"journal_entry:{od.pk}:2026": 3,
            f"journal_entry:{od.pk}:2025": 1,
            # Número de registro por ejercicio y de contabilización global (0021).
            f"entry_registration:{e1.fiscal_year_id}": 3,
            f"entry_registration:{e3.fiscal_year_id}": 1,
            "entry_posting": 4,
        }
    assert [e.registration_number for e in (e1, e2, e3, e4)] == [1, 2, 1, 3]
    assert [e.posting_number for e in (e1, e2, e3, e4)] == [1, 2, 3, 4]
    assert b1.registration_number == b1.posting_number == 1


def test_number_format_pads_to_six_digits():
    entry = JournalEntry(journal=Journal(code="VEN"), year=2026, sequence_number=42)
    assert entry.number == "VEN-2026-000042"


def test_rolled_back_entry_does_not_leave_a_gap(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])  # 000001
        with pytest.raises(Boom), transaction.atomic():
            rolled = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
            assert rolled.number == "OD-2026-000002"
            raise Boom
        after = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        assert after.number == "OD-2026-000002"
        assert _numbers() == ["OD-2026-000001", "OD-2026-000002"]


def test_entry_rejected_by_database_after_numbering_does_not_leave_a_gap(
    company_a, ledger_a, admin_a, monkeypatch
):
    """El número se toma antes de insertar las líneas; si la base rechaza el asiento,
    el número se libera con el savepoint del servicio."""
    # Sin la validación del servicio, el descuadre lo detecta la base tras numerar.
    monkeypatch.setattr(services, "_validate_entry", lambda *args, **kwargs: None)
    with company_context(company_a):
        with pytest.raises(DatabaseError):
            services.create_entry(
                journal=od_journal(),
                date=datetime.date(2026, 3, 1),
                description="Descuadrado",
                document_reference=DOCUMENT,
                lines=[
                    services.LineInput(account=ledger_a["601"], debit=services.Decimal("1")),
                    services.LineInput(account=ledger_a["571"], credit=services.Decimal("2")),
                ],
                user=admin_a,
            )
        monkeypatch.undo()
        ok = simple_entry(admin_a, ledger_a["521"], ledger_a["571"])
        assert ok.number == "OD-2026-000001"


def test_entry_rejected_by_service_does_not_consume_a_number(company_a, ledger_a, admin_a):
    with company_context(company_a):
        with pytest.raises(services.AccountingError):
            services.create_entry(
                journal=od_journal(),
                date=datetime.date(2026, 3, 1),
                description="Descuadrado",
                document_reference=DOCUMENT,
                lines=[
                    services.LineInput(account=ledger_a["601"], debit=services.Decimal("1")),
                    services.LineInput(account=ledger_a["571"], credit=services.Decimal("2")),
                ],
                user=admin_a,
            )
        assert simple_entry(admin_a, ledger_a["601"], ledger_a["571"]).number == "OD-2026-000001"


def test_next_number_outside_a_transaction_fails():
    """Sin transacción, el número se confirmaría aunque el documento fallara."""
    errors = []

    def run():
        try:
            assert not connection.in_atomic_block
            services._next_number("journal_entry:1:2026")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)


def test_next_number_requires_active_company():
    from apps.core.tenancy import NoActiveCompanyError

    with pytest.raises(NoActiveCompanyError):
        services._next_number("journal_entry:1:2026")


def test_sequences_are_isolated_per_company(company_a, company_b, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    with company_context(company_b):
        assert not Sequence.objects.exists()
        assert sql("SELECT count(*) FROM accounting_sequence") == [(0,)]


# --------------------------------------------------------------------------- inmutabilidad


@pytest.fixture
def posted(company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        yield entry


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE accounting_journalentry SET description = 'cambiado'",
        "UPDATE accounting_journalentry SET date = date + 1",
        "DELETE FROM accounting_journalentry",
        "UPDATE accounting_journalentryline SET debit = debit + 1",
        "DELETE FROM accounting_journalentryline",
        "TRUNCATE accounting_journalentryline",
        "TRUNCATE accounting_journalentry",
    ],
)
def test_posted_entries_and_lines_cannot_be_modified_or_deleted(posted, statement):
    assert db_rejects(lambda: sql(statement)) == INSUFFICIENT_PRIVILEGE
    posted.refresh_from_db()
    assert posted.description == "Asiento de prueba"
    assert posted.lines.count() == 2


def test_orm_save_of_posted_entry_is_denied(posted):
    posted.description = "cambiado"
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        posted.save()
    assert excinfo.value.__cause__.sqlstate == INSUFFICIENT_PRIVILEGE


def test_orm_delete_of_posted_line_is_denied(posted):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        posted.lines.first().delete()
    assert excinfo.value.__cause__.sqlstate == INSUFFICIENT_PRIVILEGE


def test_sequence_counter_cannot_be_deleted(posted):
    assert db_rejects(lambda: sql("DELETE FROM accounting_sequence")) == INSUFFICIENT_PRIVILEGE
