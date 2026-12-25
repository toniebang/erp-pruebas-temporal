"""Función 4a, pruebas adversarias: SQL directo con el rol de la aplicación (erp_app)
contra ejercicios, periodos y asientos. Complementan test_fiscal_database.py sin repetirlo:
desactivar o sustituir triggers, sentencias de varias filas, falsificar quién cambió el
estado, límites de fechas (31-dic / 1-ene, 29-feb, día 31, 30-jun / 1-jul), el primer
ejercicio largo y el aislamiento por RLS.

Los defectos encontrados se marcan ``xfail(strict=True)`` con su gravedad.
"""

import datetime

import pytest
from django.db import DatabaseError

from apps.accounting import services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.core.models import User
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    malabo_today,
    raw_entry,
    raw_line,
    sql,
)

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

d = datetime.date
FY = "accounting_fiscalyear"
PERIOD = "accounting_accountingperiod"
ENTRY = "accounting_journalentry"


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


def period_of(date):
    return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


def raw_fy(company_id, user_id, start, end):
    return sql(
        f"INSERT INTO {FY} (company_id, start_date, end_date, created_at, created_by_id) "  # noqa: S608
        "VALUES (%s, %s, %s, now(), %s) RETURNING id",
        [company_id, start, end, user_id],
    )[0][0]


def raw_periods(company_id, fy_id, start, end):
    for period_start, period_end in services._period_bounds(start, end):
        sql(
            f"INSERT INTO {PERIOD} (company_id, fiscal_year_id, start_date, end_date, status) "  # noqa: S608
            "VALUES (%s, %s, %s, %s, 'open')",
            [company_id, fy_id, period_start, period_end],
        )


def raw_year(company_id, user_id, start, end):
    fy_id = raw_fy(company_id, user_id, start, end)
    raw_periods(company_id, fy_id, start, end)
    return fy_id


def set_status(period_id, status, user_id):
    return sql(
        f"UPDATE {PERIOD} SET status = %s, status_changed_by_id = %s "  # noqa: S608
        "WHERE id = %s RETURNING id",
        [status, user_id, period_id],
    )


def raw_balanced_entry(company, user, ledger, date):
    entry_id = raw_entry(company.pk, user.pk, year=date.year, date=date.isoformat())
    raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
    raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
    return entry_id


# --------------------------------------------------------------- saltarse los triggers


@pytest.mark.parametrize(
    "statement",
    [
        f"ALTER TABLE {PERIOD} DISABLE TRIGGER accounting_period_guard",
        f"ALTER TABLE {PERIOD} DISABLE TRIGGER ALL",
        f"ALTER TABLE {PERIOD} DISABLE TRIGGER USER",
        f"DROP TRIGGER accounting_period_guard ON {PERIOD}",
        f"DROP TRIGGER accounting_period_insert_guard ON {PERIOD}",
        f"ALTER TABLE {FY} DISABLE TRIGGER accounting_fiscal_year_guard",
        f"ALTER TABLE {FY} DISABLE TRIGGER accounting_fiscal_year_tiled",
        f"DROP TRIGGER accounting_fiscal_year_tiled ON {FY}",
        f"ALTER TABLE {ENTRY} DISABLE TRIGGER accounting_entry_fiscal_period",
        f"DROP TRIGGER accounting_entry_fiscal_period ON {ENTRY}",
        "DROP FUNCTION accounting_period_guard() CASCADE",
        "CREATE OR REPLACE FUNCTION accounting_period_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "CREATE OR REPLACE FUNCTION accounting_entry_fiscal_period() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "ALTER FUNCTION accounting_period_guard() OWNER TO CURRENT_USER",
        f"ALTER TABLE {PERIOD} NO FORCE ROW LEVEL SECURITY",
        f"ALTER TABLE {PERIOD} DISABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {FY} DISABLE ROW LEVEL SECURITY",
        f"DROP POLICY {PERIOD}_company_isolation ON {PERIOD}",
        f"ALTER TABLE {PERIOD} DROP CONSTRAINT period_status_valid",
        f"ALTER TABLE {PERIOD} OWNER TO CURRENT_USER",
        "SET session_replication_role = replica",
        "SET LOCAL session_replication_role = replica",
    ],
)
def test_app_role_cannot_disable_replace_or_bypass_the_fiscal_guards(ctx_a, statement):
    """Ni desactivar, ni sustituir, ni saltarse (replica) los triggers y la RLS de la 4a:
    el rol de la aplicación no es dueño. Todos fallan por falta de privilegio."""
    assert db_rejects(lambda: sql(statement)) == INSUFFICIENT_PRIVILEGE


