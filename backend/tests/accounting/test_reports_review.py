"""Correcciones de la revisión de la función 3a: límite de frecuencia de lectura, aviso de
resultados de años anteriores, foto fija (``last_posting_number``), tiempo máximo
por sentencia, decimales de la moneda base, meses parciales en la centralización,
trazabilidad de reversiones en el mayor y filtros estrictos de ``GET entries/``.

Datos: ``report_data.build_books`` (tabla en su docstring).
"""

import datetime
import json
import re
from decimal import Decimal, Inexact

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import connection

from apps.accounting import reports
from apps.accounting.models import JournalEntry
from apps.core.tenancy import company_context
from config.settings import base
from tests.conftest import company_host

from .helpers import line, post
from .report_data import DATE_FROM, DATE_TO, build_books, make_chart

pytestmark = pytest.mark.django_db

D = Decimal
BASE = "/api/accounting/reports"
PERIOD = {"date_from": DATE_FROM, "date_to": DATE_TO}
Q = "date_from=2026-01-01&date_to=2026-03-31"
URLS = {
    "general-journal": f"{BASE}/general-journal/?{Q}",
    "centralization": f"{BASE}/centralization/?{Q}",
    "ledger": f"{BASE}/ledger/?{Q}&account_code=571",
    "trial-balance": f"{BASE}/trial-balance/?{Q}",
}
HEAVY = {"ledger": 30, "trial-balance": 30, "general-journal": 60, "centralization": 60}


@pytest.fixture
def books(company_a, admin_a):
    return build_books(company_a, admin_a)


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


@pytest.fixture
def api(admin_a, company_a, client_for):
    return _client(client_for, admin_a, company_a)


def _get(api, url, status=200):
    response = api.get(url)
    assert response.status_code == status, response.content
    return response.json()


# ------------------------------------------------------------ 1. límite de frecuencia


def test_default_report_rates_and_timeout():
    assert django_settings.ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE == "30/min"
    assert django_settings.ACCOUNTING_REPORT_THROTTLE_RATE == "60/min"
    assert django_settings.REPORT_STATEMENT_TIMEOUT == "15s"


@pytest.mark.parametrize("value", ["30", "30/minute!", "", "-1/min", "30 /min"])
def test_invalid_report_rate_is_rejected_at_startup(value):
    with pytest.raises(ImproperlyConfigured):
        base.throttle_rate("ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE", value)


@pytest.mark.parametrize("value", ["15", "15 s", "1h", "-1s", "15s; SET x"])
def test_invalid_report_statement_timeout_is_rejected_at_startup(value):
    with pytest.raises(ImproperlyConfigured):
        base.pg_duration("REPORT_STATEMENT_TIMEOUT", value)


@pytest.mark.parametrize("report", list(URLS))
def test_request_over_the_limit_gets_429(api, books, report):
    """Ritmos por defecto: la petición 31 (mayor, balance) o 61 (diario,
    centralización) dentro del minuto da 429."""
    limit = HEAVY[report]
    for _ in range(limit):
        _get(api, URLS[report])
    response = api.get(URLS[report])
    assert response.status_code == 429
    assert "Retry-After" in response


def test_failed_requests_also_count(api):
    """Una lectura no se confirma: el contador se guarda aunque la petición acabe en
    error (aquí, 400 por un parámetro desconocido)."""
    for _ in range(30):
        _get(api, URLS["ledger"] + "&foo=1", status=400)
    assert api.get(URLS["ledger"]).status_code == 429


def test_not_found_requests_also_count(api, books):
    for _ in range(30):
        _get(api, f"{BASE}/ledger/?{Q}&account=999999999", 404)
    assert api.get(URLS["ledger"]).status_code == 429


