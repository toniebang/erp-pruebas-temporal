"""Migraciones parties 0001 y accounting 0018 (terceros y contabilidad auxiliar), adelante
y atrás, con datos.

Base desechable (``<base de pruebas>_pty``) creada y migrada con el rol dueño, como
``test_fiscal_migration.py``; nunca toca la base de pruebas compartida ni la real.
"""

import copy

import pytest
from django.conf import settings
from django.db import DatabaseError, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import INSERT_COMPANY_SQL

pytestmark = pytest.mark.django_db

ALIAS = "parties_migration_check"
BEFORE = [("accounting", "0017_fiscal_years_periods"), ("parties", None)]
ACCOUNTING_BEFORE = [("accounting", "0017_fiscal_years_periods")]
AFTER = [("accounting", "0018_parties_subsidiary_ledger")]


@pytest.fixture
def scratch(django_db_setup, django_db_blocker):
    from tests.conftest import _REAL_DB_NAME

    base = connections["default"].settings_dict
    name = f"{base['NAME']}_pty"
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
            yield conn
        finally:
            conn.close()
            del connections[ALIAS]
            with conn._nodb_cursor() as cursor:
                cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')


def _migrate(conn, targets):
    MigrationExecutor(conn).migrate(targets)


def _q(conn, statement, params=None):
    with conn.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def _as_company(conn, company_id):
    _q(conn, "SELECT set_config('app.company_id', %s, true)", [str(company_id)])


def _applied(conn, app):
    return _q(conn, "SELECT max(name) FROM django_migrations WHERE app = %s", [app])[0][0]


def _column_exists(conn, table, column):
    return bool(
        _q(
            conn,
            "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            [table, column],
        )
    )


def _function_source(conn, name):
    return _q(conn, "SELECT prosrc FROM pg_proc WHERE proname = %s", [name])[0][0]


def _seed(conn):
    """Empresa con OD, cuentas 571/601/411, usuario admin y ejercicio 2025 (SQL directo)."""
    with transaction.atomic(using=ALIAS):
        user = _q(
            conn,
            "INSERT INTO core_user (password, is_superuser, email, full_name, is_active, "
            "is_staff, date_joined) VALUES ('x', false, 'pty@example.com', '', true, false, "
            "now()) RETURNING id",
        )[0][0]
        company = _q(
            conn,
            INSERT_COMPANY_SQL,
            ["A"],
        )[0][0]
        _q(
            conn,
            "INSERT INTO core_membership (user_id, company_id, role, is_active, created_at) "
            "VALUES (%s, %s, 'admin', true, now())",
            [user, company],
        )
        _as_company(conn, company)
        journal = _q(
            conn,
            "INSERT INTO accounting_journal (company_id, code, name, is_active, created_at) "
            "VALUES (%s, 'OD', 'Operaciones diversas', true, now()) RETURNING id",
            [company],
        )[0][0]
        accounts = {
            code: _q(
                conn,
                "INSERT INTO accounting_account (company_id, code, name, is_active, created_at)"
                " VALUES (%s, %s, 'x', true, now()) RETURNING id",
                [company, code],
            )[0][0]
            for code in ("571", "601", "411")
        }
        fy = _q(
            conn,
            "INSERT INTO accounting_fiscalyear (company_id, start_date, end_date, created_at, "
            "created_by_id) VALUES (%s, '2025-01-01', '2025-12-31', now(), %s) RETURNING id",
            [company, user],
        )[0][0]
        _q(
            conn,
            "INSERT INTO accounting_accountingperiod (company_id, fiscal_year_id, start_date, "
            "end_date, status) SELECT %s, %s, m::date, (m + interval '1 month')::date - 1, "
            "'open' FROM generate_series('2025-01-01'::timestamp, '2025-12-01'::timestamp, "
            "interval '1 month') AS m ORDER BY m",
            [company, fy],
        )
    return {"user": user, "company": company, "journal": journal, "accounts": accounts}


