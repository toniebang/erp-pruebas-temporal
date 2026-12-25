"""Función 4a-bis (1), parte B: número de registro por ejercicio (migración 0021, P9 del
contador; sustituye D-023).

- ``registration_number`` vuelve a 1 al empezar cada ejercicio, sin huecos, por empresa
  y ejercicio, común a todos los diarios. Un primer ejercicio de 18 meses es una serie.
- ``posting_number``: serie global de la empresa, sin reinicio (foto fija de informes).
"""

import datetime

import pytest
from django.db import DatabaseError, transaction

from apps.accounting import reports, services
from apps.accounting.models import FiscalYear, JournalEntry
from apps.core.tenancy import company_context

from .conftest import make_ledger
from .helpers import (
    CHECK_VIOLATION,
    UNIQUE_VIOLATION,
    db_accepts,
    db_rejects,
    fiscal_year_of,
    raw_entry,
    raw_line,
    registration_series,
    reverse_entry,
    series_key,
    simple_entry,
    sql,
)

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"
D2024 = datetime.date(2024, 5, 1)
D2025 = datetime.date(2025, 3, 1)
D2026 = datetime.date(2026, 2, 1)


@pytest.fixture
def ctx(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


def _post(user, ledger, date, **extra):
    return simple_entry(user, ledger["601"], ledger["571"], date=date, **extra)


def test_registration_restarts_in_each_fiscal_year(ctx, admin_a):
    sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    entries = [
        _post(admin_a, ctx, D2025),
        _post(admin_a, ctx, D2025, journal=sales),
        _post(admin_a, ctx, D2026),
        _post(admin_a, ctx, D2025),  # tardío en el ejercicio anterior, aún abierto
        _post(admin_a, ctx, D2026, journal=sales),
    ]
    entries.append(reverse_entry(entries[2], date=D2026, user=admin_a))
    assert [(e.date.year, e.registration_number) for e in entries] == [
        (2025, 1),
        (2025, 2),
        (2026, 1),
        (2025, 3),
        (2026, 2),
        (2026, 3),  # la corrección va al ejercicio de su fecha
    ]
    assert [e.posting_number for e in entries] == [1, 2, 3, 4, 5, 6]
    for entry in entries:
        fy = FiscalYear.objects.get(pk=entry.fiscal_year_id)
        assert fy.start_date <= entry.date <= fy.end_date
    # Sin huecos en ningún ejercicio.
    for year in (2025, 2026):
        numbers = sorted(
            JournalEntry.objects.filter(date__year=year).values_list(
                "registration_number", flat=True
            )
        )
        assert numbers == list(range(1, len(numbers) + 1))


def test_storno_in_another_fiscal_year_is_rejected(ctx, admin_a):
    """Decisión del usuario (17-12-2026), provisional hasta la segunda consulta (1.6): un
    asiento no se corrige con storno en otro ejercicio; va contra la cuenta 12 (A10)."""
    original = _post(admin_a, ctx, D2025)
    with pytest.raises(services.AccountingError) as excinfo:
        reverse_entry(original, date=D2026, user=admin_a)
    assert excinfo.value.code == "other_fiscal_year"
    assert "cuenta 12" in str(excinfo.value)
    assert not JournalEntry.objects.filter(reversal_of=original).exists()
    # En el mismo ejercicio sí, también al último día.
    storno = reverse_entry(original, date=datetime.date(2025, 12, 31), user=admin_a)
    assert storno.reversal_of_id == original.pk


def test_registration_is_per_company(company_a, company_b, ledger_a, ledger_b, admin_a, admin_b):
    with company_context(company_a):
        a = [_post(admin_a, ledger_a, D2026) for _ in range(3)]
    with company_context(company_b):
        b = [_post(admin_b, ledger_b, D2026) for _ in range(2)]
    assert [e.registration_number for e in a] == [1, 2, 3]
    assert [e.registration_number for e in b] == [1, 2]
    assert [e.posting_number for e in b] == [1, 2]
    with company_context(company_b):
        assert not JournalEntry.objects.filter(pk__in=[e.pk for e in a]).exists()


@pytest.mark.no_fiscal_years
def test_long_first_fiscal_year_is_a_single_series(company_a, admin_a):
    with company_context(company_a):
        services.create_fiscal_year(
            start_date=datetime.date(2024, 7, 1),
            end_date=datetime.date(2025, 12, 31),
            user=admin_a,
        )
        services.create_fiscal_year(start_date=datetime.date(2026, 1, 1), user=admin_a)
        ledger = make_ledger(company_a, admin_a)
        dates = [datetime.date(2024, 8, 1), datetime.date(2025, 6, 1), D2026]
        entries = [_post(admin_a, ledger, d) for d in dates]
        entries.append(_post(admin_a, ledger, datetime.date(2024, 12, 31)))
    assert [e.registration_number for e in entries] == [1, 2, 1, 3]
    assert entries[0].fiscal_year_id == entries[1].fiscal_year_id == entries[3].fiscal_year_id
    # El número visible sigue siendo por diario y año natural.
    assert [e.number for e in entries] == [
        "OD-2024-000001",
        "OD-2025-000001",
        "OD-2026-000001",
        "OD-2024-000002",
    ]


def test_audit_records_fiscal_year_and_posting_number(ctx, admin_a):
    from apps.core.models import AuditAction, AuditLog

    entry = _post(admin_a, ctx, D2026)
    # Con el tipo: una cuenta o un diario pueden tener el mismo número que el asiento.
    log = AuditLog.objects.get(
        action=AuditAction.CREATE,
        object_type="accounting.JournalEntry",
        object_id=str(entry.pk),
    )
    assert log.changes["registration_number"] == 1
    assert log.changes["fiscal_year"] == entry.fiscal_year_id
    assert log.changes["posting_number"] == entry.posting_number


# --------------------------------------------------------------------------- base


@pytest.fixture
def raw(company_a, ctx, admin_a):
    return {"company": company_a.pk, "user": admin_a.pk, "ledger": ctx}


def _balanced(raw, **kwargs):
    def run():
        e = raw_entry(raw["company"], raw["user"], **kwargs)
        raw_line(raw["company"], e, 1, raw["ledger"]["601"].pk, debit="10")
        raw_line(raw["company"], e, 2, raw["ledger"]["571"].pk, credit="10")
        return e

    return run


def test_db_rejects_wrong_fiscal_year(raw, ctx, admin_a):
    other = fiscal_year_of(raw["company"], D2025)
    run = _balanced(raw, date=D2026.isoformat(), year=2026, fiscal_year_id=other)
    assert db_rejects(run) == CHECK_VIOLATION
    db_accepts(_balanced(raw, date=D2026.isoformat(), year=2026))


def test_db_rejects_registration_numbers_out_of_series(raw, ctx, admin_a):
    _post(admin_a, ctx, D2026)  # registro 1 en 2026
    fy = fiscal_year_of(raw["company"], D2026)

    def skip_number():
        services._next_number(registration_series(fy))  # 2 sin asiento
        return _balanced(raw, date=D2026.isoformat(), year=2026)()

    assert db_rejects(skip_number) == CHECK_VIOLATION

    def reuse_number():
        return _balanced(raw, date=D2026.isoformat(), year=2026, registration_number=1)()

    assert db_rejects(reuse_number) == CHECK_VIOLATION

    def wrong_posting():
        return _balanced(raw, date=D2026.isoformat(), year=2026, posting_number=1)()

    assert db_rejects(wrong_posting) == CHECK_VIOLATION
    db_accepts(_balanced(raw, date=D2026.isoformat(), year=2026))


def test_db_rejects_gaps_in_the_fiscal_year_series(raw, ctx, admin_a):
    fy = fiscal_year_of(raw["company"], D2026)
    assert db_rejects(lambda: services._next_number(registration_series(fy))) == CHECK_VIOLATION
    assert db_rejects(lambda: services._next_number(services.POSTING_SERIES)) == CHECK_VIOLATION


@pytest.mark.parametrize(
    "key", ["entry_registration", "entry_registration:x", "entry_registration:1:2"]
)
def test_db_rejects_malformed_registration_series(raw, key):
    assert db_rejects(lambda: services._next_number(key)) == CHECK_VIOLATION


def test_db_unique_registration_is_per_fiscal_year(ctx, admin_a):
    rows = sql(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'entry_unique_registration'"
    )
    assert rows == [("UNIQUE (company_id, fiscal_year_id, registration_number)",)]
    rows = sql(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'entry_unique_posting'"
    )
    assert rows == [("UNIQUE (company_id, posting_number)",)]
    a = _post(admin_a, ctx, D2025)
    b = _post(admin_a, ctx, D2026)
    assert a.registration_number == b.registration_number == 1


def test_db_fiscal_year_must_be_of_the_same_company(raw, company_a, company_b):
    with company_context(company_b):
        foreign = fiscal_year_of(company_b.pk, D2026)
    assert foreign is not None
    with company_context(company_a):
        run = _balanced(raw, date=D2026.isoformat(), year=2026, fiscal_year_id=foreign)
        assert db_rejects(run) == CHECK_VIOLATION


# -------------------------------------------------------------- informes y API


def test_reports_snapshot_uses_posting_number(ctx, admin_a):
    _post(admin_a, ctx, D2025)
    _post(admin_a, ctx, D2026)
    report = reports.general_journal(
        user=admin_a, date_from=datetime.date(2025, 1, 1), date_to=datetime.date(2026, 12, 31)
    )
    assert report.snapshot.last_posting_number == 2
    assert [e.registration_number for e in report.entries] == [1, 1]


def test_general_journal_registration_order_is_fiscal_year_then_number(ctx, admin_a):
    late = _post(admin_a, ctx, D2026)
    first = _post(admin_a, ctx, D2025)
    second = _post(admin_a, ctx, datetime.date(2025, 1, 15))
    report = reports.general_journal(
        user=admin_a,
        date_from=datetime.date(2025, 1, 1),
        date_to=datetime.date(2026, 12, 31),
        order=reports.ORDER_REGISTRATION,
    )
    assert [e.id for e in report.entries] == [first.pk, second.pk, late.pk]
    by_date = reports.general_journal(
        user=admin_a, date_from=datetime.date(2025, 1, 1), date_to=datetime.date(2026, 12, 31)
    )
    assert [e.id for e in by_date.entries] == [second.pk, first.pk, late.pk]


def test_api_entries_expose_fiscal_year_and_order_by_registration(
    client_for, admin_a, company_a, ctx
):
    late = _post(admin_a, ctx, D2026)
    early = _post(admin_a, ctx, D2025)
    client = client_for(admin_a, company_a)
    body = client.get(f"{BASE}/entries/", {"order": "registration"}).json()
    ids = [row["id"] for row in body["results"]]
    assert ids == [early.pk, late.pk]
    row = body["results"][1]
    assert row["fiscal_year"] == late.fiscal_year_id and row["registration_number"] == 1
    assert "posting_number" not in row

    journal = client.get(
        f"{BASE}/reports/general-journal/",
        {"date_from": "2025-01-01", "date_to": "2026-12-31", "order": "registration"},
    ).json()
    assert journal["last_posting_number"] == journal["last_registration_number"] == 2
    assert [e["fiscal_year"] for e in journal["results"]] == [
        early.fiscal_year_id,
        late.fiscal_year_id,
    ]


# --------------------------------------------------------------------- concurrencia


def test_registration_series_lock_order_is_posting_first(ctx, admin_a):
    """El servicio toma primero la serie global (entry_posting): las contabilizaciones de
    una empresa se serializan y las series por ejercicio no pueden interbloquearse."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as queries:
        _post(admin_a, ctx, D2026)
    keys = [
        q["sql"] for q in queries.captured_queries if "INSERT INTO accounting_sequence" in q["sql"]
    ]
    assert len(keys) == 3
    assert "'entry_posting'" in keys[0]
    assert "'entry_registration:" in keys[1]
    assert "'journal_entry:" in keys[2]


def test_unique_violation_on_duplicate_registration_in_same_year(raw, ctx, admin_a):
    """Un asiento que repite el número de registro de otro del mismo ejercicio se
    rechaza (guarda de numeración y, detrás, la única (company, ejercicio, número))."""
    _post(admin_a, ctx, D2026)
    fy = fiscal_year_of(raw["company"], D2026)
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        sql(
            "INSERT INTO accounting_journalentry (company_id, journal_id, fiscal_year_id, "
            "registration_number, posting_number, year, sequence_number, date, description, "
            "document_reference, line_count, created_by_id, created_at) "
            "SELECT company_id, journal_id, fiscal_year_id, registration_number, 99, year, 99, "
            "date, 'x', 'x', 2, created_by_id, now() FROM accounting_journalentry "
            "WHERE fiscal_year_id = %s LIMIT 1",
            [fy],
        )
    assert excinfo.value.__cause__.sqlstate in {CHECK_VIOLATION, UNIQUE_VIOLATION}


@pytest.mark.test_fiscal_years(first_year=2024)
def test_series_keys_after_posting(ctx, admin_a):
    _post(admin_a, ctx, D2024)
    _post(admin_a, ctx, D2026)
    keys = dict(sql("SELECT key, last_value FROM accounting_sequence ORDER BY key"))
    fy24 = fiscal_year_of(ctx["601"].company_id, D2024)
    fy26 = fiscal_year_of(ctx["601"].company_id, D2026)
    assert keys[services.POSTING_SERIES] == 2
    assert keys[registration_series(fy24)] == 1
    assert keys[registration_series(fy26)] == 1
    assert keys[series_key(2024)] == 1
    assert "entry_registration" not in keys