def test_limits_are_per_scope_user_and_company(
    api, books, company_a, company_b, admin_a, admin_b, client_for, user_with_role
):
    from apps.core.models import Membership, Role

    for _ in range(30):
        _get(api, URLS["ledger"])
    assert api.get(URLS["ledger"]).status_code == 429
    assert api.get(URLS["trial-balance"]).status_code == 429  # mismo ámbito (pesados)
    assert api.get(URLS["general-journal"]).status_code == 200  # otro ámbito
    viewer = _client(client_for, user_with_role(Role.VIEWER), company_a)
    assert viewer.get(URLS["ledger"]).status_code == 200  # otro usuario
    Membership.objects.create(user=admin_a, company=company_b, role=Role.VIEWER)
    with company_context(company_b):
        make_chart(admin_b, [("571", "Caja B")])
    other = _client(client_for, admin_a, company_b)
    assert other.get(URLS["ledger"]).status_code == 200  # otra empresa


def test_report_rate_is_configurable(api, settings):
    settings.ACCOUNTING_REPORT_THROTTLE_RATE = "2/min"
    _get(api, URLS["centralization"])
    _get(api, URLS["general-journal"])
    assert api.get(URLS["centralization"]).status_code == 429


def test_rejected_by_permission_does_not_count(company_a, admin_b, client_for, api):
    stranger = _client(client_for, admin_b, company_a)
    for _ in range(31):
        assert stranger.get(URLS["ledger"]).status_code == 403
    assert not any(key for key in _cache_keys() if f"_{admin_b.pk}:" in key)


def _cache_keys():
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT cache_key FROM {cache._table}")  # noqa: S608
        return [row[0] for row in cursor.fetchall()]


def test_report_views_run_outside_the_request_transaction():
    from apps.accounting import report_views

    for view in (
        report_views.GeneralJournalView,
        report_views.CentralizationView,
        report_views.LedgerView,
        report_views.TrialBalanceView,
    ):
        assert getattr(view.as_view(), "_non_atomic_requests", set()) == {"default"}


def test_errors_leave_the_callers_transaction_usable(api, books, company_a):
    """Fuera de ATOMIC_REQUESTS, el manejador de errores no debe marcar para deshacer
    la transacción que envuelve la vista (en las pruebas, la de la prueba)."""
    _get(api, URLS["ledger"] + "&page=99", status=404)
    _get(api, URLS["ledger"] + "&foo=1", status=400)
    with company_context(company_a):
        assert JournalEntry.objects.count() == 9


# ------------------------------------------------ 2. resultados de años anteriores


def test_trial_balance_warns_about_prior_year_results(books, company_a, admin_a):
    """E1 (2025-12-15) carga 1000 en 6011: sin cierre (función 4), forma parte del saldo
    inicial de 2026. Los importes no cambian."""
    with company_context(company_a):
        report = reports.trial_balance(user=admin_a, **PERIOD)
        mid_year = reports.trial_balance(
            user=admin_a, date_from=datetime.date(2026, 3, 1), date_to=DATE_TO
        )
        same_year = reports.trial_balance(
            user=admin_a, date_from=datetime.date(2025, 12, 1), date_to=DATE_TO
        )
    assert report.prior_year_result_balance == D("1000.00")
    assert report.warning == reports.PRIOR_YEAR_RESULT_WARNING
    assert "función 4" in report.warning
    rows = {r.code: r for r in report.rows}
    assert rows["6011"].amounts.opening_debit == D("1000.00")  # sin cambios
    # date_from en marzo: el corte es el 1 de enero de 2026, no date_from.
    assert mid_year.prior_year_result_balance == D("1000.00")
    assert same_year.prior_year_result_balance == D("0.00") and same_year.warning is None


def test_prior_year_result_ignores_balance_sheet_classes(company_a, admin_a):
    """571/521 (clase 5) con movimientos de 2025 no cuentan; 701 (clase 7) sí."""
    with company_context(company_a):
        acc = make_chart(admin_a, [("521", "Banco"), ("571", "Caja"), ("701", "Ventas")])
        post(
            admin_a,
            [line(acc["571"], debit="300"), line(acc["521"], credit="300")],
            date=datetime.date(2025, 5, 1),
        )
        balance_only = reports.trial_balance(user=admin_a, **PERIOD)
        post(
            admin_a,
            [line(acc["571"], debit="80"), line(acc["701"], credit="80")],
            date=datetime.date(2025, 6, 1),
        )
        with_sales = reports.trial_balance(user=admin_a, **PERIOD)
    assert balance_only.prior_year_result_balance == 0 and balance_only.warning is None
    assert with_sales.prior_year_result_balance == D("-80.00")
    assert with_sales.warning == reports.PRIOR_YEAR_RESULT_WARNING


