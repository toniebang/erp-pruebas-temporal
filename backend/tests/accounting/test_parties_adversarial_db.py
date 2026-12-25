"""Intentos adversariales por SQL directo con el rol de la aplicación (``erp_app``) contra la
contabilidad auxiliar (función 5): triggers, RLS, permisos y espejo de las reversiones.

Complementa ``test_parties_database.py`` (accounting y parties) sin repetirlo: aquí van
desactivar triggers o RLS, sustituir funciones, reversiones manipuladas, UPDATE de
columnas con CHECK y el contexto de empresa vacío o ajeno."""

import pytest
from django.db import DatabaseError, transaction

from apps.accounting.models import JournalEntry, JournalEntryLine
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    D,
    db_accepts,
    db_rejects,
    line,
    post,
    raw_entry,
    sql,
)
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

# 42501 (privilegios) o 42809/42883...: lo importante es que falle. "must be owner" es
# 42501 en Postgres.
OWNER_ONLY = {INSUFFICIENT_PRIVILEGE}


@pytest.fixture
def ledger(company_a, admin_a):
    return make_party_ledger(company_a, admin_a)


@pytest.fixture
def party(company_a, admin_a, ledger):
    with company_context(company_a):
        return make_party(admin_a)


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def _line(company_id, entry_id, line_no, account_id, debit, credit, party_id=None):
    # is_storno: copia de "el asiento es una reversión" (migración 0021).
    is_storno = bool(
        sql(
            "SELECT reversal_of_id IS NOT NULL FROM accounting_journalentry WHERE id = %s",
            [entry_id],
        )[0][0]
    )
    sql(
        "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, account_id, "
        "debit, credit, description, party_id, is_storno) "
        "VALUES (%s, %s, %s, %s, %s, %s, '', %s, %s)",
        [company_id, entry_id, line_no, account_id, D(debit), D(credit), party_id, is_storno],
    )


def _sale(user, ledger, party, amount="100", date=DAY):
    return post(
        user,
        [line(ledger["411"], debit=amount, party=party), line(ledger["701"], credit=amount)],
        date=date,
    )


# ------------------------------------------------------------- desactivar las garantías


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE parties_party DISABLE TRIGGER parties_party_guard",
        "ALTER TABLE parties_party DISABLE TRIGGER ALL",
        "ALTER TABLE accounting_journalentryline DISABLE TRIGGER ALL",
        "ALTER TABLE accounting_account DISABLE TRIGGER ALL",
        "DROP TRIGGER parties_party_guard ON parties_party",
        "ALTER TABLE parties_party NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE parties_party DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE accounting_journalentryline DROP CONSTRAINT "
        "accounting_journalentryline_party_id_same_company",
        "ALTER TABLE parties_party DROP CONSTRAINT party_unique_tax_id",
        "DROP POLICY parties_party_company_isolation ON parties_party",
        "ALTER POLICY parties_party_company_isolation ON parties_party USING (true)",
        "SET session_replication_role = replica",
        "CREATE OR REPLACE FUNCTION accounting_line_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "CREATE OR REPLACE FUNCTION parties_party_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "ALTER TABLE parties_party OWNER TO CURRENT_USER",
    ],
)
def test_app_role_cannot_disable_or_replace_the_guarantees(statement):
    assert _sqlstate(lambda: sql(statement)) in OWNER_ONLY | {"42704"}


def test_app_role_cannot_grant_itself_delete_or_truncate():
    """GRANT sin privilegios solo avisa (WARNING): se comprueba que no cambia nada."""
    with transaction.atomic():
        sql("GRANT DELETE, TRUNCATE ON parties_party TO CURRENT_USER")
        assert sql(
            "SELECT has_table_privilege(current_user, 'parties_party', 'DELETE'), "
            "has_table_privilege(current_user, 'parties_party', 'TRUNCATE')"
        ) == [(False, False)]


