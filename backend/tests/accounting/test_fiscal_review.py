"""Correcciones de las revisiones de la función 4a.

- Plazo de cierre orientativo (``close_deadline``, ``close_overdue``, filtro ``overdue``;
  POR VERIFICAR, AUDCIF art. 22).
- Actor validado en la base: administrador activo de la empresa (ejercicios y periodos).
- Historial de estados escrito solo por la base (``accounting_period_status_change``).
- Tope de años en la base; primer ejercicio frente a asientos existentes.
- Comando ``create_fiscal_year``.
"""

import datetime
import importlib
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounting import services
from apps.accounting.models import (
    AccountingPeriod,
    FiscalYear,
    PeriodStatus,
    PeriodStatusChange,
    close_deadline,
    close_overdue_cutoff,
)
from apps.accounting.services import AccountingError
from apps.core.models import AuditAction, AuditLog, Company, Membership, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import (
    CHECK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    db_accepts,
    db_rejects,
    malabo_today,
    sql,
)

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

d = datetime.date
BASE = "/api/accounting"
FY = "accounting_fiscalyear"
PERIOD = "accounting_accountingperiod"
HISTORY = "accounting_period_status_change"
MIGRATION = importlib.import_module("apps.accounting.migrations.0017_fiscal_years_periods")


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
        "VALUES (%s, %s, %s, '2000-01-01T00:00:00Z', %s) RETURNING id",
        [company_id, start, end, user_id],
    )[0][0]


def raw_full_year(company_id, user_id, year):
    fy_id = raw_fy(company_id, user_id, d(year, 1, 1), d(year, 12, 31))
    for start, end in services._period_bounds(d(year, 1, 1), d(year, 12, 31)):
        sql(
            f"INSERT INTO {PERIOD} (company_id, fiscal_year_id, start_date, end_date, status) "  # noqa: S608
            "VALUES (%s, %s, %s, %s, 'open')",
            [company_id, fy_id, start, end],
        )
    return fy_id


def set_status(period_id, status, user_id):
    sql(
        f"UPDATE {PERIOD} SET status = %s, status_changed_by_id = %s WHERE id = %s",  # noqa: S608
        [status, user_id, period_id],
    )


# --------------------------------------------------------------------- plazo de cierre


@pytest.mark.parametrize(
    ("end", "deadline"),
    [
        (d(2026, 1, 31), d(2026, 6, 30)),
        (d(2026, 3, 31), d(2026, 6, 30)),
        (d(2026, 4, 30), d(2026, 9, 30)),
        (d(2026, 9, 30), d(2026, 12, 31)),
        (d(2026, 10, 31), d(2027, 3, 31)),
        (d(2026, 12, 31), d(2027, 3, 31)),
        (d(2024, 2, 29), d(2024, 6, 30)),
        (d(2023, 7, 20), d(2023, 12, 31)),  # periodo parcial: cuenta su fin
    ],
)
def test_close_deadline_is_the_end_of_the_following_quarter(end, deadline):
    assert close_deadline(end) == deadline


def test_overdue_cutoff_matches_the_deadline_for_every_day():
    ends = [d(2022, 1, 1) + datetime.timedelta(days=i) for i in range(0, 1500, 5)]
    todays = [d(2022, 1, 1) + datetime.timedelta(days=i) for i in range(0, 1500, 3)]
    for today in todays:
        cutoff = close_overdue_cutoff(today)
        for end in ends:
            assert (close_deadline(end) < today) == (end < cutoff), (end, today)


def test_period_close_deadline_and_overdue(year_2023, admin_a):
    january = period_of(d(2023, 1, 1))
    assert january.close_deadline == d(2023, 6, 30)
    assert january.is_close_overdue(d(2023, 6, 30)) is False
    assert january.is_close_overdue(d(2023, 7, 1)) is True
    closed = services.close_period(january, user=admin_a)
    assert closed.is_close_overdue(d(2023, 7, 1)) is False


def test_nothing_is_closed_automatically(year_2023):
    """Periodos de 2023 con el plazo vencido: siguen abiertos."""
    assert set(AccountingPeriod.objects.values_list("status", flat=True)) == {PeriodStatus.OPEN}


