"""Migraciones de diarios (accounting 0010-0012) con datos, adelante y atrás.

Cada prueba usa su propia base desechable (``<base de pruebas>_migr``), creada y
migrada con el rol dueño mediante ``MigrationExecutor``, y la borra al terminar: nunca
toca la base de pruebas compartida ni la base real.

Datos sembrados en el estado 0009 por SQL directo (como dueño, empresa a empresa).
"""

import copy
import datetime
import json

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "migration_check"
BEFORE = [("accounting", "0009_entry_line_count_max")]
AFTER = [("accounting", "0012_journal_guarantees")]
LEGACY = "Sin justificante (asiento anterior a los diarios)"
T0 = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_migr"
    assert name.startswith("test_") and name != _REAL_DB_NAME
    owner = {**copy.deepcopy(base), **settings.TEST_OWNER_DB_CREDENTIALS, "NAME": name}
    conn = DatabaseWrapper(owner, alias=ALIAS)
    with django_db_blocker.unblock():
        with conn._nodb_cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')
        connections[ALIAS] = conn
        try:
            _migrate(conn, MigrationExecutor(conn).loader.graph.leaf_nodes())
            _migrate(conn, BEFORE)
            yield conn
        finally:
            conn.close()
            del connections[ALIAS]
            with conn._nodb_cursor() as cursor:
                cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')


def _migrate(conn, targets):
    executor = MigrationExecutor(conn)
    executor.migrate(targets)


def _q(conn, statement, params=None):
    with conn.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def _as_company(conn, company_id):
    _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company_id)])


def _seed_company(conn, name, user_id, entries, *, gap=False):
    """Empresa con cuentas 571/601 y ``entries``: (año, fecha, created_at, revierte_a).
    ``revierte_a`` es el índice de un asiento anterior. Con ``gap`` la numeración se
    salta el 2 (desactivando a propósito las guardas, solo en esta transacción)."""
    with transaction.atomic(using=ALIAS):
        company = _q(
            conn,
            INSERT_COMPANY_SQL,
            [name],
        )[0][0]
        _as_company(conn, company)
        accounts = {
            code: _q(
                conn,
                "INSERT INTO accounting_account (company_id, code, name, is_active, created_at)"
                " VALUES (%s, %s, 'x', true, now()) RETURNING id",
                [company, code],
            )[0][0]
            for code in ("571", "601")
        }
        if gap:
            for trigger in ("accounting_sequence_guard", "accounting_sequence_used"):
                _q(conn, f"ALTER TABLE accounting_sequence DISABLE TRIGGER {trigger}")
            _q(
                conn,
                "ALTER TABLE accounting_journalentry DISABLE TRIGGER accounting_entry_number_guard",
            )
        ids = []
        for n, (year, date, created_at, reverses) in enumerate(entries):
            number = _q(
                conn,
                "INSERT INTO accounting_sequence (company_id, key, last_value) "
                "VALUES (%s, %s, 1) ON CONFLICT (company_id, key) DO UPDATE "
                "SET last_value = accounting_sequence.last_value + 1 RETURNING last_value",
                [company, f"journal_entry:{year}"],
            )[0][0]
            if gap and n == 1:
                _q(conn, "UPDATE accounting_sequence SET last_value = last_value + 1 "
                         "WHERE company_id = %s", [company])  # fmt: skip
                number += 1
            reversal_of = ids[reverses] if reverses is not None else None
            entry = _q(
                conn,
                "INSERT INTO accounting_journalentry (company_id, year, sequence_number, date,"
                " description, line_count, reversal_of_id, created_by_id, created_at) "
                "VALUES (%s, %s, %s, %s, 'x', 2, %s, %s, %s) RETURNING id",
                [company, year, number, date, reversal_of, user_id, created_at],
            )[0][0]
            debit, credit = ("0", "100") if reverses is not None else ("100", "0")
            for line_no, code, d, c in ((1, "601", debit, credit), (2, "571", credit, debit)):
                _q(
                    conn,
                    "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                    "account_id, debit, credit, description) VALUES (%s,%s,%s,%s,%s,%s,'')",
                    [company, entry, line_no, accounts[code], d, c],
                )
            ids.append(entry)
        _q(conn, "SET CONSTRAINTS ALL IMMEDIATE")
        if gap:
            _q(
                conn,
                "ALTER TABLE accounting_journalentry ENABLE TRIGGER accounting_entry_number_guard",
            )
            for trigger in ("accounting_sequence_guard", "accounting_sequence_used"):
                _q(conn, f"ALTER TABLE accounting_sequence ENABLE TRIGGER {trigger}")
    return company, ids