def test_app_role_cannot_create_shadowing_functions_in_public():
    """Sin CREATE en el esquema public: no puede colar funciones con nombres del sistema."""
    state = _sqlstate(
        lambda: sql(
            "CREATE FUNCTION public.starts_with(text, text) RETURNS boolean "
            "LANGUAGE sql AS 'SELECT true'"
        )
    )
    assert state == INSUFFICIENT_PRIVILEGE


def test_row_security_off_does_not_bypass_rls(company_a, company_b, admin_a, admin_b):
    with company_context(company_b):
        make_party(admin_b, "De B")
    with company_context(company_a):
        state = _sqlstate(
            lambda: (
                sql("SET LOCAL row_security = off"),
                sql("SELECT count(*) FROM parties_party"),
            )
        )
        assert state == INSUFFICIENT_PRIVILEGE


def test_empty_or_garbage_company_setting_sees_and_writes_nothing(company_a, admin_a):
    with company_context(company_a):
        make_party(admin_a, "De A")
        with transaction.atomic():
            sql("SELECT set_config('app.company_id', '', true)")
            assert sql("SELECT count(*) FROM parties_party") == [(0,)]
            sql("UPDATE parties_party SET city = 'X'")
            assert (
                _sqlstate(
                    lambda: sql(
                        "INSERT INTO parties_party (company_id, code, name, trade_name, kind, "
                        "is_customer, is_supplier, tax_id, country, legal_form, "
                        "trade_register_number, address, city, email, phone, notes, is_active, "
                        "created_at, created_by_id) VALUES (%s, '', 'X', '', 'company', false, "
                        "false, '', 'GQ', '', '', '', '', '', '', '', true, now(), %s)",
                        [company_a.pk, admin_a.pk],
                    )
                )
                == INSUFFICIENT_PRIVILEGE
            )
            sql("SELECT set_config('app.company_id', %s, true)", [str(company_a.pk)])
        assert set(Party.objects.values_list("city", flat=True)) == {""}


def test_rls_hides_other_company_lines_with_party(company_a, company_b, admin_a, admin_b, ledger):
    ledger_b = make_party_ledger(company_b, admin_b)
    with company_context(company_b):
        foreign = make_party(admin_b, "De B")
        _sale(admin_b, ledger_b, foreign)
    with company_context(company_a):
        assert sql(
            "SELECT count(*) FROM accounting_journalentryline WHERE party_id = %s", [foreign.pk]
        ) == [(0,)]


# ------------------------------------------------------------- líneas manipuladas


def test_line_with_party_into_another_company_entry_is_rejected(
    company_a, company_b, admin_a, admin_b, ledger, party
):
    """Una línea con company_id de B (y tercero de A) choca con la RLS o la FK."""
    with company_context(company_a):

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk)
            _line(company_b.pk, entry_id, 1, ledger["411"].pk, "100", "0", party.pk)

        assert db_rejects(run) in (INSUFFICIENT_PRIVILEGE, FK_VIOLATION, CHECK_VIOLATION)


def test_line_number_outside_the_entry_cannot_smuggle_a_party(company_a, admin_a, ledger, party):
    with company_context(company_a):
        entry = _sale(admin_a, ledger, party)
        state = db_rejects(
            lambda: _line(company_a.pk, entry.pk, 3, ledger["411"].pk, "5", "0", party.pk)
        )
        assert state == CHECK_VIOLATION


def test_insert_line_with_inactive_party_raw_after_service_deactivation(
    company_a, admin_a, ledger, party
):
    """Desactivado por el servicio (saldo cero: nunca usado), el trigger lo rechaza en
    un asiento nuevo aunque se intente con la misma cuenta y en otra línea."""
    with company_context(company_a):
        party_services.set_party_active(party, is_active=False, user=admin_a)

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk)
            _line(company_a.pk, entry_id, 1, ledger["701"].pk, "0", "100")
            _line(company_a.pk, entry_id, 2, ledger["411"].pk, "100", "0", party.pk)

        assert db_rejects(run) == CHECK_VIOLATION