def _api(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


def test_api_exposes_deadline_and_overdue_and_filters(client_for, company_a, admin_a, year_2023):
    today = malabo_today()
    with company_context(company_a):
        services.close_period(period_of(d(2023, 1, 1)), user=admin_a)
        for year in range(2024, today.year + 1):
            services.create_fiscal_year(start_date=d(year, 1, 1), user=admin_a)
        expected_late = {
            p.pk
            for p in AccountingPeriod.objects.all()
            if p.status != PeriodStatus.CLOSED and p.close_deadline < today
        }
        total = AccountingPeriod.objects.count()
        current = period_of(today).pk
    api = _api(client_for, admin_a, company_a)

    data = api.get(f"{BASE}/periods/?page_size=1000").status_code
    assert data == 400  # page_size no es un parámetro de periodos
    rows = []
    page = 1
    while True:
        body = api.get(f"{BASE}/periods/?page={page}").json()
        rows += body["results"]
        if not body["next"]:
            break
        page += 1
    assert len(rows) == total
    by_id = {r["id"]: r for r in rows}
    assert by_id[current]["close_overdue"] is False
    first = next(r for r in rows if r["start_date"] == "2023-01-01")
    assert (first["close_deadline"], first["close_overdue"]) == ("2023-06-30", False)
    feb = next(r for r in rows if r["start_date"] == "2023-02-01")
    assert (feb["close_deadline"], feb["close_overdue"]) == ("2023-06-30", True)
    assert {r["id"] for r in rows if r["close_overdue"]} == expected_late

    def ids(query):
        out, page = set(), 1
        while True:
            body = api.get(f"{BASE}/periods/?{query}&page={page}").json()
            out |= {r["id"] for r in body["results"]}
            if not body["next"]:
                return out
            page += 1

    assert ids("overdue=true") == expected_late
    assert ids("overdue=false") == set(by_id) - expected_late
    for bad in ("1", "yes", "True", ""):
        assert api.get(f"{BASE}/periods/?overdue={bad}").status_code == 400
    detail = api.get(f"{BASE}/periods/{feb['id']}/").json()
    assert (detail["close_deadline"], detail["close_overdue"]) == ("2023-06-30", True)
    nested = api.get(f"{BASE}/fiscal-years/{year_2023.pk}/").json()["periods"][1]
    assert (nested["close_deadline"], nested["close_overdue"]) == ("2023-06-30", True)


# --------------------------------------------------------------------- actor en la base


def test_sql_fiscal_year_requires_an_active_admin(ctx_a, company_a, admin_a, user_with_role):
    accountant = user_with_role(Role.ACCOUNTANT)
    viewer = user_with_role(Role.VIEWER)
    for user in (accountant, viewer):
        assert db_rejects(lambda u=user: raw_full_year(company_a.pk, u.pk, 2023)) == (
            CHECK_VIOLATION
        )
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    assert db_rejects(lambda: raw_full_year(company_a.pk, admin_a.pk, 2023)) == CHECK_VIOLATION
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=True)
    type(admin_a).objects.filter(pk=admin_a.pk).update(is_active=False)
    assert db_rejects(lambda: raw_full_year(company_a.pk, admin_a.pk, 2023)) == CHECK_VIOLATION
    type(admin_a).objects.filter(pk=admin_a.pk).update(is_active=True)
    db_accepts(lambda: raw_full_year(company_a.pk, admin_a.pk, 2023))


def test_sql_fiscal_year_by_the_admin_of_another_company_is_rejected(ctx_a, company_a, admin_b):
    assert db_rejects(lambda: raw_full_year(company_a.pk, admin_b.pk, 2023)) == CHECK_VIOLATION


def test_sql_fiscal_year_in_an_inactive_company_is_rejected(ctx_a, company_a, admin_a):
    Company.objects.filter(pk=company_a.pk).update(is_active=False)
    assert db_rejects(lambda: raw_full_year(company_a.pk, admin_a.pk, 2023)) == CHECK_VIOLATION


def test_sql_fiscal_year_created_at_is_set_by_the_database(ctx_a, company_a, admin_a):
    fy_id = raw_full_year(company_a.pk, admin_a.pk, 2023)
    assert sql(f"SELECT created_at = now() FROM {FY} WHERE id = %s", [fy_id]) == [(True,)]  # noqa: S608


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_sql_status_change_requires_an_active_admin(year_2023, admin_a, user_with_role, role):
    january = period_of(d(2023, 1, 1))
    user = user_with_role(role)
    for status in ("locked", "closed"):
        assert db_rejects(lambda s=status: set_status(january.pk, s, user.pk)) == CHECK_VIOLATION
    assert period_of(d(2023, 1, 1)).status == PeriodStatus.OPEN


def test_sql_status_change_by_admin_of_another_company_or_inactive_admin(
    year_2023, company_a, admin_a, admin_b
):
    january = period_of(d(2023, 1, 1))
    assert db_rejects(lambda: set_status(january.pk, "locked", admin_b.pk)) == CHECK_VIOLATION
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    assert db_rejects(lambda: set_status(january.pk, "locked", admin_a.pk)) == CHECK_VIOLATION
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=True)
    db_accepts(lambda: set_status(january.pk, "locked", admin_a.pk))


# --------------------------------------------------------------------- tope y asientos


def test_db_year_cap_matches_the_service():
    assert MIGRATION.MAX_YEARS_AHEAD == services.MAX_YEARS_AHEAD == 1


