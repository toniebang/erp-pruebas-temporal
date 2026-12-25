"""Número de registro global y endurecimientos de la revisión de la 2b-2a.

- ``registration_number``: correlativo sin huecos por empresa, común a todos los
  diarios. Desde la migración 0021 se reinicia en cada ejercicio (P9 del contador,
  sustituye D-023; ver test_registration_by_fiscal_year.py); la serie global sin
  reinicio es ``posting_number``.
- Caracteres de control Unicode (Cc, Cf) rechazados en textos libres.
- El justificante de los asientos migrados está reservado.
- accounting_journal: la aplicación solo actualiza name e is_active.
- Diario por defecto: función privada, dentro de una transacción; loaddata no lo crea.
"""

import datetime

import pytest
from django.db import connection, transaction
from django.db.models.signals import post_save
from django.test.utils import CaptureQueriesContext

from apps.accounting import services
from apps.accounting.models import LEGACY_DOCUMENT_REFERENCE, Journal, JournalEntry
from apps.accounting.services import AccountingError
from apps.core.models import Company
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    DOCUMENT,
    db_accepts,
    db_rejects,
    fiscal_year_of,
    line,
    od_journal,
    post,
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


@pytest.fixture
def ctx_a(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


# ---------------------------------------------------------------- número de registro


def test_registration_number_is_common_to_all_journals_and_years(ctx_a, admin_a):
    sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    entries = [
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"]),
        simple_entry(admin_a, ctx_a["571"], ctx_a["701"], journal=sales),
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], date=datetime.date(2024, 5, 1)),
    ]
    entries.append(reverse_entry(entries[0], date=DAY, user=admin_a))
    # Por ejercicio (0021): el asiento de 2024 abre la serie de su ejercicio.
    assert [e.registration_number for e in entries] == [1, 2, 1, 3]
    assert [e.posting_number for e in entries] == [1, 2, 3, 4]
    # Las series por diario y año, independientes.
    assert [e.number for e in entries] == [
        "OD-2026-000001",
        "VEN-2026-000001",
        "OD-2024-000001",
        "OD-2026-000002",
    ]


def test_registration_number_is_per_company(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    with company_context(company_b):
        assert simple_entry(admin_b, ledger_b["601"], ledger_b["571"]).registration_number == 1


def test_rejected_or_rolled_back_entries_do_not_leave_registration_gaps(ctx_a, admin_a):
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], amount="-1")

    class Boom(Exception):
        pass

    with pytest.raises(Boom), transaction.atomic():
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
        raise Boom
    assert simple_entry(admin_a, ctx_a["601"], ctx_a["571"]).registration_number == 2


def _raw(company, user, ledger, **kwargs):
    def run():
        entry_id = raw_entry(company.pk, user.pk, **kwargs)
        raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
        raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
        return entry_id

    return run


def test_database_accepts_the_registration_number_given_by_the_sequence(company_a, ctx_a, admin_a):
    db_accepts(_raw(company_a, admin_a, ctx_a))
    assert JournalEntry.objects.get().registration_number == 1


def test_database_rejects_a_registration_number_not_given_by_the_sequence(
    company_a, ctx_a, admin_a
):
    assert db_rejects(_raw(company_a, admin_a, ctx_a, registration_number=7)) == CHECK_VIOLATION


def test_database_rejects_registration_number_taken_without_entry(ctx_a):
    """Tomar un número de registro y no crear el asiento deja un hueco: al confirmar."""
    series = registration_series(fiscal_year_of(ctx_a["601"].company_id, DAY))
    run = lambda: services._next_number(series)  # noqa: E731
    assert db_rejects(run) == CHECK_VIOLATION


def test_database_rejects_reusing_a_registration_number(company_a, ctx_a, admin_a):
    first = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])

    def run():
        # La secuencia avanza pero el asiento reutiliza el número 1.
        services._next_number(registration_series(first.fiscal_year_id))
        entry_id = raw_entry(
            company_a.pk, admin_a.pk, registration_number=first.registration_number
        )
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, debit="1")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, credit="1")

    assert db_rejects(run) == CHECK_VIOLATION


def test_registration_sequence_only_advances_one_by_one(company_a, ctx_a, admin_a):
    """La secuencia del número de registro no puede saltar (accounting_sequence_guard).
    La comprobación max + 1 del trigger es la segunda barrera, para el dueño (que
    podría desactivar la primera); se prueba en test_migration_journals.py."""
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])  # registro 1
    jump = lambda: sql(  # noqa: E731
        "UPDATE accounting_sequence SET last_value = 5 WHERE key = %s",
        [registration_series(fiscal_year_of(ctx_a["601"].company_id, DAY))],
    )
    assert db_rejects(jump) == CHECK_VIOLATION  # la secuencia solo avanza de uno en uno


