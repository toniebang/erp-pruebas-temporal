"""Ejercicios y periodos (función 4a): garantías de Postgres frente a SQL directo con el rol
de la aplicación (migración 0017). Cada intento de saltarse el servicio debe fallar con
el SQLSTATE esperado; los controles positivos muestran que el mismo SQL con datos válidos
se acepta.
"""

import datetime

import pytest

from apps.accounting import services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    FK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    raw_entry,
    raw_line,
    sql,
)

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

d = datetime.date
FY = "accounting_fiscalyear"
PERIOD = "accounting_accountingperiod"


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


@pytest.fixture
def year_2023(ctx_a, admin_a):
    return services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)


def period_of(date):
    return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


def raw_fy(company_id, user_id, start, end):
    return sql(
        f"INSERT INTO {FY} (company_id, start_date, end_date, created_at, created_by_id) "  # noqa: S608
        "VALUES (%s, %s, %s, now(), %s) RETURNING id",
        [company_id, start, end, user_id],
    )[0][0]


def raw_period(company_id, fy_id, start, end, status="open", changed_by=None):
    sql(
        f"INSERT INTO {PERIOD} (company_id, fiscal_year_id, start_date, end_date, status, "  # noqa: S608
        " status_changed_at, status_changed_by_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        [
            company_id,
            fy_id,
            start,
            end,
            status,
            None if changed_by is None else datetime.datetime.now(datetime.UTC),
            changed_by,
        ],
    )


def raw_full_year(company_id, user_id, year, *, first_start=None):
    """Ejercicio completo por SQL directo (año natural o primer ejercicio corto)."""
    start = first_start or d(year, 1, 1)
    fy_id = raw_fy(company_id, user_id, start, d(year, 12, 31))
    for start_date, end_date in services._period_bounds(start, d(year, 12, 31)):
        raw_period(company_id, fy_id, start_date, end_date)
    return fy_id


def set_status(period_id, status, user_id):
    sql(
        f"UPDATE {PERIOD} SET status = %s, status_changed_by_id = %s, "  # noqa: S608
        "status_changed_at = now() WHERE id = %s",
        [status, user_id, period_id],
    )


def raw_balanced_entry(company, admin, ledger, date, **extra):
    entry_id = raw_entry(company.pk, admin.pk, year=date.year, date=date.isoformat(), **extra)
    raw_line(company.pk, entry_id, 1, ledger["601"].pk, debit="100")
    raw_line(company.pk, entry_id, 2, ledger["571"].pk, credit="100")
    return entry_id


# --------------------------------------------------------------------------- asientos


def test_sql_late_operation_requires_first_open_day(ctx_a, company_a, admin_a, year_2023):
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)

    def insert(date):
        return raw_balanced_entry(company_a, admin_a, ctx_a, date, operation_date=d(2023, 1, 12))

    assert db_rejects(lambda: insert(d(2023, 2, 2))) == CHECK_VIOLATION
    assert db_rejects(lambda: insert(d(2023, 3, 1))) == CHECK_VIOLATION
    db_accepts(lambda: insert(d(2023, 2, 1)))


def test_sql_entry_without_fiscal_year_is_rejected(ctx_a, company_a, admin_a):
    state = db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 3, 1)))
    assert state == CHECK_VIOLATION


def test_sql_entry_in_open_period_is_accepted(ctx_a, company_a, admin_a, year_2023):
    db_accepts(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 3, 1)))
    assert JournalEntry.objects.count() == 1


@pytest.mark.parametrize("status", [PeriodStatus.LOCKED, PeriodStatus.CLOSED])
def test_sql_entry_in_locked_or_closed_period_is_rejected(
    ctx_a, company_a, admin_a, year_2023, status
):
    services.change_period_status(period_of(d(2023, 1, 1)), status=status, user=admin_a)
    state = db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 1, 15)))
    assert state == CHECK_VIOLATION
    # El periodo siguiente sigue abierto.
    db_accepts(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 2, 1)))


def test_sql_entry_after_the_last_fiscal_year_is_rejected(ctx_a, company_a, admin_a, year_2023):
    assert (
        db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2024, 1, 1)))
        == CHECK_VIOLATION
    )