def _user(conn):
    with transaction.atomic(using=ALIAS):
        return _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'm@example.com', '', true, false, now())"
            " RETURNING id",
        )[0][0]


def _snapshot(conn, companies):
    out = {}
    for company in companies:
        with transaction.atomic(using=ALIAS):
            _as_company(conn, company)
            out[company] = {
                "entries": _q(
                    conn,
                    "SELECT id, year, sequence_number, date, reversal_of_id "
                    "FROM accounting_journalentry ORDER BY id",
                ),
                "sequences": _q(
                    conn, "SELECT key, last_value FROM accounting_sequence ORDER BY key"
                ),
            }
    return out


def _disabled_triggers(conn):
    return _q(
        conn,
        "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND NOT t.tgisinternal AND t.tgenabled = 'D'",
    )


def _applied(conn):
    return _q(
        conn,
        "SELECT max(name) FROM django_migrations WHERE app = 'accounting'",
    )[0][0]


def _seed(conn):
    user = _user(conn)
    # Empresa A: el asiento 2 se registró ANTES que el 1 (created_at): el número de
    # registro sigue (created_at, id), no el id ni el número de la serie.
    a, a_ids = _seed_company(
        conn,
        "A",
        user,
        [
            (2025, "2025-05-01", T0 + datetime.timedelta(minutes=2), None),
            (2025, "2025-06-01", T0 + datetime.timedelta(minutes=1), None),
            (2026, "2026-01-10", T0 + datetime.timedelta(minutes=3), None),
            (2026, "2026-01-12", T0 + datetime.timedelta(minutes=4), 0),  # reversión
        ],
    )
    b, b_ids = _seed_company(
        conn, "B", user, [(2026, "2026-02-01", T0 + datetime.timedelta(minutes=5), None)]
    )
    empty, _ = _seed_company(conn, "Vacía", user, [])
    return user, {a: a_ids, b: b_ids, empty: []}