def test_ledger_prior_year_result_only_for_result_classes(books, company_a, admin_a):
    with company_context(company_a):
        by_code = {
            code: reports.general_ledger(user=admin_a, account_code=code, **PERIOD)
            for code in ("6", "601", "6011", "6012", "571", "701")
        }
    for code in ("6", "601", "6011"):
        assert by_code[code].prior_year_result_balance == D("1000.00"), code
        assert by_code[code].warning == reports.PRIOR_YEAR_RESULT_WARNING
    assert by_code["6012"].prior_year_result_balance == D("0.00")
    assert by_code["6012"].warning is None
    assert by_code["701"].prior_year_result_balance == D("0.00")
    assert by_code["571"].prior_year_result_balance is None and by_code["571"].warning is None
    assert by_code["6011"].opening_balance == D("1000.00")  # sin cambios


def test_api_exposes_prior_year_result_and_warning(books, api):
    balance = _get(api, URLS["trial-balance"])
    assert balance["prior_year_result_balance"] == "1000"
    assert balance["warning"] == reports.PRIOR_YEAR_RESULT_WARNING
    ledger = _get(api, f"{BASE}/ledger/?{Q}&account_code=6")
    assert (ledger["prior_year_result_balance"], ledger["warning"]) == (
        "1000",
        reports.PRIOR_YEAR_RESULT_WARNING,
    )
    cash = _get(api, URLS["ledger"])
    assert cash["prior_year_result_balance"] is None and cash["warning"] is None
    quiet = _get(api, f"{BASE}/trial-balance/?date_from=2025-01-01&date_to=2025-12-31")
    assert quiet["prior_year_result_balance"] == "0" and quiet["warning"] is None


# --------------------------------------------------------------------- 3. foto fija


def test_snapshot_bounds_every_query(books, company_a, admin_a, monkeypatch):
    """Simula un asiento contabilizado justo después de tomar la foto (entre la primera
    consulta y las demás): ninguna consulta del informe lo ve, así que recuento,
    totales, página, saldos y centralización son los de la foto."""
    acc = books["accounts"]
    original_start = reports._start
    posted = []

    def start_then_post(user):
        ctx = original_start(user)
        posted.append(
            post(
                admin_a,
                [line(acc["6011"], debit="7777"), line(acc["571"], credit="7777")],
                date=datetime.date(2026, 2, 15),
            )
        )
        return ctx

    calls = {
        "journal": lambda: reports.general_journal(user=admin_a, page_size=100, **PERIOD),
        "central": lambda: reports.monthly_centralization(user=admin_a, **PERIOD),
        "ledger": lambda: reports.general_ledger(user=admin_a, account_code="6", **PERIOD),
        "balance": lambda: reports.trial_balance(user=admin_a, **PERIOD),
    }
    with company_context(company_a):
        for name, call in calls.items():
            before = call()
            monkeypatch.setattr(reports, "_start", start_then_post)
            during = call()  # contabiliza un asiento después de la foto
            monkeypatch.setattr(reports, "_start", original_start)
            after = call()
            assert during == before, name  # incluida la foto (last_posting_number)
            assert after.snapshot.last_posting_number == before.snapshot.last_posting_number + 1
            assert after != before, name  # sin la foto, el asiento sí se vería
    assert len(posted) == 4


def test_snapshot_of_empty_company(company_a, admin_a):
    with company_context(company_a):
        report = reports.general_journal(user=admin_a)
    assert report.snapshot.last_posting_number == 0