def test_sql_reversal_into_a_locked_period_is_rejected(ctx_a, company_a, admin_a, year_2023):
    original = raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 3, 1))
    services.lock_period(period_of(d(2023, 4, 1)), user=admin_a)

    def reversal():
        entry_id = raw_entry(company_a.pk, admin_a.pk, date="2023-04-02", year=2023,
                             reversal_of_id=original)  # fmt: skip
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, credit="100")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, debit="100")

    assert db_rejects(reversal) == CHECK_VIOLATION


def test_sql_entry_cannot_use_a_period_of_another_company(
    ctx_a, company_a, company_b, admin_a, admin_b
):
    """B tiene ejercicio para 2023; A no: un asiento de A no puede apoyarse en él."""
    with company_context(company_b):
        services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)
    assert (
        db_rejects(lambda: raw_balanced_entry(company_a, admin_a, ctx_a, d(2023, 3, 1)))
        == CHECK_VIOLATION
    )


# --------------------------------------------------------------------------- periodos


@pytest.mark.parametrize("target", ["open", "locked", "closed"])
def test_sql_cannot_change_a_closed_period(ctx_a, admin_a, year_2023, target):
    january = services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    assert db_rejects(lambda: set_status(january.pk, target, admin_a.pk)) == CHECK_VIOLATION
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.CLOSED


def test_sql_cannot_touch_the_audit_columns_of_a_closed_period(ctx_a, admin_a, year_2023):
    january = services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    state = db_rejects(
        lambda: sql(
            f"UPDATE {PERIOD} SET status_changed_at = now() - interval '1 day' WHERE id = %s",  # noqa: S608
            [january.pk],
        )
    )
    assert state == CHECK_VIOLATION


def test_sql_status_transitions(ctx_a, admin_a, year_2023):
    january = period_of(d(2023, 1, 1))
    # open -> open: sin cambio de estado.
    assert db_rejects(lambda: set_status(january.pk, "open", admin_a.pk)) == CHECK_VIOLATION
    # Estado desconocido.
    assert db_rejects(lambda: set_status(january.pk, "draft", admin_a.pk)) == CHECK_VIOLATION
    # Sin usuario.
    assert db_rejects(lambda: set_status(january.pk, "locked", None)) == CHECK_VIOLATION
    db_accepts(lambda: set_status(january.pk, "locked", admin_a.pk))
    db_accepts(lambda: set_status(january.pk, "open", admin_a.pk))
    db_accepts(lambda: set_status(january.pk, "closed", admin_a.pk))


def test_sql_status_change_time_is_set_by_the_database(ctx_a, admin_a, year_2023):
    january = period_of(d(2023, 1, 1))
    sql(
        f"UPDATE {PERIOD} SET status = 'locked', status_changed_by_id = %s, "  # noqa: S608
        "status_changed_at = '2000-01-01T00:00:00Z' WHERE id = %s",
        [admin_a.pk, january.pk],
    )
    query = f"SELECT status_changed_at = now() FROM {PERIOD} WHERE id = %s"  # noqa: S608
    assert sql(query, [january.pk]) == [(True,)]


def test_sql_closing_out_of_order_is_rejected(ctx_a, admin_a, year_2023):
    february = period_of(d(2023, 2, 1))
    assert db_rejects(lambda: set_status(february.pk, "closed", admin_a.pk)) == CHECK_VIOLATION
    services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
    db_accepts(lambda: set_status(february.pk, "closed", admin_a.pk))


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("start_date", "'2023-01-02'"),
        ("end_date", "'2023-01-30'"),
        ("fiscal_year_id", "NULL"),
        ("company_id", "NULL"),
        ("id", "id + 1000"),
    ],
)
def test_sql_cannot_change_the_structure_of_a_period(ctx_a, year_2023, column, value):
    january = period_of(d(2023, 1, 1))
    state = db_rejects(
        lambda: sql(f"UPDATE {PERIOD} SET {column} = {value} WHERE id = %s", [january.pk])  # noqa: S608
    )
    assert state == INSUFFICIENT_PRIVILEGE


def test_sql_cannot_delete_or_truncate_periods(ctx_a, year_2023):
    january = period_of(d(2023, 1, 1))
    state = db_rejects(lambda: sql(f"DELETE FROM {PERIOD} WHERE id = %s", [january.pk]))  # noqa: S608
    assert state == INSUFFICIENT_PRIVILEGE
    assert db_rejects(lambda: sql(f"TRUNCATE {PERIOD} CASCADE")) == INSUFFICIENT_PRIVILEGE