def test_app_role_cannot_grant_itself_more_privileges_on_periods(ctx_a):
    """Un GRANT de quien no es dueño no falla (Postgres solo avisa), pero no concede
    nada: sigue sin DELETE ni UPDATE de las fechas."""
    sql(f"GRANT DELETE, TRUNCATE ON {PERIOD} TO CURRENT_USER")
    sql(f"GRANT UPDATE (start_date, end_date, fiscal_year_id) ON {PERIOD} TO CURRENT_USER")
    sql(f"GRANT UPDATE ON {FY} TO CURRENT_USER")
    (row,) = sql(
        "SELECT has_table_privilege(current_user, %s, 'DELETE'), "
        "has_table_privilege(current_user, %s, 'TRUNCATE'), "
        "has_column_privilege(current_user, %s, 'start_date', 'UPDATE'), "
        "has_table_privilege(current_user, %s, 'UPDATE')",
        [PERIOD, PERIOD, PERIOD, FY],
    )
    assert row == (False, False, False, False)


def test_fiscal_guard_functions_have_a_fixed_search_path_and_are_not_security_definer():
    """Una tabla homónima en otro esquema no puede engañar a los triggers, y no se
    ejecutan con privilegios del dueño."""
    rows = sql(
        "SELECT proname, prosecdef, proconfig FROM pg_proc WHERE proname = ANY(%s)",
        [
            [
                "accounting_fiscal_year_guard",
                "accounting_fiscal_year_tiled",
                "accounting_period_insert_guard",
                "accounting_period_guard",
                "accounting_entry_fiscal_period",
            ]
        ],
    )
    assert len(rows) == 5
    for name, security_definer, config in rows:
        assert security_definer is False, name
        assert config == ["search_path=pg_catalog, public, pg_temp"], name


def test_tiled_check_is_a_deferred_constraint_that_cannot_be_dropped(ctx_a):
    """``SET CONSTRAINTS ... DEFERRED`` solo lo aplaza hasta el final: no lo elimina."""
    (row,) = sql(
        "SELECT tgdeferrable, tginitdeferred, tgenabled FROM pg_trigger "
        "WHERE tgname = 'accounting_fiscal_year_tiled'"
    )
    assert row == (True, True, "O")


# ---------------------------------------------------------- periodos: estado y auditoría


def test_sql_cannot_rewrite_who_locked_a_period_without_a_transition(ctx_a, admin_a, make_user):
    """Falsificar el autor de un bloqueo ya hecho: locked -> locked no es una transición,
    así que no se puede cambiar solo ``status_changed_by`` (ni ``status_changed_at``)."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    march = services.lock_period(period_of(d(2023, 3, 1)), user=admin_a)
    intruder = make_user("intruso@example.com")
    for statement, params in [
        (f"UPDATE {PERIOD} SET status_changed_by_id = %s WHERE id = %s", [intruder.pk]),  # noqa: S608
        (
            f"UPDATE {PERIOD} SET status = 'locked', status_changed_by_id = %s WHERE id = %s",  # noqa: S608
            [intruder.pk],
        ),
        (
            f"UPDATE {PERIOD} SET status_changed_at = now() - interval '1 year' WHERE id = %s",  # noqa: S608
            [],
        ),
    ]:
        assert db_rejects(lambda s=statement, p=params: sql(s, [*p, march.pk])) == CHECK_VIOLATION
    fresh = period_of(d(2023, 3, 1))
    assert (fresh.status_changed_by, fresh.status_changed_at) == (
        admin_a,
        march.status_changed_at,
    )


def test_sql_status_change_by_a_nonexistent_user_is_rejected(ctx_a, admin_a):
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    january = period_of(d(2023, 1, 1))
    missing = (User.objects.order_by("-pk").values_list("pk", flat=True).first() or 0) + 1000
    # La guarda del actor (administrador activo de la empresa) lo rechaza antes que la FK.
    assert db_rejects(lambda: set_status(january.pk, "locked", missing)) == CHECK_VIOLATION


def test_sql_status_change_time_cannot_be_nulled(ctx_a, admin_a):
    """La base fija ``status_changed_at`` = now() aunque se pida NULL o una fecha futura."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    january = period_of(d(2023, 1, 1))
    for value in ("NULL", "'2999-01-01T00:00:00Z'"):
        target = "locked" if value == "NULL" else "open"
        sql(
            f"UPDATE {PERIOD} SET status = %s, status_changed_by_id = %s, "  # noqa: S608
            f"status_changed_at = {value} WHERE id = %s",
            [target, admin_a.pk, january.pk],
        )
        query = f"SELECT status_changed_at = now() FROM {PERIOD} WHERE id = %s"  # noqa: S608
        assert sql(query, [january.pk]) == [(True,)]