def test_journal_migrations_forward_and_backward_with_data(scratch):
    conn = scratch
    user, companies = _seed(conn)
    a, b, empty = companies
    before = _snapshot(conn, companies)

    # ------------------------------------------------------------------ adelante
    _migrate(conn, AFTER)
    assert _disabled_triggers(conn) == []
    expected_registration = {a: {companies[a][1]: 1, companies[a][0]: 2,
                                 companies[a][2]: 3, companies[a][3]: 4},
                             b: {companies[b][0]: 1}, empty: {}}  # fmt: skip
    for company in companies:
        with transaction.atomic(using=ALIAS):
            _as_company(conn, company)
            journals = _q(conn, "SELECT id, code, name, is_active FROM accounting_journal")
            assert [j[1:] for j in journals] == [("OD", "Operaciones diversas", True)]
            od = journals[0][0]
            rows = _q(
                conn,
                "SELECT id, year, sequence_number, date, reversal_of_id, journal_id, "
                "registration_number, document_reference, document_date "
                "FROM accounting_journalentry ORDER BY id",
            )
            # Nada renumerado.
            assert [r[:5] for r in rows] == before[company]["entries"]
            assert all(r[5] == od and r[7] == LEGACY and r[8] is None for r in rows)
            assert {r[0]: r[6] for r in rows} == expected_registration[company]
            sequences = dict(_q(conn, "SELECT key, last_value FROM accounting_sequence"))
            old = dict(before[company]["sequences"])
            assert sequences == {
                **{f"journal_entry:{od}:{k.split(':')[1]}": v for k, v in old.items()},
                **({"entry_registration": len(rows)} if rows else {}),
            }
            audit = _q(
                conn,
                "SELECT action, object_id, changes FROM core_auditlog "
                "WHERE object_type = 'accounting.Journal' ORDER BY id",
            )
            assert [(x[0], x[1]) for x in audit] == [("create", str(od)), ("update", str(od))]
            summary = json.loads(audit[1][2])
            assert summary["entries_assigned"] == len(rows)
            assert summary["document_reference"] == LEGACY
            assert summary["registration_numbers"] == ([1, len(rows)] if rows else None)
            assert summary["series"] == {k.split(":")[1]: [1, v] for k, v in old.items()}

    # La guarda max + 1 del número de registro (segunda barrera, para el dueño).
    with (
        pytest.raises(DatabaseError, match="número de registro"),
        transaction.atomic(using=ALIAS),
    ):
        _as_company(conn, b)
        od = _q(conn, "SELECT id FROM accounting_journal")[0][0]
        # La secuencia salta a 5 sin pasar por sus guardas (solo el dueño puede).
        for trigger in ("accounting_sequence_guard", "accounting_sequence_used"):
            _q(conn, f"ALTER TABLE accounting_sequence DISABLE TRIGGER {trigger}")
        _q(
            conn,
            "UPDATE accounting_sequence SET last_value = 5 WHERE key = 'entry_registration'",
        )
        _q(conn, "SET CONSTRAINTS ALL IMMEDIATE")
        for trigger in ("accounting_sequence_guard", "accounting_sequence_used"):
            _q(conn, f"ALTER TABLE accounting_sequence ENABLE TRIGGER {trigger}")
        _q(conn, "SET CONSTRAINTS ALL DEFERRED")
        _q(
            conn,
            "UPDATE accounting_sequence SET last_value = last_value + 1 WHERE key = %s",
            [f"journal_entry:{od}:2026"],
        )
        _q(
            conn,
            "INSERT INTO accounting_journalentry (company_id, journal_id, "
            "registration_number, year, sequence_number, date, description, "
            "document_reference, line_count, created_by_id, created_at) "
            "VALUES (%s, %s, 5, 2026, 2, '2026-02-02', 'x', 'FAC', 2, %s, now())",
            [b, od, user],
        )
    assert _disabled_triggers(conn) == []

    # --------------------------------------------------------------------- atrás
    _migrate(conn, BEFORE)
    assert _applied(conn) == BEFORE[0][1]
    assert _snapshot(conn, companies) == before
    assert _q(conn, "SELECT to_regclass('accounting_journal')") == [(None,)]
    assert _disabled_triggers(conn) == []
    with transaction.atomic(using=ALIAS):
        _as_company(conn, a)
        audit = _q(
            conn,
            "SELECT action, changes->>'migration' FROM core_auditlog "
            "WHERE object_type = 'accounting.Journal' ORDER BY id",
        )
    assert [x[0] for x in audit] == ["create", "update", "update", "delete"]
    assert all(x[1].startswith("accounting.0011") for x in audit)

    # ------------------------------- adelante otra vez: idempotente con los mismos datos
    _migrate(conn, AFTER)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, a)
        assert _q(
            conn, "SELECT count(*) FROM accounting_journalentry WHERE registration_number IS NULL"
        ) == [(0,)]


def test_backward_migration_refuses_to_lose_new_data(scratch):
    conn = scratch
    user, companies = _seed(conn)
    a = next(iter(companies))
    _migrate(conn, AFTER)
    with transaction.atomic(using=ALIAS):
        _as_company(conn, a)
        _q(
            conn,
            "INSERT INTO accounting_journal (company_id, code, name, is_active, created_at) "
            "VALUES (%s, 'VEN', 'Ventas', true, now())",
            [a],
        )
    with pytest.raises(DatabaseError, match="sin perder información"):
        _migrate(conn, BEFORE)
    assert _applied(conn) == AFTER[0][1]
    assert _disabled_triggers(conn) == []


def test_forward_migration_fails_on_a_numbering_gap_without_touching_anything(scratch):
    conn = scratch
    user = _user(conn)
    gap_company, _ = _seed_company(
        conn,
        "Con hueco",
        user,
        [
            (2026, "2026-01-10", T0, None),
            (2026, "2026-01-11", T0 + datetime.timedelta(minutes=1), None),
        ],
        gap=True,
    )
    before = _snapshot(conn, [gap_company])
    assert [e[2] for e in before[gap_company]["entries"]] == [1, 3]  # hueco en el 2
    with pytest.raises(DatabaseError, match="huecos"):
        _migrate(conn, AFTER)
    # La 0010 se aplicó (transacción propia) y la 0011 no hizo nada.
    assert _applied(conn) == "0010_journals"
    assert _disabled_triggers(conn) == []
    with transaction.atomic(using=ALIAS):
        _as_company(conn, gap_company)
        assert _q(conn, "SELECT count(*) FROM accounting_journal") == [(0,)]
        assert _q(
            conn, "SELECT count(*) FROM accounting_journalentry WHERE journal_id IS NOT NULL"
        ) == [(0,)]
    _migrate(conn, BEFORE)
    assert _snapshot(conn, [gap_company]) == before