def _post(conn, seed, debit_code, credit_code, *, party=None, party_code=None):
    """Asiento de 100 por SQL directo; ``party`` va en la línea de ``party_code``."""
    company = seed["company"]
    with transaction.atomic(using=ALIAS):
        _as_company(conn, company)

        def next_number(key):
            return _q(
                conn,
                "INSERT INTO accounting_sequence (company_id, key, last_value) "
                "VALUES (%s, %s, 1) ON CONFLICT (company_id, key) DO UPDATE "
                "SET last_value = accounting_sequence.last_value + 1 RETURNING last_value",
                [company, key],
            )[0][0]

        registration = next_number("entry_registration")
        number = next_number(f"journal_entry:{seed['journal']}:2025")
        entry = _q(
            conn,
            "INSERT INTO accounting_journalentry (company_id, journal_id, registration_number, "
            "year, sequence_number, date, description, document_reference, line_count, "
            "created_by_id, created_at) VALUES (%s, %s, %s, 2025, %s, '2025-05-01', 'x', "
            "'FAC-1', 2, %s, now()) RETURNING id",
            [company, seed["journal"], registration, number, seed["user"]],
        )[0][0]
        for line_no, code, debit, credit in ((1, debit_code, 100, 0), (2, credit_code, 0, 100)):
            if party is None:
                _q(
                    conn,
                    "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                    "account_id, debit, credit, description) VALUES (%s, %s, %s, %s, %s, %s, '')",
                    [company, entry, line_no, seed["accounts"][code], debit, credit],
                )
            else:
                _q(
                    conn,
                    "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                    "account_id, debit, credit, description, party_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, '', %s)",
                    [
                        company,
                        entry,
                        line_no,
                        seed["accounts"][code],
                        debit,
                        credit,
                        party if code == party_code else None,
                    ],
                )
        _q(conn, "SET CONSTRAINTS ALL IMMEDIATE")
    return entry


def _new_party(conn, seed):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        return _q(
            conn,
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, is_customer, "
            "is_supplier, tax_id, country, legal_form, trade_register_number, address, city, "
            "email, phone, notes, is_active, created_at, created_by_id) VALUES "
            "(%s, '', 'Cliente', '', 'company', true, false, '', 'GQ', '', '', '', '', '', '', "
            "'', true, now(), %s) RETURNING id",
            [seed["company"], seed["user"]],
        )[0][0]


def _lines(conn, seed):
    with transaction.atomic(using=ALIAS):
        _as_company(conn, seed["company"])
        return _q(
            conn,
            "SELECT entry_id, line_no, account_id, debit, credit "
            "FROM accounting_journalentryline ORDER BY entry_id, line_no",
        )


def test_forwards_and_backwards_with_existing_entries(scratch):
    _migrate(scratch, BEFORE)
    assert _applied(scratch, "parties") is None
    assert not _column_exists(scratch, "accounting_journalentryline", "party_id")
    assert not _column_exists(scratch, "accounting_account", "requires_party")
    assert "party" not in _function_source(scratch, "accounting_line_guard")
    assert "party" not in _function_source(scratch, "accounting_check_entry")
    assert "requires_party" not in _function_source(scratch, "accounting_account_guard")
    seed = _seed(scratch)
    _post(scratch, seed, "601", "571")
    _post(scratch, seed, "411", "571")
    before = _lines(scratch, seed)

    _migrate(scratch, AFTER)
    assert _applied(scratch, "accounting") == "0018_parties_subsidiary_ledger"
    assert _applied(scratch, "parties") == "0001_initial"
    # Los asientos existentes no cambian: sin tercero y sus cuentas no lo exigen.
    assert _lines(scratch, seed) == before
    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        assert (
            _q(scratch, "SELECT count(*) FROM accounting_account WHERE requires_party")[0][0] == 0
        )
    assert "requires_party" in _function_source(scratch, "accounting_line_guard")
    assert "party_id" in _function_source(scratch, "accounting_check_entry")
    assert "requires_party" in _function_source(scratch, "accounting_account_guard")

    # 411 no puede pasar a exigir tercero: ya tiene una línea sin él.
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        _q(
            scratch,
            "UPDATE accounting_account SET requires_party = true WHERE id = %s",
            [seed["accounts"]["411"]],
        )
    assert excinfo.value.__cause__.sqlstate == "23514"

    # Sin terceros ni cuentas que los exijan se puede volver atrás sin perder nada.
    _migrate(scratch, BEFORE)
    assert _lines(scratch, seed) == before
    assert not _column_exists(scratch, "accounting_journalentryline", "party_id")
    _migrate(scratch, AFTER)
    assert _lines(scratch, seed) == before