def test_sql_first_year_cannot_start_two_years_ahead(ctx_a, company_a, admin_a):
    year = malabo_today().year
    assert db_rejects(lambda: raw_full_year(company_a.pk, admin_a.pk, year + 2)) == (
        CHECK_VIOLATION
    )
    db_accepts(lambda: raw_full_year(company_a.pk, admin_a.pk, year + 1))


class _FakeEntries:
    """Sustituye a JournalEntry en el servicio: un asiento antiguo, como los anteriores a
    la migración 0017 (hoy no se pueden crear asientos sin ejercicio)."""

    def __init__(self, oldest):
        self.oldest = oldest

    @property
    def objects(self):
        return self

    def order_by(self, *_):
        return self

    def values_list(self, *_, **__):
        return self

    def first(self):
        return self.oldest


def test_first_year_must_cover_the_oldest_existing_entry(ctx_a, admin_a, monkeypatch):
    monkeypatch.setattr(services, "JournalEntry", _FakeEntries(d(2023, 3, 10)))
    with pytest.raises(AccountingError, match="como tarde el 2023-03-10"):
        services.create_fiscal_year(start_date=d(2023, 3, 11), user=admin_a)
    assert FiscalYear.objects.count() == 0
    assert services.create_fiscal_year(start_date=d(2023, 3, 10), user=admin_a)


def test_trigger_checks_the_oldest_entry_of_the_company():
    """La regla en la base (probada con datos en test_fiscal_migration.py)."""
    assert "v_oldest" in MIGRATION.FISCAL_YEAR_GUARD
    assert "asiento más antiguo" in MIGRATION.FISCAL_YEAR_GUARD


def test_reverse_migration_locks_the_fiscal_year_table_before_checking():
    guard = MIGRATION.REVERT_GUARD
    assert guard.index("LOCK TABLE accounting_fiscalyear IN SHARE ROW EXCLUSIVE MODE") < (
        guard.index("DO $$")
    )


# --------------------------------------------------------------------- historial


def test_service_changes_leave_database_history(year_2023, admin_a):
    january = period_of(d(2023, 1, 1))
    services.lock_period(january, user=admin_a)
    services.unlock_period(january, user=admin_a)
    services.close_period(january, user=admin_a)
    rows = list(
        PeriodStatusChange.objects.filter(period=january).values_list(
            "old_status", "new_status", "changed_by"
        )
    )
    assert rows == [
        ("open", "locked", admin_a.pk),
        ("locked", "open", admin_a.pk),
        ("open", "closed", admin_a.pk),
    ]
    fresh = period_of(d(2023, 1, 1))
    assert PeriodStatusChange.objects.filter(period=january).last().changed_at == (
        fresh.status_changed_at
    )
    # El AuditLog del servicio se mantiene.
    assert (
        AuditLog.objects.filter(
            object_type="accounting.AccountingPeriod",
            object_id=str(january.pk),
            action=AuditAction.UPDATE,
        ).count()
        == 3
    )


def test_sql_changes_leave_history_too(year_2023, admin_a):
    january = period_of(d(2023, 1, 1))
    set_status(january.pk, "locked", admin_a.pk)
    assert list(PeriodStatusChange.objects.values_list("old_status", "new_status")) == [
        ("open", "locked")
    ]


def test_sql_cannot_write_history_directly(year_2023, company_a, admin_a):
    january = period_of(d(2023, 1, 1))
    set_status(january.pk, "locked", admin_a.pk)

    def forge(old, new):
        return lambda: sql(
            f"INSERT INTO {HISTORY} (company_id, period_id, old_status, new_status, "  # noqa: S608
            "changed_by_id, changed_at) VALUES (%s, %s, %s, %s, %s, now())",
            [company_a.pk, january.pk, old, new, admin_a.pk],
        )

    # Ni siquiera una fila que cuadra con el periodo (duplicaría el historial).
    assert db_rejects(forge("open", "locked")) == CHECK_VIOLATION
    assert db_rejects(forge("locked", "closed")) == CHECK_VIOLATION
    assert PeriodStatusChange.objects.count() == 1


def test_sql_history_is_append_only(year_2023, admin_a):
    january = period_of(d(2023, 1, 1))
    set_status(january.pk, "locked", admin_a.pk)
    row = PeriodStatusChange.objects.get()
    for statement in (
        f"UPDATE {HISTORY} SET new_status = 'closed' WHERE id = %s",  # noqa: S608
        f"UPDATE {HISTORY} SET changed_by_id = changed_by_id WHERE id = %s",  # noqa: S608
        f"DELETE FROM {HISTORY} WHERE id = %s",  # noqa: S608
    ):
        assert db_rejects(lambda s=statement: sql(s, [row.pk])) == INSUFFICIENT_PRIVILEGE
    assert db_rejects(lambda: sql(f"TRUNCATE {HISTORY}")) == INSUFFICIENT_PRIVILEGE  # noqa: S608