@pytest.mark.parametrize("target", ["locked", "open"])
def test_sql_closed_period_cannot_be_reopened_even_with_a_detour(ctx_a, admin_a, target):
    """Reabrir un periodo cerrado en una sola sentencia que lo pasa por varios estados
    (CASE) o con una subconsulta tampoco funciona."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    january = services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    statement = (
        f"UPDATE {PERIOD} SET status = (SELECT %s::varchar), status_changed_by_id = %s "  # noqa: S608
        "WHERE id = %s"
    )
    state = db_rejects(lambda: sql(statement, [target, admin_a.pk, january.pk]))
    assert state == CHECK_VIOLATION
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.CLOSED


def test_sql_bulk_close_never_leaves_an_earlier_period_unclosed(ctx_a, admin_a):
    """Un UPDATE de varias filas no puede saltarse el orden cronológico: cerrar febrero y
    marzo con enero abierto se rechaza entero, aunque las filas se procesen en cualquier
    orden."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    statement = (
        f"UPDATE {PERIOD} SET status = 'closed', status_changed_by_id = %s "  # noqa: S608
        "WHERE start_date IN ('2023-02-01', '2023-03-01')"
    )
    assert db_rejects(lambda: sql(statement, [admin_a.pk])) == CHECK_VIOLATION
    assert not AccountingPeriod.objects.filter(status=PeriodStatus.CLOSED).exists()


