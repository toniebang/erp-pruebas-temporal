"""Fechas de los asientos y justificante (decisiones del usuario, 2b-2).

- Ni el asiento (también las reversiones) ni su justificante pueden tener fecha
  posterior a hoy en Africa/Malabo. Hacia atrás, desde la función 4a la fecha debe caer
  en un periodo abierto de un ejercicio de la empresa (sustituye a D-025; pruebas en
  ``test_fiscal_*.py``): las empresas de estas pruebas tienen ejercicios desde
  ``TEST_FIRST_FISCAL_YEAR`` (``tests/conftest.py``).
- "Hoy" se toma de Postgres (``services.today``), igual que el trigger: las pruebas no
  usan date.today() del sistema, que cerca de medianoche puede ser otro día.
- ``document_reference`` obligatorio y no vacío; ``document_date`` opcional.
"""

import datetime
import importlib
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.utils import timezone

from apps.accounting import services
from apps.accounting.models import JournalEntry
from apps.accounting.services import AccountingError
from apps.core.models import AuditLog
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    db_accepts,
    db_rejects,
    line,
    malabo_today,
    post,
    raw_entry,
    raw_line,
    reverse_entry,
    simple_entry,
)

pytestmark = pytest.mark.django_db

ONE_DAY = datetime.timedelta(days=1)


@pytest.fixture
def ctx_a(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


def _entry(admin, ledger, **kwargs):
    return simple_entry(admin, ledger["601"], ledger["571"], **kwargs)


# ------------------------------------------------------------------------- "hoy"


def test_database_time_zone_matches_settings():
    """El trigger accounting_entry_guard usa la zona fijada en la migración 0012."""
    migration = importlib.import_module("apps.accounting.migrations.0012_journal_guarantees")
    assert settings.TIME_ZONE == migration.TIME_ZONE == "Africa/Malabo"


def test_today_is_the_current_date_in_malabo():
    before = timezone.now().astimezone(ZoneInfo("Africa/Malabo")).date()
    today = services.today()
    after = timezone.now().astimezone(ZoneInfo("Africa/Malabo")).date()
    # now() de Postgres es el inicio de la transacción de la prueba: como mucho un día antes.
    assert before - ONE_DAY <= today <= after


# ---------------------------------------------------------------- fecha del asiento


def test_entry_dated_today_is_accepted(ctx_a, admin_a):
    today = malabo_today()
    assert _entry(admin_a, ctx_a, date=today).date == today


def test_entry_far_in_the_past_is_accepted_inside_an_open_fiscal_year(ctx_a, admin_a):
    """Hacia atrás no hay más límite que el ejercicio (función 4a): el primer ejercicio
    de prueba empieza el 1 de enero de TEST_FIRST_FISCAL_YEAR."""
    from tests.conftest import TEST_FIRST_FISCAL_YEAR

    first_day = datetime.date(TEST_FIRST_FISCAL_YEAR, 1, 1)
    entry = _entry(admin_a, ctx_a, date=first_day)
    assert entry.number == f"OD-{TEST_FIRST_FISCAL_YEAR}-000001"


def test_entry_before_the_first_fiscal_year_is_rejected(ctx_a, admin_a):
    """Sustituye a "sin límite hacia atrás" (D-025): antes del primer ejercicio no hay
    periodo en el que contabilizar."""
    from tests.conftest import TEST_FIRST_FISCAL_YEAR

    day_before = datetime.date(TEST_FIRST_FISCAL_YEAR, 1, 1) - ONE_DAY
    with pytest.raises(AccountingError, match="ningún ejercicio contable"):
        _entry(admin_a, ctx_a, date=day_before)
    assert JournalEntry.objects.count() == 0


def test_entry_dated_tomorrow_is_rejected_by_the_service(ctx_a, admin_a):
    tomorrow = malabo_today() + ONE_DAY
    with pytest.raises(AccountingError, match="no puede ser posterior a hoy"):
        _entry(admin_a, ctx_a, date=tomorrow)
    assert JournalEntry.objects.count() == 0


def test_reversal_dated_tomorrow_is_rejected_by_the_service(ctx_a, admin_a):
    entry = _entry(admin_a, ctx_a)
    with pytest.raises(AccountingError, match="no puede ser posterior a hoy"):
        reverse_entry(entry, date=malabo_today() + ONE_DAY, user=admin_a)
    assert JournalEntry.objects.count() == 1


def _raw(company, user, ledger, **entry_kwargs):
    def run():
        entry_id = raw_entry(company.pk, user.pk, **entry_kwargs)
        raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
        raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
        return entry_id

    return run


def test_database_accepts_entry_dated_today(company_a, ctx_a, admin_a):
    today = malabo_today()
    db_accepts(_raw(company_a, admin_a, ctx_a, year=today.year, date=today.isoformat()))


def test_database_rejects_entry_dated_tomorrow(company_a, ctx_a, admin_a):
    tomorrow = malabo_today() + ONE_DAY
    run = _raw(company_a, admin_a, ctx_a, year=tomorrow.year, date=tomorrow.isoformat())
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_reversal_dated_tomorrow(company_a, ctx_a, admin_a):
    original = _entry(admin_a, ctx_a)
    tomorrow = malabo_today() + ONE_DAY

    def run():
        entry_id = raw_entry(
            company_a.pk,
            admin_a.pk,
            year=tomorrow.year,
            date=tomorrow.isoformat(),
            reversal_of_id=original.pk,
        )
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, credit="1000")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, debit="1000")

    assert db_rejects(run) == CHECK_VIOLATION