def test_period_triggers_reject_delete_and_truncate_for_any_role():
    """Segunda barrera (por si un día se conceden permisos de más): los triggers."""
    rows = dict(
        sql(
            "SELECT tgname, tgenabled FROM pg_trigger "
            "WHERE tgrelid = to_regclass(%s) AND NOT tgisinternal",
            [PERIOD],
        )
    )
    for name in (
        "accounting_period_guard",
        "accounting_period_no_truncate",
        "accounting_period_insert_guard",
    ):
        assert rows.get(name) not in (None, "D"), name


def test_app_role_can_only_update_the_status_columns_of_periods():
    rows = sql(
        "SELECT column_name FROM information_schema.column_privileges "
        "WHERE table_name = %s AND privilege_type = 'UPDATE' AND grantee = current_user",
        [PERIOD],
    )
    assert sorted(r[0] for r in rows) == ["status", "status_changed_at", "status_changed_by_id"]
    (can_delete,) = sql("SELECT has_table_privilege(current_user, %s, 'DELETE')", [PERIOD])[0]
    assert can_delete is False


def test_sql_period_inserts_must_tile_the_year_in_order(ctx_a, company_a, admin_a):
    def fy_with(periods):
        def run():
            fy_id = raw_fy(company_a.pk, admin_a.pk, d(2023, 1, 1), d(2023, 12, 31))
            for args in periods:
                raw_period(company_a.pk, fy_id, *args)

        return run

    full = services._period_bounds(d(2023, 1, 1), d(2023, 12, 31))
    cases = {
        "no-empieza-con-el-ejercicio": [(d(2023, 1, 2), d(2023, 1, 31))],
        "no-mensual": [(d(2023, 1, 1), d(2023, 2, 28))],
        "termina-antes-de-fin-de-mes": [(d(2023, 1, 1), d(2023, 1, 15))],
        "hueco": [full[0], full[2]],
        "solape": [full[0], (d(2023, 1, 31), d(2023, 2, 28))],
        "desordenado": [full[1], full[0]],
        "nace-bloqueado": [(*full[0], "locked", admin_a.pk)],
        "nace-cerrado": [(*full[0], "closed", admin_a.pk)],
        "de-mas": [*full, (d(2024, 1, 1), d(2024, 1, 31))],
        "incompleto": full[:-1],
        "sin-periodos": [],
    }
    for name, periods in cases.items():
        assert db_rejects(fy_with(periods)) == CHECK_VIOLATION, name
    db_accepts(fy_with(full))
    assert FiscalYear.objects.count() == 1
    assert AccountingPeriod.objects.count() == 12


def test_sql_cannot_add_a_period_to_an_existing_year(ctx_a, company_a, year_2023):
    state = db_rejects(
        lambda: raw_period(company_a.pk, year_2023.pk, d(2024, 1, 1), d(2024, 1, 31))
    )
    assert state == CHECK_VIOLATION


def test_sql_period_of_a_fiscal_year_of_another_company_is_rejected(
    ctx_a, company_a, company_b, admin_b
):
    with company_context(company_b):
        other = services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)
    state = db_rejects(lambda: raw_period(company_a.pk, other.pk, d(2023, 1, 1), d(2023, 1, 31)))
    assert state == FK_VIOLATION


# --------------------------------------------------------------------------- ejercicios


def test_sql_first_year_shape(ctx_a, company_a, admin_a):
    def first(start, end):
        return lambda: raw_full_year_custom(company_a.pk, admin_a.pk, start, end)

    for start, end in [
        (d(2023, 3, 1), d(2024, 12, 31)),  # primer semestre: no puede ser largo
        (d(2023, 6, 30), d(2024, 12, 31)),
        (d(2023, 9, 1), d(2025, 12, 31)),  # más de un año de más
        (d(2023, 9, 1), d(2024, 6, 30)),  # no termina el 31-dic
        (d(2023, 1, 1), d(2023, 11, 30)),
    ]:
        assert db_rejects(first(start, end)) == CHECK_VIOLATION, (start, end)
    db_accepts(first(d(2023, 7, 1), d(2024, 12, 31)))
    assert AccountingPeriod.objects.count() == 18