def test_backwards_is_refused_when_parties_are_used(scratch):
    seed = _seed(scratch)
    party = _new_party(scratch, seed)
    # Con un tercero pero sin uso, la 0018 se puede revertir; la parties 0001 no.
    with pytest.raises(DatabaseError, match="hay empresas con terceros"):
        _migrate(scratch, BEFORE)
    assert _applied(scratch, "parties") == "0001_initial"
    assert _applied(scratch, "accounting") == "0017_fiscal_years_periods"
    _migrate(scratch, AFTER)

    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        _q(
            scratch,
            "UPDATE accounting_account SET requires_party = true WHERE id = %s",
            [seed["accounts"]["411"]],
        )
    with pytest.raises(DatabaseError, match="cuentas que lo exigen"):
        _migrate(scratch, ACCOUNTING_BEFORE)
    assert _applied(scratch, "accounting") == "0018_parties_subsidiary_ledger"

    _post(scratch, seed, "411", "571", party=party, party_code="411")
    with pytest.raises(DatabaseError, match="líneas con tercero"):
        _migrate(scratch, ACCOUNTING_BEFORE)
    assert _applied(scratch, "accounting") == "0018_parties_subsidiary_ledger"
    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        assert (
            _q(
                scratch,
                "SELECT count(*) FROM accounting_journalentryline WHERE party_id = %s",
                [party],
            )[0][0]
            == 1
        )


GUARDED_UPDATES = [
    ("UPDATE accounting_account SET requires_party = true WHERE id = %s", "411"),
    ("UPDATE accounting_account SET allows_posting = false WHERE id = %s", "571"),
]


def test_account_guard_checks_lines_with_the_account_company(scratch):
    """Falla cerrado (revisión de seguridad B2): el trigger accounting_account_guard mira
    las líneas con la empresa de la cuenta como empresa activa, no con la de la sesión.

    Con el rol de la aplicación no se puede llegar aquí con otra empresa: la RLS forzada
    de las cuentas oculta la fila al UPDATE. Para probarlo, el dueño (conexión de la base
    desechable) quita FORCE en las cuentas dentro de la transacción (se deshace con el
    error) y cambia la cuenta con otra empresa activa, o ninguna: las líneas, que siguen
    con RLS forzada, quedarían ocultas sin el set_config del trigger. Una sola base para
    todos los casos (crearla cuesta unos segundos)."""
    # El asiento se inserta con el esquema anterior a la 0021 (número de registro global);
    # el trigger de cuentas no cambia en la 0021.
    _migrate(scratch, [("accounting", "0020_purchase_invoice_reference")])
    seed = _seed(scratch)
    _post(scratch, seed, "411", "571")
    for context in ("", str(seed["company"] + 1000)):
        for statement, code in GUARDED_UPDATES:
            with pytest.raises(DatabaseError) as excinfo, transaction.atomic(using=ALIAS):
                _q(scratch, "ALTER TABLE accounting_account NO FORCE ROW LEVEL SECURITY")
                _q(scratch, "SELECT set_config('app.company_id', %s, true)", [context])
                # Sin la corrección, el EXISTS del trigger no vería estas líneas:
                assert _q(scratch, "SELECT count(*) FROM accounting_journalentryline") == [(0,)]
                _q(scratch, statement, [seed["accounts"][code]])
            assert excinfo.value.__cause__.sqlstate == "23514", (context, code)
    assert _q(
        scratch,
        "SELECT relforcerowsecurity FROM pg_class WHERE relname = 'accounting_account'",
    ) == [(True,)]
    with transaction.atomic(using=ALIAS):
        _as_company(scratch, seed["company"])
        assert _q(
            scratch,
            "SELECT code, requires_party, allows_posting FROM accounting_account "
            "WHERE code IN ('411', '571') ORDER BY code",
        ) == [("411", False, True), ("571", False, True)]
        # En el camino correcto el trigger restaura la empresa activa de la sesión.
        _q(
            scratch,
            "UPDATE accounting_account SET name = 'y' WHERE id = %s",
            [seed["accounts"]["411"]],
        )
        assert _q(scratch, "SELECT current_setting('app.company_id')") == [(str(seed["company"]),)]