def test_sql_bulk_close_of_a_whole_year_keeps_the_chronological_invariant(ctx_a, admin_a):
    """Cerrar los 12 meses en una sola sentencia: según el orden en que Postgres procese
    las filas se acepta o se rechaza, pero nunca queda un periodo cerrado con otro
    anterior sin cerrar."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    statement = (
        f"UPDATE {PERIOD} SET status = 'closed', status_changed_by_id = %s "  # noqa: S608
        "WHERE start_date >= '2023-01-01' AND start_date <= '2023-12-01'"
    )
    try:
        db_accepts(lambda: sql(statement, [admin_a.pk]))
    except DatabaseError as exc:
        assert getattr(exc.__cause__, "sqlstate", None) == CHECK_VIOLATION
    statuses = list(
        AccountingPeriod.objects.order_by("start_date").values_list("status", flat=True)
    )
    first_not_closed = next(
        (i for i, s in enumerate(statuses) if s != PeriodStatus.CLOSED), len(statuses)
    )
    assert all(s != PeriodStatus.CLOSED for s in statuses[first_not_closed:])


def test_sql_close_order_ignores_the_periods_of_other_companies(
    ctx_a, company_a, company_b, admin_a, admin_b
):
    """B tiene periodos anteriores abiertos (2020): no impiden que A cierre los suyos."""
    with company_context(company_b):
        services.create_fiscal_year(start_date=d(2020, 1, 1), user=admin_b)
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    db_accepts(lambda: set_status(period_of(d(2023, 1, 1)).pk, "closed", admin_a.pk))
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.CLOSED


def test_sql_closing_requires_the_period_to_have_ended_but_the_previous_month_can_close(
    ctx_a, admin_a
):
    """Regla nueva en la base: el mes anterior (ya terminado) se cierra por SQL; el
    actual no, aunque el anterior esté cerrado y el actual bloqueado."""
    today = malabo_today()
    current = today.replace(day=1)
    previous = (current - datetime.timedelta(days=1)).replace(day=1)
    services.create_fiscal_year(start_date=previous, user=admin_a)
    if previous.year != today.year:
        services.create_fiscal_year(start_date=d(today.year, 1, 1), user=admin_a)
    db_accepts(lambda: set_status(period_of(previous).pk, "closed", admin_a.pk))
    db_accepts(lambda: set_status(period_of(today).pk, "locked", admin_a.pk))
    assert db_rejects(lambda: set_status(period_of(today).pk, "closed", admin_a.pk)) == (
        CHECK_VIOLATION
    )


def test_the_database_rejects_closing_an_unfinished_period_even_if_the_service_is_fooled(
    ctx_a, admin_a, monkeypatch
):
    """Defensa en profundidad: si el reloj del servicio dijera que el mes actual ya
    terminó, el trigger (con now() de Postgres) sigue rechazando el cierre."""
    today = malabo_today()
    services.create_fiscal_year(start_date=today.replace(day=1), user=admin_a)
    current = period_of(today)
    monkeypatch.setattr(services, "today", lambda: current.end_date + datetime.timedelta(days=1))
    with pytest.raises(DatabaseError) as excinfo:
        services.close_period(current, user=admin_a)
    assert getattr(excinfo.value.__cause__, "sqlstate", None) == CHECK_VIOLATION


# ------------------------------------------------------------- ejercicios por SQL directo


def test_sql_multi_row_insert_cannot_create_a_gap_between_years(ctx_a, company_a, admin_a):
    """Dos ejercicios en un solo INSERT (2023 y 2025): el trigger de la segunda fila ve
    la primera; 2025 no puede pasar por "primer ejercicio"."""

    def run():
        rows = sql(
            f"INSERT INTO {FY} (company_id, start_date, end_date, created_at, created_by_id) "  # noqa: S608
            "VALUES (%s, '2023-01-01', '2023-12-31', now(), %s), "
            "       (%s, '2025-01-01', '2025-12-31', now(), %s) RETURNING id, start_date",
            [company_a.pk, admin_a.pk, company_a.pk, admin_a.pk],
        )
        for fy_id, start in rows:
            raw_periods(company_a.pk, fy_id, start, d(start.year, 12, 31))

    assert db_rejects(run) == CHECK_VIOLATION
    assert FiscalYear.objects.count() == 0


def test_sql_multi_row_insert_of_two_first_years_is_rejected(ctx_a, company_a, admin_a):
    """Dos "primeros ejercicios" solapados en la misma sentencia."""

    def run():
        sql(
            f"INSERT INTO {FY} (company_id, start_date, end_date, created_at, created_by_id) "  # noqa: S608
            "VALUES (%s, '2023-03-01', '2023-12-31', now(), %s), "
            "       (%s, '2023-07-01', '2024-12-31', now(), %s)",
            [company_a.pk, admin_a.pk, company_a.pk, admin_a.pk],
        )

    assert db_rejects(run) in (CHECK_VIOLATION, "23505")


def test_sql_multi_row_period_insert_out_of_order_is_rejected(ctx_a, company_a, admin_a):
    def run():
        fy_id = raw_fy(company_a.pk, admin_a.pk, d(2023, 1, 1), d(2023, 12, 31))
        bounds = services._period_bounds(d(2023, 1, 1), d(2023, 12, 31))
        values = ", ".join(["(%s, %s, %s, %s, 'open')"] * len(bounds))
        params = []
        for start, end in reversed(bounds):
            params += [company_a.pk, fy_id, start, end]
        sql(
            f"INSERT INTO {PERIOD} (company_id, fiscal_year_id, start_date, end_date, status) "  # noqa: S608
            f"VALUES {values}",
            params,
        )

    assert db_rejects(run) == CHECK_VIOLATION


def test_sql_after_a_long_first_year_the_next_starts_two_calendar_years_later(
    ctx_a, company_a, admin_a
):
    raw_year(company_a.pk, admin_a.pk, d(2023, 7, 1), d(2024, 12, 31))
    for start in (d(2024, 1, 1), d(2024, 7, 1), d(2026, 1, 1)):
        state = db_rejects(lambda s=start: raw_year(company_a.pk, admin_a.pk, s, d(s.year, 12, 31)))
        assert state == CHECK_VIOLATION, start
    db_accepts(lambda: raw_year(company_a.pk, admin_a.pk, d(2025, 1, 1), d(2025, 12, 31)))


@pytest.mark.parametrize(
    ("start", "end", "periods"),
    [
        (d(2023, 12, 31), d(2023, 12, 31), 1),  # primer ejercicio de un solo día
        (d(2023, 12, 31), d(2024, 12, 31), 13),  # largo desde el último día del año
        (d(2023, 8, 31), d(2024, 12, 31), 17),  # empieza un día 31
        (d(2023, 1, 31), d(2023, 12, 31), 12),  # 31 de enero: primer periodo de un día
        (d(2023, 6, 30), d(2023, 12, 31), 7),  # 30 de junio: corto
        (d(2023, 7, 1), d(2023, 12, 31), 6),  # 1 de julio: corto (opcional)
        (d(2024, 2, 29), d(2024, 12, 31), 11),
        (d(2023, 7, 1), d(2024, 12, 31), 18),
    ],
)
def test_sql_first_year_boundary_shapes_are_accepted(
    ctx_a, company_a, admin_a, start, end, periods
):
    db_accepts(lambda: raw_year(company_a.pk, admin_a.pk, start, end))
    assert AccountingPeriod.objects.count() == periods


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (d(2023, 6, 30), d(2024, 12, 31)),  # 30-jun no es segundo semestre
        (d(2023, 12, 31), d(2025, 12, 31)),
        (d(2023, 12, 31), d(2024, 1, 31)),
        (d(2024, 2, 29), d(2025, 2, 28)),  # año móvil: no
    ],
)
def test_sql_first_year_boundary_shapes_are_rejected(ctx_a, company_a, admin_a, start, end):
    assert db_rejects(lambda: raw_year(company_a.pk, admin_a.pk, start, end)) == CHECK_VIOLATION


@pytest.mark.parametrize(
    ("year", "february_end", "wrong_end"),
    [(1900, d(1900, 2, 28), d(1900, 3, 1)), (2000, d(2000, 2, 29), d(2000, 2, 28))],
)
def test_sql_february_period_follows_the_gregorian_century_rule(
    ctx_a, company_a, admin_a, year, february_end, wrong_end
):
    """1900 no es bisiesto y 2000 sí: la base exige el fin de febrero correcto."""

    def wrong():
        fy_id = raw_fy(company_a.pk, admin_a.pk, d(year, 1, 1), d(year, 12, 31))
        sql(
            f"INSERT INTO {PERIOD} (company_id, fiscal_year_id, start_date, end_date, status) "  # noqa: S608
            "VALUES (%s, %s, %s, %s, 'open'), (%s, %s, %s, %s, 'open')",
            [company_a.pk, fy_id, d(year, 1, 1), d(year, 1, 31),
             company_a.pk, fy_id, d(year, 2, 1), wrong_end],
        )  # fmt: skip

    assert db_rejects(wrong) == CHECK_VIOLATION
    db_accepts(lambda: raw_year(company_a.pk, admin_a.pk, d(year, 1, 1), d(year, 12, 31)))
    assert period_of(d(year, 2, 1)).end_date == february_end


# Antes DEFECTO BAJA (xfail): MAX_YEARS_AHEAD solo lo aplicaba el servicio. Corregido en
# accounting_fiscal_year_guard (migración 0017).
def test_sql_cannot_create_years_beyond_the_next_one(ctx_a, company_a, admin_a):
    today = malabo_today()
    for year in range(today.year, today.year + 2):
        raw_year(company_a.pk, admin_a.pk, d(year, 1, 1), d(year, 12, 31))
    far = today.year + 2
    state = db_rejects(lambda: raw_year(company_a.pk, admin_a.pk, d(far, 1, 1), d(far, 12, 31)))
    assert state == CHECK_VIOLATION


# ----------------------------------------------------------------- asientos por SQL directo


def test_sql_entry_on_the_day_before_a_mid_month_first_year_is_rejected(ctx_a, company_a, admin_a):
    services.create_fiscal_year(start_date=d(2023, 7, 15), user=admin_a)
    state = db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 7, 14)))
    assert state == CHECK_VIOLATION
    db_accepts(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 7, 15)))


def test_sql_entries_across_31_december_and_1_january(ctx_a, company_a, admin_a):
    """Último día del último ejercicio: sí. Día siguiente: no, hasta crear el ejercicio."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    db_accepts(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 12, 31)))
    state = db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2024, 1, 1)))
    assert state == CHECK_VIOLATION
    services.create_fiscal_year(start_date=d(2024, 1, 1), user=admin_a)
    db_accepts(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2024, 1, 1)))