def raw_full_year_custom(company_id, user_id, start, end):
    fy_id = raw_fy(company_id, user_id, start, end)
    for start_date, end_date in services._period_bounds(start, end):
        raw_period(company_id, fy_id, start_date, end_date)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (d(2024, 1, 2), d(2024, 12, 31)),  # hueco
        (d(2025, 1, 1), d(2025, 12, 31)),  # hueco de un año
        (d(2023, 12, 31), d(2024, 12, 31)),  # solape
        (d(2023, 1, 1), d(2023, 12, 31)),  # duplicado
        (d(2022, 1, 1), d(2022, 12, 31)),  # anterior al primero
        (d(2024, 1, 1), d(2025, 12, 31)),  # solo el primero puede ser largo
        (d(2024, 1, 1), d(2024, 6, 30)),  # ni corto
    ],
)
def test_sql_next_year_must_be_contiguous_and_calendar(ctx_a, company_a, admin_a, start, end):
    raw_full_year(company_a.pk, admin_a.pk, 2023)
    state = db_rejects(lambda: raw_full_year_custom(company_a.pk, admin_a.pk, start, end))
    assert state == CHECK_VIOLATION
    db_accepts(lambda: raw_full_year(company_a.pk, admin_a.pk, 2024))


def test_sql_fiscal_year_is_immutable(ctx_a, year_2023):
    for statement in (
        f"UPDATE {FY} SET end_date = '2024-12-31' WHERE id = %s",  # noqa: S608
        f"UPDATE {FY} SET start_date = '2023-01-02' WHERE id = %s",  # noqa: S608
        f"DELETE FROM {FY} WHERE id = %s",  # noqa: S608
    ):
        assert db_rejects(lambda s=statement: sql(s, [year_2023.pk])) == INSUFFICIENT_PRIVILEGE
    assert db_rejects(lambda: sql(f"TRUNCATE {FY} CASCADE")) == INSUFFICIENT_PRIVILEGE


def test_sql_fiscal_year_of_another_company_is_rejected(ctx_a, company_b, admin_a):
    """Con la empresa A activa no se puede insertar un ejercicio de B (RLS y el bloqueo
    de la empresa en el trigger)."""
    state = db_rejects(lambda: raw_fy(company_b.pk, admin_a.pk, d(2023, 1, 1), d(2023, 12, 31)))
    assert state in (FK_VIOLATION, INSUFFICIENT_PRIVILEGE)


def test_fiscal_year_rows_are_invisible_to_other_companies(
    company_a, company_b, admin_a, year_2023
):
    with company_context(company_b):
        assert sql(f"SELECT count(*) FROM {FY}")[0][0] == 0  # noqa: S608
        assert sql(f"SELECT count(*) FROM {PERIOD}")[0][0] == 0  # noqa: S608


# ------------------------------------------------- cierre solo de periodos terminados


def test_period_guard_time_zone_matches_settings():
    import importlib

    from django.conf import settings

    migration = importlib.import_module("apps.accounting.migrations.0017_fiscal_years_periods")
    assert migration.TIME_ZONE == settings.TIME_ZONE == "Africa/Malabo"
    assert (
        f"now() AT TIME ZONE ''{settings.TIME_ZONE}''"
        in sql(
            "SELECT quote_literal(prosrc) FROM pg_proc WHERE proname = 'accounting_period_guard'"
        )[0][0]
    )


def test_sql_cannot_close_the_current_month_or_a_future_period(ctx_a, admin_a):
    from .helpers import malabo_today

    today = malabo_today()
    current = today.replace(day=1)
    services.create_fiscal_year(start_date=current, user=admin_a)
    services.create_fiscal_year(start_date=d(today.year + 1, 1, 1), user=admin_a)
    this_month = period_of(today)
    future = period_of(d(today.year + 1, 1, 1))
    for period in (this_month, future):
        assert db_rejects(lambda p=period: set_status(p.pk, "closed", admin_a.pk)) == (
            CHECK_VIOLATION
        )
        # Tampoco desde bloqueado; bloquear sí se acepta.
        db_accepts(lambda p=period: set_status(p.pk, "locked", admin_a.pk))
        assert db_rejects(lambda p=period: set_status(p.pk, "closed", admin_a.pk)) == (
            CHECK_VIOLATION
        )
    assert period_of(today).status == PeriodStatus.LOCKED