def test_registration_unique_and_positive_constraints_exist():
    rows = dict(
        sql(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'accounting_journalentry'::regclass "
            "AND conname IN ('entry_unique_registration', 'entry_registration_positive')"
        )
    )
    assert rows["entry_unique_registration"] == (
        "UNIQUE (company_id, fiscal_year_id, registration_number)"
    )
    assert "registration_number >= 1" in rows["entry_registration_positive"]


def test_database_rejects_updating_the_registration_number(ctx_a, admin_a):
    simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    run = lambda: sql("UPDATE accounting_journalentry SET registration_number = 9")  # noqa: E731
    assert db_rejects(run) == "42501"


def test_api_and_audit_include_the_registration_number(company_a, ledger_a, admin_a, client_for):
    client = client_for(admin_a)
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        od = od_journal().pk
    body = {
        "journal": od,
        "date": "2026-03-02",
        "description": "Compra",
        "document_reference": DOCUMENT,
        "lines": [
            {"account": ledger_a["601"].pk, "debit": "5"},
            {"account": ledger_a["571"].pk, "credit": "5"},
        ],
    }
    response = client.post(
        f"{BASE}/entries/", body, format="json", HTTP_HOST=company_host(company_a)
    )
    assert response.status_code == 201, response.content
    assert response.json()["registration_number"] == 2
    listed = client.get(f"{BASE}/entries/", HTTP_HOST=company_host(company_a)).json()
    assert sorted(e["registration_number"] for e in listed["results"]) == [1, 2]
    from apps.core.models import AuditLog

    with company_context(company_a):
        log = AuditLog.objects.get(
            object_type="accounting.JournalEntry", object_id=str(response.json()["id"])
        )
    assert log.changes["registration_number"] == 2


# ------------------------------------------------------------- caracteres de control

CONTROL = {
    "newline": "a\nb",
    "nul": "a\x00b",
    "rtl_override": "FAC‮1-",
    "zero_width_space": "FAC​1",
    "bom": "﻿FAC",
    "soft_hyphen": "FA­C",
}


@pytest.mark.parametrize("value", CONTROL.values(), ids=CONTROL.keys())
def test_service_rejects_control_characters_in_free_texts(ctx_a, admin_a, value):
    sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    entry = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    attempts = [
        lambda: simple_entry(admin_a, ctx_a["601"], ctx_a["571"], document_reference=value),
        lambda: simple_entry(admin_a, ctx_a["601"], ctx_a["571"], description=value),
        lambda: post(
            admin_a,
            [line(ctx_a["601"], debit="1", description=value), line(ctx_a["571"], credit="1")],
        ),
        lambda: reverse_entry(entry, date=DAY, user=admin_a, document_reference=value),
        lambda: reverse_entry(entry, date=DAY, user=admin_a, description=value),
        lambda: services.create_journal(code="COM", name=value, user=admin_a),
        lambda: services.rename_journal(sales, name=value, user=admin_a),
        lambda: services.create_account(code="602", name=value, user=admin_a),
        lambda: services.rename_account(ctx_a["521"], name=value, user=admin_a),
    ]
    for attempt in attempts:
        with pytest.raises(AccountingError, match="caracteres de control"):
            attempt()
    assert JournalEntry.objects.count() == 1
    assert Journal.objects.count() == 2


def test_ordinary_unicode_text_is_accepted(ctx_a, admin_a):
    entry = simple_entry(
        admin_a,
        ctx_a["601"],
        ctx_a["571"],
        description="Compra de café — Ébano, 50 % (Malabo)",
        document_reference="Factura nº 12/2026 «A»",
    )
    assert entry.document_reference == "Factura nº 12/2026 «A»"


@pytest.mark.parametrize("value", CONTROL.values(), ids=CONTROL.keys())
def test_api_rejects_control_characters(company_a, ledger_a, admin_a, client_for, value):
    client = client_for(admin_a)
    headers = {"HTTP_HOST": company_host(company_a)}
    with company_context(company_a):
        od = od_journal().pk
    entry = {
        "journal": od,
        "date": "2026-03-02",
        "description": "Compra",
        "document_reference": DOCUMENT,
        "lines": [
            {"account": ledger_a["601"].pk, "debit": "5"},
            {"account": ledger_a["571"].pk, "credit": "5"},
        ],
    }
    bad_entries = [
        {**entry, "document_reference": value},
        {**entry, "description": value},
        {**entry, "lines": [{**entry["lines"][0], "description": value}, entry["lines"][1]]},
    ]
    for body in bad_entries:
        response = client.post(f"{BASE}/entries/", body, format="json", **headers)
        assert response.status_code == 400, (body, response.content)
    for url, body in (
        (f"{BASE}/journals/", {"code": "COM", "name": value}),
        (f"{BASE}/journals/{od}/rename/", {"name": value}),
        (f"{BASE}/accounts/", {"code": "602", "name": value}),
        (f"{BASE}/accounts/{ledger_a['521'].pk}/rename/", {"name": value}),
    ):
        response = client.post(url, body, format="json", **headers)
        assert response.status_code == 400, (url, response.content)
    with company_context(company_a):
        assert JournalEntry.objects.count() == 0
        assert od_journal().name == "Operaciones diversas"