def test_sql_entry_in_a_locked_period_of_the_second_calendar_year_of_a_long_first_year(
    ctx_a, company_a, admin_a
):
    services.create_fiscal_year(start_date=d(2023, 7, 1), end_date=d(2024, 12, 31), user=admin_a)
    services.lock_period(period_of(d(2024, 2, 1)), user=admin_a)
    state = db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2024, 2, 29)))
    assert state == CHECK_VIOLATION
    db_accepts(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2024, 3, 1)))


def test_sql_entry_inserted_after_locking_in_the_same_transaction_is_rejected(
    ctx_a, company_a, admin_a
):
    """Bloquear y después insertar en la misma transacción: el trigger ve su propio
    UPDATE."""
    services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    march = period_of(d(2023, 3, 1))

    def run():
        set_status(march.pk, "locked", admin_a.pk)
        raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 3, 10))

    assert db_rejects(run) == CHECK_VIOLATION
    assert JournalEntry.objects.count() == 0


def test_sql_fiscal_data_without_active_company_is_invisible_and_rejected(
    company_a, admin_a, ledger_a
):
    """Sin empresa activa la RLS no deja ver periodos ni insertar ejercicios."""
    with company_context(company_a):
        services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)
    assert sql(f"SELECT count(*) FROM {PERIOD}") == [(0,)]  # noqa: S608
    state = db_rejects(
        lambda: sql(
            f"INSERT INTO {FY} (company_id, start_date, end_date, created_at, created_by_id) "  # noqa: S608
            "VALUES (%s, '2024-01-01', '2024-12-31', now(), %s)",
            [company_a.pk, admin_a.pk],
        )
    )
    assert state in (INSUFFICIENT_PRIVILEGE, FK_VIOLATION)