# ------------------------------------------------------------------- justificante


def test_document_reference_is_stored_stripped_and_document_date_is_optional(ctx_a, admin_a):
    entry = _entry(admin_a, ctx_a, document_reference="  FAC-77  ")
    entry.refresh_from_db()
    assert (entry.document_reference, entry.document_date) == ("FAC-77", None)


@pytest.mark.parametrize("reference", ["", "   ", "\t\n", None, 123])
def test_document_reference_is_required(ctx_a, admin_a, reference):
    with pytest.raises(AccountingError, match="justificante es obligatoria"):
        _entry(admin_a, ctx_a, document_reference=reference)
    assert JournalEntry.objects.count() == 0


def test_document_reference_has_at_most_100_characters(ctx_a, admin_a):
    assert len(_entry(admin_a, ctx_a, document_reference="x" * 100).document_reference) == 100
    with pytest.raises(AccountingError, match="100 caracteres"):
        _entry(admin_a, ctx_a, document_reference="x" * 101)


def test_document_date_today_or_before_is_accepted(ctx_a, admin_a):
    today = malabo_today()
    assert _entry(admin_a, ctx_a, document_date=today).document_date == today
    # Puede ser posterior a la fecha del asiento (p. ej. factura recibida más tarde):
    # no hay regla al respecto.
    later = _entry(admin_a, ctx_a, date=DAY, document_date=DAY + ONE_DAY)
    assert later.document_date == DAY + ONE_DAY


def test_document_date_in_the_future_is_rejected(ctx_a, admin_a):
    with pytest.raises(AccountingError, match="fecha del justificante"):
        _entry(admin_a, ctx_a, document_date=malabo_today() + ONE_DAY)
    assert JournalEntry.objects.count() == 0


@pytest.mark.parametrize(
    "value", ["2026-03-01", datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)]
)
def test_document_date_must_be_a_date(ctx_a, admin_a, value):
    with pytest.raises(AccountingError, match="fecha del justificante no es válida"):
        _entry(admin_a, ctx_a, document_date=value)


@pytest.mark.parametrize("reference", ["", " ", "\t"])
def test_database_rejects_blank_document_reference(company_a, ctx_a, admin_a, reference):
    run = _raw(company_a, admin_a, ctx_a, document_reference=reference)
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_document_date_in_the_future(company_a, ctx_a, admin_a):
    tomorrow = (malabo_today() + ONE_DAY).isoformat()
    run = _raw(company_a, admin_a, ctx_a, document_date=tomorrow)
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_accepts_document_date_today(company_a, ctx_a, admin_a):
    db_accepts(_raw(company_a, admin_a, ctx_a, document_date=malabo_today().isoformat()))


def test_entry_audit_includes_journal_and_document(ctx_a, admin_a):
    entry = post(
        admin_a,
        [line(ctx_a["601"], debit="10"), line(ctx_a["571"], credit="10")],
        document_reference="REC-9",
        document_date=datetime.date(2026, 2, 28),
    )
    log = AuditLog.objects.get(object_type="accounting.JournalEntry", object_id=str(entry.pk))
    assert {k: log.changes[k] for k in ("journal", "document_reference", "document_date")} == {
        "journal": "OD",
        "document_reference": "REC-9",
        "document_date": "2026-02-28",
    }


def test_reversal_audit_records_its_own_document(ctx_a, admin_a):
    entry = _entry(admin_a, ctx_a, document_reference="REC-9", document_date=DAY)
    reversal = reverse_entry(
        entry, date=DAY, user=admin_a, document_reference="NC-9", document_date=DAY + ONE_DAY
    )
    log = AuditLog.objects.get(object_type="accounting.JournalEntry", object_id=str(reversal.pk))
    assert (log.changes["document_reference"], log.changes["document_date"]) == (
        "NC-9",
        (DAY + ONE_DAY).isoformat(),
    )


@pytest.mark.parametrize(
    "reference",
    [
        "Sin justificante (asiento anterior a los diarios)",
        "  Sin justificante (asiento anterior a los diarios)  ",
    ],
)
def test_database_rejects_legacy_document_reference_in_new_entries(
    company_a, ctx_a, admin_a, reference
):
    """El texto de los asientos migrados (0011) está reservado también en la base."""
    run = _raw(company_a, admin_a, ctx_a, document_reference=reference)
    assert db_rejects(run) == CHECK_VIOLATION