def test_history_is_isolated_between_companies(year_2023, admin_a, company_b):
    services.lock_period(period_of(d(2023, 1, 1)), user=admin_a)
    with company_context(company_b):
        assert PeriodStatusChange.objects.count() == 0
        assert sql(f"SELECT count(*) FROM {HISTORY}") == [(0,)]  # noqa: S608


def test_api_period_detail_includes_history(client_for, company_a, admin_a, year_2023):
    january = period_of(d(2023, 1, 1))
    api = _api(client_for, admin_a, company_a)
    response = api.post(f"{BASE}/periods/{january.pk}/lock/", format="json")
    assert [(h["old_status"], h["new_status"]) for h in response.json()["status_history"]] == [
        ("open", "locked")
    ]
    api.post(f"{BASE}/periods/{january.pk}/unlock/", format="json")
    detail = api.get(f"{BASE}/periods/{january.pk}/").json()
    assert [
        (h["old_status"], h["new_status"], h["changed_by_email"]) for h in detail["status_history"]
    ] == [  # fmt: skip
        ("open", "locked", admin_a.email),
        ("locked", "open", admin_a.email),
    ]
    assert set(detail["status_history"][0]) == {
        "old_status",
        "new_status",
        "changed_by_email",
        "changed_at",
    }
    # La lista no lo incluye (respuesta ligera).
    listed = api.get(f"{BASE}/periods/").json()["results"][0]
    assert "status_history" not in listed


def test_api_period_detail_has_no_n_plus_one(
    client_for, company_a, admin_a, year_2023, django_assert_max_num_queries
):
    january = period_of(d(2023, 1, 1))
    for _ in range(5):
        services.lock_period(january, user=admin_a)
        services.unlock_period(january, user=admin_a)
    api = _api(client_for, admin_a, company_a)
    with django_assert_max_num_queries(12):
        detail = api.get(f"{BASE}/periods/{january.pk}/").json()
    assert len(detail["status_history"]) == 10


# --------------------------------------------------------------------- comando


def _command(**kwargs):
    out = StringIO()
    args = [f"--{key.replace('_', '-')}={value}" for key, value in kwargs.items()]
    call_command("create_fiscal_year", *args, stdout=out)
    return out.getvalue()


def test_command_creates_the_first_year_with_audit(company_a, admin_a, monkeypatch):
    from apps.accounting.management.commands import load_chart_template

    monkeypatch.setattr(load_chart_template.getpass, "getuser", lambda: "operador")
    output = _command(
        company=company_a.pk, user="ADMIN.A@example.com", start_date="2023-07-15",
        end_date="2024-12-31",
    )  # fmt: skip
    assert "18 periodos" in output
    with company_context(company_a):
        year = FiscalYear.objects.get()
        assert (year.start_date, year.end_date, year.created_by) == (
            d(2023, 7, 15),
            d(2024, 12, 31),
            admin_a,
        )
        log = AuditLog.objects.get(object_type="accounting.FiscalYear")
    assert (log.user, log.changes["source"], log.changes["os_user"]) == (
        admin_a,
        "command",
        "operador",
    )


def test_command_creates_the_next_years(company_a, admin_a):
    _command(company=company_a.pk, user=admin_a.email, start_date="2023-01-01")
    _command(company=company_a.pk, user=admin_a.email, start_date="2024-01-01")
    with company_context(company_a):
        assert FiscalYear.objects.count() == 2


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"start_date": "2023-02-01", "user": "admin.a@example.com"}, None),
        ({"start_date": "2023-1-1", "user": "admin.a@example.com"}, "Fecha no válida"),
        ({"start_date": "20230101", "user": "admin.a@example.com"}, "Fecha no válida"),
        ({"start_date": "2023-01-01", "user": "nadie@example.com"}, "No existe un usuario"),
    ],
)
def test_command_errors(company_a, admin_a, kwargs, message):
    _command(company=company_a.pk, user=admin_a.email, start_date="2023-01-01")
    with pytest.raises(CommandError, match=message or "debe empezar el 2024-01-01"):
        _command(company=company_a.pk, **kwargs)
    with company_context(company_a):
        assert FiscalYear.objects.count() == 1


def test_command_requires_an_admin(company_a, user_with_role):
    accountant = user_with_role(Role.ACCOUNTANT)
    with pytest.raises(CommandError):
        _command(company=company_a.pk, user=accountant.email, start_date="2023-01-01")
    with company_context(company_a):
        assert FiscalYear.objects.count() == 0


def test_command_unknown_company(admin_a):
    with pytest.raises(CommandError, match="No existe la empresa"):
        _command(company=999999999, user=admin_a.email, start_date="2023-01-01")