def test_api_returns_snapshot(books, api, company_a):
    with company_context(company_a):
        last = max(JournalEntry.objects.values_list("posting_number", flat=True))
    for url in URLS.values():
        data = _get(api, url)
        # La foto va por el orden global de contabilización; el nombre antiguo es un alias.
        assert data["last_posting_number"] == data["last_registration_number"] == last
        generated = datetime.datetime.fromisoformat(data["generated_at"])
        assert generated.tzinfo is not None


# --------------------------------------------------------- 4. tiempo máximo por sentencia


@pytest.mark.parametrize(
    "report, fn",
    [
        ("general-journal", "general_journal"),
        ("centralization", "monthly_centralization"),
        ("ledger", "general_ledger"),
        ("trial-balance", "trial_balance"),
    ],
)
def test_reports_run_with_the_report_statement_timeout(api, books, monkeypatch, report, fn):
    seen = []
    original = getattr(reports, fn)

    def spy(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            seen.append(cursor.fetchone()[0])
        return original(**kwargs)

    monkeypatch.setattr(reports, fn, spy)
    _get(api, URLS[report])
    assert seen == ["15s"]


def test_report_timeout_gives_503_with_specific_message(api, books, settings, monkeypatch):
    settings.REPORT_STATEMENT_TIMEOUT = "50ms"

    def slow(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_sleep(2)")

    monkeypatch.setattr(reports, "trial_balance", slow)
    response = api.get(URLS["trial-balance"])
    assert response.status_code == 503
    assert response.json() == {
        "detail": "El informe tarda demasiado: reduce el periodo o elige una cuenta más concreta."
    }
    assert response["Retry-After"] == "60"
    # La transacción de quien llama sigue usable y el tiempo vuelve a ser el general.
    with connection.cursor() as cursor:
        cursor.execute("SHOW statement_timeout")
        assert cursor.fetchone()[0] == django_settings.DB_STATEMENT_TIMEOUT
    settings.REPORT_STATEMENT_TIMEOUT = "15s"
    assert api.get(URLS["general-journal"]).status_code == 200


def test_other_endpoints_keep_the_generic_503(api, monkeypatch):
    """El mensaje propio es solo de los informes: GET entries/ con 57014 da el genérico."""
    from django.db import OperationalError

    from apps.accounting import views

    class Canceled(Exception):
        sqlstate = "57014"

    def boom(self):
        try:
            raise Canceled
        except Canceled as exc:
            raise OperationalError("cancelado") from exc

    monkeypatch.setattr(views.JournalEntryViewSet, "get_queryset", boom)
    response = api.get("/api/accounting/entries/")
    assert response.status_code == 503
    assert response.json() == {
        "detail": "El servidor está ocupado. Inténtalo de nuevo en unos segundos."
    }
    assert response["Retry-After"] == "5"


# ------------------------------------------------------------------ 5. decimales


@pytest.mark.parametrize(
    "value, currency, expected",
    [
        ("1000.00", "XAF", "1000"),
        ("0.00", "XAF", "0"),
        ("-0.00", "XAF", "0"),
        ("-0.00", "EUR", "0.00"),
        ("0E-2", "EUR", "0.00"),
        ("-1500.00", "XAF", "-1500"),
        ("49.9", "EUR", "49.90"),
        ("2700000000000000002.97", "USD", "2700000000000000002.97"),
        ("999999999999999999000.00", "XAF", "999999999999999999000"),
    ],
)
def test_format_amount(value, currency, expected):
    assert reports.format_amount(D(value), currency) == expected


def test_format_amount_never_rounds():
    with pytest.raises(Inexact):
        reports.format_amount(D("10.50"), "XAF")


def test_eur_company_amounts_have_two_decimals(company_eur, ledger_eur, admin_a, client_for):
    with company_context(company_eur):
        post(
            admin_a, [line(ledger_eur["601"], debit="49.9"), line(ledger_eur["571"], credit="49.9")]
        )
    api = _client(client_for, admin_a, company_eur)
    data = _get(api, URLS["trial-balance"])
    assert data["currency"] == "EUR"
    assert data["totals"]["period_debit"] == "49.90"
    assert data["totals"]["opening_debit"] == "0.00"


def _numeric_strings(node):
    """Todos los valores de texto con forma de importe (``-?dígitos[.dígitos]``) de un JSON."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _numeric_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _numeric_strings(value)
    elif isinstance(node, str) and re.fullmatch(r"-?\d+(\.\d+)?", node):
        yield node


def test_xaf_company_amounts_have_no_decimals(books, api):
    # Se miran solo los importes: buscar «.00» en el cuerpo entero fallaba a veces
    # por la marca de hora de la respuesta (milisegundos que empiezan por 00).
    body = api.get(URLS["general-journal"]).content.decode()
    assert '"debit":"5000"' in body
    amounts = list(_numeric_strings(json.loads(body)))
    assert amounts
    assert all("." not in amount for amount in amounts), amounts


# --------------------------------------------------------- 7. meses parciales


def test_centralization_marks_partial_months(books, company_a, admin_a):
    with company_context(company_a):
        whole = reports.monthly_centralization(user=admin_a, **PERIOD)
        cut = reports.monthly_centralization(
            user=admin_a, date_from=datetime.date(2026, 1, 15), date_to=datetime.date(2026, 3, 10)
        )
        day = reports.monthly_centralization(
            user=admin_a, date_from=datetime.date(2026, 2, 10), date_to=datetime.date(2026, 2, 10)
        )
        feb_whole = reports.monthly_centralization(
            user=admin_a, date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 2, 28)
        )
    assert [m.partial for m in whole.months] == [False, False, False]
    assert [(m.month, m.partial) for m in cut.months] == [(1, True), (2, False), (3, True)]
    assert [(m.month, m.partial) for m in day.months] == [(2, True)]
    assert [(m.month, m.partial) for m in feb_whole.months] == [(2, False)]


def test_partial_month_with_leap_year():
    period = reports.Period(datetime.date(2024, 2, 1), datetime.date(2024, 2, 29))
    assert not reports._is_partial_month(datetime.date(2024, 2, 1), period)
    period = reports.Period(datetime.date(2024, 2, 1), datetime.date(2024, 2, 28))
    assert reports._is_partial_month(datetime.date(2024, 2, 1), period)


def test_api_centralization_partial(books, api):
    data = _get(api, f"{BASE}/centralization/?date_from=2026-01-15&date_to=2026-03-31")
    assert [(m["month"], m["partial"]) for m in data["months"]] == [
        (1, True),
        (2, False),
        (3, False),
    ]


# ------------------------------------------------------- 8. reversiones en el mayor


def test_ledger_lines_show_the_reversed_entry(books, company_a, admin_a, api):
    e = books["entries"]
    with company_context(company_a):
        report = reports.general_ledger(user=admin_a, account_code="6013", **PERIOD)
        original_number, reversal_number = e["E8"].number, e["E9"].number
    assert [(ln.entry_number, ln.reversal_of_number) for ln in report.lines] == [
        (original_number, None),
        (reversal_number, original_number),
    ]
    data = _get(api, f"{BASE}/ledger/?{Q}&account_code=6013")
    assert [r["reversal_of_number"] for r in data["results"]] == [None, original_number]


# --------------------------------------------------- 9. filtros estrictos de entries


@pytest.mark.parametrize(
    "query, field",
    [
        ("foo=1", "foo"),
        ("date_from=2026-W01-1", "date_from"),
        ("date_to=20260101", "date_to"),
        ("journal=%2B1", "journal"),
        ("journal=1.0", "journal"),
        ("page=%D9%A2", "page"),
        ("date_from=2026-01-01&date_from=2026-02-01", "date_from"),
    ],
)
def test_entries_list_filters_are_strict(api, query, field):
    assert field in _get(api, f"/api/accounting/entries/?{query}", status=400)


def test_entries_list_accepts_valid_filters_and_page(books, api):
    journal = books["journals"]["OD"].pk
    data = _get(
        api,
        f"/api/accounting/entries/?journal={journal}&date_from=2026-01-01&date_to=2026-03-31"
        "&order=registration&page=1",
    )
    assert data["count"] == 5