def test_raw_reversal_of_another_entry_that_used_the_party_must_still_mirror(
    company_a, admin_a, ledger, party
):
    """La exención de tercero desactivado exige que esté en el asiento revertido; aun así
    la reversión debe ser su storno exacto (otro importe -> rechazada)."""
    with company_context(company_a):
        original = _sale(admin_a, ledger, party, "100")
        post(
            admin_a,
            [line(ledger["571"], debit="100"), line(ledger["411"], credit="100", party=party)],
        )
        party_services.set_party_active(party, is_active=False, user=admin_a)

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=original.pk)
            _line(company_a.pk, entry_id, 1, ledger["411"].pk, "-999", "0", party.pk)
            _line(company_a.pk, entry_id, 2, ledger["701"].pk, "0", "-999")

        assert db_rejects(run) == CHECK_VIOLATION


def test_raw_reversal_with_party_moved_to_another_line_is_rejected(company_a, admin_a, ledger):
    """Dos terceros en el original; la reversión los intercambia de línea con los mismos
    importes totales: no es el espejo."""
    with company_context(company_a):
        p1, p2 = make_party(admin_a, "Uno"), make_party(admin_a, "Dos")
        original = post(
            admin_a,
            [
                line(ledger["411"], debit="100", party=p1),
                line(ledger["411"], debit="200", party=p2),
                line(ledger["701"], credit="300"),
            ],
        )

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=original.pk, line_count=3)
            _line(company_a.pk, entry_id, 1, ledger["411"].pk, "-100", "0", p2.pk)
            _line(company_a.pk, entry_id, 2, ledger["411"].pk, "-200", "0", p1.pk)
            _line(company_a.pk, entry_id, 3, ledger["701"].pk, "0", "-300")

        assert db_rejects(run) == CHECK_VIOLATION


def test_raw_reversal_dropping_the_party_is_rejected(company_a, admin_a, ledger, party):
    with company_context(company_a):
        original = _sale(admin_a, ledger, party)

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=original.pk)
            _line(company_a.pk, entry_id, 1, ledger["411"].pk, "-100", "0", None)
            _line(company_a.pk, entry_id, 2, ledger["701"].pk, "0", "-100")

        assert db_rejects(run) == CHECK_VIOLATION


def test_raw_exact_mirror_reversal_is_accepted(company_a, admin_a, ledger, party):
    """Control positivo de las dos anteriores."""
    with company_context(company_a):
        original = _sale(admin_a, ledger, party)

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=original.pk)
            _line(company_a.pk, entry_id, 1, ledger["411"].pk, "-100", "0", party.pk)
            _line(company_a.pk, entry_id, 2, ledger["701"].pk, "0", "-100")

        db_accepts(run)


# ------------------------------------------------------------- UPDATE de terceros


@pytest.mark.parametrize(
    "assignment",
    [
        "tax_id = 'abc'",
        "tax_id = 'A B'",
        "tax_id = 'ÑIF'",
        "code = 'cli'",
        "code = ' X'",
        "country = 'gq'",
        "country = 'GQQ'",
        "name = ' '",
        "kind = 'trust'",
    ],
)
def test_raw_update_cannot_break_the_normalization_checks(company_a, admin_a, assignment):
    with company_context(company_a):
        party = make_party(admin_a)
        state = _sqlstate(
            lambda: sql(f"UPDATE parties_party SET {assignment} WHERE id = %s", [party.pk])  # noqa: S608
        )
        assert state in (CHECK_VIOLATION, "22001")


def test_raw_update_to_duplicate_tax_id_or_code_is_rejected(company_a, admin_a):
    with company_context(company_a):
        make_party(admin_a, "Uno", code="C1", tax_id="N1")
        other = make_party(admin_a, "Dos", code="C2", tax_id="N2")
        for assignment in ("tax_id = 'N1'", "code = 'C1'"):
            state = _sqlstate(
                lambda a=assignment: sql(
                    f"UPDATE parties_party SET {a} WHERE id = %s",  # noqa: S608
                    [other.pk],
                )
            )
            assert state == "23505"