# --------------------------------------------------------------------------- RLS


def test_sql_cannot_see_lock_or_close_the_periods_of_another_company(
    company_a, company_b, admin_a, admin_b
):
    with company_context(company_b):
        services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)
        b_january = period_of(d(2023, 1, 1))
        b_year = FiscalYear.objects.get()
    with company_context(company_a):
        assert sql(f"SELECT id FROM {PERIOD} WHERE id = %s", [b_january.pk]) == []  # noqa: S608
        assert sql(f"SELECT id FROM {PERIOD} WHERE id = %s FOR SHARE", [b_january.pk]) == []  # noqa: S608
        assert sql(f"SELECT id FROM {FY} WHERE id = %s", [b_year.pk]) == []  # noqa: S608
        for status in ("locked", "closed"):
            assert set_status(b_january.pk, status, admin_a.pk) == []
    with company_context(company_b):
        fresh = period_of(d(2023, 1, 1))
        assert (fresh.status, fresh.status_changed_by_id) == (PeriodStatus.OPEN, None)


def test_sql_cannot_insert_a_period_for_another_company_even_into_its_own_year(
    company_a, company_b, admin_a
):
    """Con A activa, un periodo con company_id de B (en un ejercicio de A) lo rechaza la
    RLS o la clave foránea compuesta."""
    with company_context(company_a):

        def run():
            fy_id = raw_fy(company_a.pk, admin_a.pk, d(2023, 1, 1), d(2023, 12, 31))
            sql(
                f"INSERT INTO {PERIOD} (company_id, fiscal_year_id, start_date, end_date, "  # noqa: S608
                "status) VALUES (%s, %s, '2023-01-01', '2023-01-31', 'open')",
                [company_b.pk, fy_id],
            )

        assert db_rejects(run) in (INSUFFICIENT_PRIVILEGE, FK_VIOLATION)