# ------------------------------------------------- justificante reservado (migración)


@pytest.mark.parametrize(
    "reference", [LEGACY_DOCUMENT_REFERENCE, f"  {LEGACY_DOCUMENT_REFERENCE} "]
)
def test_legacy_document_reference_is_reserved(ctx_a, admin_a, reference):
    with pytest.raises(AccountingError, match="reservada"):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], document_reference=reference)
    entry = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    with pytest.raises(AccountingError, match="reservada"):
        reverse_entry(entry, date=DAY, user=admin_a, document_reference=reference)
    assert JournalEntry.objects.count() == 1


def test_similar_but_different_text_is_allowed(ctx_a, admin_a):
    entry = simple_entry(
        admin_a, ctx_a["601"], ctx_a["571"], document_reference="Sin justificante (caja chica)"
    )
    assert entry.document_reference == "Sin justificante (caja chica)"


# ------------------------------------------- accounting_journal: UPDATE por columnas


def test_app_role_can_only_update_name_and_is_active_of_journals():
    rows = sql(
        "SELECT attname, has_column_privilege(current_user, 'accounting_journal', attname, "
        "'UPDATE') FROM pg_attribute WHERE attrelid = 'accounting_journal'::regclass "
        "AND attnum > 0 AND NOT attisdropped ORDER BY attname"
    )
    assert {name for name, allowed in rows if allowed} == {"is_active", "name"}
    assert sql("SELECT has_table_privilege(current_user, 'accounting_journal', 'UPDATE')") == [
        (False,)
    ]


def test_journal_locks_still_work_with_column_privileges(ctx_a):
    """FOR SHARE (trigger y servicio) y FOR NO KEY UPDATE (servicios) exigen UPDATE en
    al menos una columna: con name e is_active basta."""
    od = od_journal()
    db_accepts(lambda: sql("SELECT id FROM accounting_journal WHERE id = %s FOR SHARE", [od.pk]))
    db_accepts(
        lambda: sql("SELECT id FROM accounting_journal WHERE id = %s FOR NO KEY UPDATE", [od.pk])
    )


@pytest.mark.parametrize("statement", ["created_at = now()", "id = id + 1000"])
def test_app_role_cannot_update_other_journal_columns(ctx_a, statement):
    run = lambda: sql(f"UPDATE accounting_journal SET {statement}")  # noqa: E731, S608
    assert db_rejects(run) == "42501"


@pytest.mark.parametrize(
    "call",
    [
        lambda j, u: services.rename_journal(j, name="Otro", user=u),
        lambda j, u: services.set_journal_active(j, is_active=False, user=u),
    ],
    ids=["rename", "deactivate"],
)
def test_journal_changes_lock_for_no_key_update(ctx_a, admin_a, call):
    """FOR NO KEY UPDATE: no bloquea las comprobaciones de claves foráneas (FOR KEY
    SHARE) de otras transacciones; sí espera a los asientos en curso (FOR SHARE)."""
    with CaptureQueriesContext(connection) as ctx:
        call(od_journal(), admin_a)
    locks = [q["sql"] for q in ctx.captured_queries if "accounting_journal" in q["sql"]]
    assert any("FOR NO KEY UPDATE" in q for q in locks), locks
    assert not any(q.rstrip().endswith("FOR UPDATE") for q in locks), locks


# ------------------------------------------------------------- diario por defecto


def test_default_journal_is_private_and_requires_a_transaction(company_a):
    """Sin transacción (otra conexión, en autocommit) se niega antes de tocar la base."""
    import threading

    assert not hasattr(services, "create_default_journal")
    errors = []

    def run():
        try:
            assert not connection.in_atomic_block
            services._create_default_journal(company_a)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    assert len(errors) == 1 and isinstance(errors[0], RuntimeError), errors


def test_signal_ignores_raw_saves_and_creates_od_otherwise(db):
    (company,) = Company.all_objects.bulk_create(  # sin señales
        [Company(name="Cargada", subdomain="cargada")]
    )
    post_save.send(sender=Company, instance=company, created=True, raw=True)
    with company_context(company):
        assert not Journal.objects.exists()
    post_save.send(sender=Company, instance=company, created=True, raw=False)
    with company_context(company):
        assert list(Journal.objects.values_list("code", flat=True)) == ["OD"]


def test_series_key_helper_matches_service(ctx_a):
    assert series_key(2026) == f"journal_entry:{od_journal().pk}:2026"