def test_raw_update_cannot_move_a_party_to_another_company_via_upsert(
    company_a, company_b, admin_a
):
    """INSERT ... ON CONFLICT DO UPDATE tampoco cambia la empresa (sin permiso de UPDATE
    de company_id)."""
    with company_context(company_a):
        party = make_party(admin_a, tax_id="N1")
        state = _sqlstate(
            lambda: sql(
                "INSERT INTO parties_party (id, company_id, code, name, trade_name, kind, "
                "is_customer, is_supplier, tax_id, country, legal_form, trade_register_number, "
                "address, city, email, phone, notes, is_active, created_at, created_by_id) "
                "VALUES (%s, %s, '', 'X', '', 'company', false, false, '', 'GQ', '', '', '', "
                "'', '', '', '', true, now(), %s) "
                "ON CONFLICT (id) DO UPDATE SET company_id = EXCLUDED.company_id",
                [party.pk, company_a.pk, admin_a.pk],
            )
        )
        assert state == INSUFFICIENT_PRIVILEGE
        assert Party.objects.get(pk=party.pk).company_id == company_a.pk


def test_raw_deactivation_with_balance_is_not_blocked_by_the_database(
    company_a, admin_a, ledger, party
):
    """Documenta el alcance de D-062: la regla "solo con saldo cero" es del servicio. Por
    SQL directo el rol de la aplicación puede desactivar un tercero con saldo (columna
    is_active con permiso de UPDATE). Igual que las cuentas (D-014)."""
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        db_accepts(
            lambda: sql("UPDATE parties_party SET is_active = false WHERE id = %s", [party.pk])
        )


# ------------------------------------------------------------- requires_party


def test_raw_flip_requires_party_on_an_account_with_mixed_lines_is_rejected_both_ways(
    company_a, admin_a, ledger, party
):
    """Una cuenta con líneas con tercero no puede dejar de exigirlo, tampoco en el mismo
    UPDATE que cambia otra columna."""
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        state = _sqlstate(
            lambda: sql(
                "UPDATE accounting_account SET requires_party = false, name = 'X' WHERE id = %s",
                [ledger["411"].pk],
            )
        )
        assert state == CHECK_VIOLATION
        post(admin_a, [line(ledger["571"], debit="5"), line(ledger["701"], credit="5")])
        for code in ("571", "701"):
            state = _sqlstate(
                lambda c=code: sql(
                    "UPDATE accounting_account SET requires_party = true WHERE id = %s",
                    [ledger[c].pk],
                )
            )
            assert state == CHECK_VIOLATION


def test_raw_insert_of_account_with_requires_party_true_cannot_get_lines_without_party(
    company_a, admin_a, ledger
):
    with company_context(company_a):
        rows = sql(
            "INSERT INTO accounting_account (company_id, code, name, is_active, created_at, "
            "requires_party) VALUES (%s, '419', 'Anticipos', true, now(), true) RETURNING id",
            [company_a.pk],
        )
        account_id = rows[0][0]

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk)
            _line(company_a.pk, entry_id, 1, account_id, "100", "0")
            _line(company_a.pk, entry_id, 2, ledger["701"].pk, "0", "100")

        assert db_rejects(run) == CHECK_VIOLATION


# ------------------------------------------------------------- sanidad


def test_no_line_with_party_exists_on_an_account_that_does_not_require_it(
    company_a, admin_a, ledger, party
):
    """Invariante global tras varios intentos válidos e inválidos."""
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        with pytest.raises(DatabaseError), transaction.atomic():
            entry_id = raw_entry(company_a.pk, admin_a.pk)
            _line(company_a.pk, entry_id, 1, ledger["571"].pk, "1", "0", party.pk)
        bad = (
            JournalEntryLine.objects.filter(
                account__requires_party=False, party__isnull=False
            ).count()
            + JournalEntryLine.objects.filter(
                account__requires_party=True, party__isnull=True
            ).count()
        )
        assert bad == 0
        assert JournalEntry.objects.count() == 1
