"""Función 4a, pruebas adversarias de la API (/api/accounting/fiscal-years/ y /periods/):
entradas inusuales, ids fuera de rango, cambios de estado repetidos (no-op), métodos no
previstos, aislamiento entre empresas en todas las acciones, membresía desactivada y
la repetición idempotente de un asiento después de bloquear su periodo.
Complementan test_fiscal_api.py sin repetirlo.
"""

import datetime

import pytest

from apps.accounting import services
from apps.accounting.models import AccountingPeriod, FiscalYear, JournalEntry, PeriodStatus
from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import DOCUMENT, malabo_today, od_journal

pytestmark = [pytest.mark.django_db, pytest.mark.no_fiscal_years]

BASE = "/api/accounting"
d = datetime.date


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


@pytest.fixture
def year_2023(company_a, admin_a):
    with company_context(company_a):
        return services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_a)


def _period(company, date):
    with company_context(company):
        return AccountingPeriod.objects.get(start_date__lte=date, end_date__gte=date)


def _period_logs(company, period):
    with company_context(company):
        return AuditLog.objects.filter(
            object_type="accounting.AccountingPeriod", object_id=str(period.pk)
        ).count()


# --------------------------------------------------------------------- entradas inusuales


@pytest.mark.parametrize(
    "body",
    [
        {"start_date": "2023-09-01", "end_date": "2023-08-31"},  # fin antes del inicio
        {"start_date": "2023-01-01", "end_date": "2023-01-01"},
        {"start_date": "2023-01-01T00:00:00"},
        {"start_date": "2023-01-01Z"},
        {"start_date": " 2023-01-01"},
        {"start_date": "2023-01-01\n"},
        {"start_date": "２０２３-０１-０１"},  # dígitos de ancho completo
        {"start_date": "2023-02-29"},  # no bisiesto
        {"start_date": "+2023-01-01"},
        {"start_date": "10000-01-01"},
        {"start_date": "2023-01-01", "end_date": "2023-12-31", "end_date ": "x"},
        {"start_date": ["2023-01-01"]},
        {"start_date": {"date": "2023-01-01"}},
        {"start_date": True},
        "2023-01-01",
    ],
)
def test_create_rejects_unusual_inputs_with_400(api, company_a, body):
    response = api.post(f"{BASE}/fiscal-years/", body, format="json")
    assert response.status_code == 400, response.content
    with company_context(company_a):
        assert FiscalYear.objects.count() == 0


def test_create_one_day_first_year_via_api(api):
    response = api.post(
        f"{BASE}/fiscal-years/",
        {"start_date": "2023-12-31", "end_date": "2023-12-31"},
        format="json",
    )
    assert response.status_code == 201, response.content
    periods = response.json()["periods"]
    assert [(p["start_date"], p["end_date"], p["label"]) for p in periods] == [
        ("2023-12-31", "2023-12-31", "2023-12")
    ]


def test_create_with_form_encoded_body_does_not_bypass_validation(api, company_a):
    response = api.post(
        f"{BASE}/fiscal-years/", {"start_date": "2023-01-01", "extra": "1"}, format="multipart"
    )
    assert response.status_code in (400, 415), response.content
    with company_context(company_a):
        assert FiscalYear.objects.count() == 0


def test_create_ignores_company_spoofing_in_body(api, company_a, company_b):
    response = api.post(
        f"{BASE}/fiscal-years/",
        {"start_date": "2023-01-01", "company_id": company_b.pk},
        format="json",
    )
    assert response.status_code == 400
    with company_context(company_b):
        assert FiscalYear.objects.count() == 0


@pytest.mark.parametrize("pk", ["0", "-1", "abc", "99999999999999999999", "1.0", "1e3", "%20", "١"])
@pytest.mark.parametrize("action", ["", "lock/", "unlock/", "close/"])
def test_period_ids_out_of_range_or_malformed_are_404(api, year_2023, pk, action):
    method = api.get if action == "" else api.post
    response = method(f"{BASE}/periods/{pk}/{action}", format="json")
    assert response.status_code == 404, (pk, action, response.status_code)


@pytest.mark.parametrize("pk", ["0", "99999999999999999999", "abc"])
def test_fiscal_year_ids_out_of_range_or_malformed_are_404(api, year_2023, pk):
    assert api.get(f"{BASE}/fiscal-years/{pk}/").status_code == 404


@pytest.mark.parametrize(
    "query", ["?fiscal_year=99999999999999999999", "?fiscal_year=1.0", "?status=", "?page=-1"]
)
def test_period_list_rejects_out_of_range_filters(api, year_2023, query):
    assert api.get(f"{BASE}/periods/{query}").status_code == 400


@pytest.mark.parametrize("action", ["lock", "unlock", "close"])
@pytest.mark.parametrize("method", ["get", "put", "patch", "delete"])
def test_period_actions_only_accept_post(api, company_a, year_2023, action, method):
    january = _period(company_a, d(2023, 1, 1))
    response = getattr(api, method)(f"{BASE}/periods/{january.pk}/{action}/", format="json")
    # Lo que no está en action_roles se deniega (403) o no existe (405).
    assert response.status_code in (403, 405)
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.OPEN


def test_actions_on_the_collection_do_not_exist(api, year_2023):
    for action in ("lock", "unlock", "close"):
        assert api.post(f"{BASE}/periods/{action}/", format="json").status_code in (403, 404, 405)


def test_period_action_with_null_json_body_is_rejected_or_harmless(api, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    response = api.post(
        f"{BASE}/periods/{january.pk}/lock/", data="null", content_type="application/json"
    )
    assert response.status_code in (200, 400)
    expected = PeriodStatus.LOCKED if response.status_code == 200 else PeriodStatus.OPEN
    assert _period(company_a, d(2023, 1, 1)).status == expected


# --------------------------------------------------------------- cambios repetidos (no-op)


def test_repeated_lock_is_200_without_a_second_audit_or_new_timestamp(api, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    url = f"{BASE}/periods/{january.pk}/lock/"
    first = api.post(url, format="json").json()
    second = api.post(url, format="json")
    assert second.status_code == 200
    assert second.json() == first
    assert _period_logs(company_a, january) == 1


def test_unlocking_an_open_period_is_200_and_changes_nothing(api, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    response = api.post(f"{BASE}/periods/{january.pk}/unlock/", format="json")
    assert response.status_code == 200
    assert (response.json()["status"], response.json()["status_changed_at"]) == ("open", None)
    assert _period_logs(company_a, january) == 0


def test_closing_twice_is_200_and_audited_once(api, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    url = f"{BASE}/periods/{january.pk}/close/"
    assert api.post(url, format="json").status_code == 200
    response = api.post(url, format="json")
    assert response.status_code == 200
    assert response.json()["status"] == "closed"
    assert _period_logs(company_a, january) == 1


def test_lock_of_a_closed_period_is_400(api, company_a, year_2023):
    january = _period(company_a, d(2023, 1, 1))
    api.post(f"{BASE}/periods/{january.pk}/close/", format="json")
    response = api.post(f"{BASE}/periods/{january.pk}/lock/", format="json")
    assert response.status_code == 400
    assert "cierre es definitivo" in response.json()["detail"]


def test_closing_a_future_period_created_in_advance_is_400(api, company_a, admin_a):
    today = malabo_today()
    with company_context(company_a):
        services.create_fiscal_year(start_date=d(today.year + 1, 1, 1), user=admin_a)
    january = _period(company_a, d(today.year + 1, 1, 1))
    response = api.post(f"{BASE}/periods/{january.pk}/close/", format="json")
    assert response.status_code == 400
    assert "aún no ha terminado" in response.json()["detail"]


# --------------------------------------------------------------------------- aislamiento


@pytest.fixture
def b_year(company_b, admin_b):
    with company_context(company_b):
        return services.create_fiscal_year(start_date=d(2023, 1, 1), user=admin_b)


@pytest.mark.parametrize("action", ["lock", "unlock", "close"])
def test_actions_on_a_period_of_another_company_are_404(
    api, company_a, company_b, admin_b, b_year, action
):
    b_january = _period(company_b, d(2023, 1, 1))
    if action == "unlock":
        with company_context(company_b):
            services.lock_period(b_january, user=admin_b)
    before = _period(company_b, d(2023, 1, 1)).status
    response = api.post(f"{BASE}/periods/{b_january.pk}/{action}/", format="json")
    assert response.status_code == 404
    assert _period(company_b, d(2023, 1, 1)).status == before
    assert "Empresa B" not in response.content.decode()


def test_admin_of_both_companies_cannot_reach_b_from_host_a(
    company_a, company_b, admin_a, b_year, client_for
):
    """Mismo usuario administrador en A y en B: con el Host de A, los periodos y
    ejercicios de B son 404; con el Host de B, sí los ve."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    b_january = _period(company_b, d(2023, 1, 1))
    as_a = _client(client_for, admin_a, company_a)
    assert as_a.get(f"{BASE}/fiscal-years/{b_year.pk}/").status_code == 404
    assert as_a.get(f"{BASE}/periods/{b_january.pk}/").status_code == 404
    assert as_a.post(f"{BASE}/periods/{b_january.pk}/close/", format="json").status_code == 404
    assert as_a.get(f"{BASE}/periods/").json()["count"] == 0
    as_b = _client(client_for, admin_a, company_b)
    assert as_b.get(f"{BASE}/periods/{b_january.pk}/").status_code == 200


def test_creating_a_year_in_a_does_not_touch_b(api, company_a, company_b, b_year):
    """A crea su primer ejercicio en otra fecha: B conserva el suyo y A no hereda la
    contigüidad de B."""
    response = api.post(f"{BASE}/fiscal-years/", {"start_date": "2021-05-01"}, format="json")
    assert response.status_code == 201, response.content
    with company_context(company_b):
        assert list(FiscalYear.objects.values_list("start_date", flat=True)) == [d(2023, 1, 1)]


def test_host_of_a_company_without_membership_is_403_for_actions(
    company_a, company_b, admin_a, b_year, client_for
):
    b_january = _period(company_b, d(2023, 1, 1))
    as_b = _client(client_for, admin_a, company_b)
    assert as_b.post(f"{BASE}/periods/{b_january.pk}/lock/", format="json").status_code == 403
    response = as_b.post(f"{BASE}/fiscal-years/", {"start_date": "2024-01-01"}, format="json")
    assert response.status_code == 403
    with company_context(company_b):
        assert FiscalYear.objects.count() == 1


# --------------------------------------------------------------------------- roles


def test_inactive_admin_membership_cannot_lock_close_or_create(api, company_a, admin_a, year_2023):
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    january = _period(company_a, d(2023, 1, 1))
    for action in ("lock", "close"):
        response = api.post(f"{BASE}/periods/{january.pk}/{action}/", format="json")
        assert response.status_code == 403
    response = api.post(f"{BASE}/fiscal-years/", {"start_date": "2024-01-01"}, format="json")
    assert response.status_code == 403
    assert api.get(f"{BASE}/periods/").status_code == 403
    assert _period(company_a, d(2023, 1, 1)).status == PeriodStatus.OPEN


def test_anonymous_is_401_on_every_fiscal_endpoint(company_a, year_2023):
    from rest_framework.test import APIClient

    client = APIClient()
    client.credentials(HTTP_HOST=company_host(company_a))
    january = _period(company_a, d(2023, 1, 1))
    for method, url in [
        ("get", f"{BASE}/fiscal-years/"),
        ("post", f"{BASE}/fiscal-years/"),
        ("get", f"{BASE}/periods/{january.pk}/"),
        ("post", f"{BASE}/periods/{january.pk}/lock/"),
        ("post", f"{BASE}/periods/{january.pk}/close/"),
    ]:
        assert getattr(client, method)(url, format="json").status_code == 401, (method, url)


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_non_admin_close_of_an_unfinished_period_is_403_not_400(
    company_a, admin_a, user_with_role, client_for, role
):
    """El permiso se comprueba antes que la regla de negocio: el contador no averigua
    si el periodo ha terminado."""
    today = malabo_today()
    with company_context(company_a):
        services.create_fiscal_year(start_date=today.replace(day=1), user=admin_a)
    current = _period(company_a, today)
    client = _client(client_for, user_with_role(role), company_a)
    assert client.post(f"{BASE}/periods/{current.pk}/close/", format="json").status_code == 403


# --------------------------------------------------------------------------- idempotencia


def _entry_body(ledger, journal, date):
    return {
        "journal": journal,
        "date": date,
        "description": "Compra",
        "document_reference": DOCUMENT,
        "lines": [
            {"account": ledger["601"].pk, "debit": "500"},
            {"account": ledger["571"].pk, "credit": "500"},
        ],
    }


def test_idempotent_replay_after_the_period_was_locked_returns_the_original_201(
    api, company_a, ledger_a, year_2023
):
    """El asiento se creó con el periodo abierto; repetir la misma petición con la misma
    clave tras bloquearlo devuelve la respuesta guardada (201, mismo asiento) sin crear
    nada. Una clave nueva con el mismo cuerpo se rechaza (periodo bloqueado)."""
    with company_context(company_a):
        journal = od_journal().pk
    body = _entry_body(ledger_a, journal, "2023-03-10")
    first = api.post(f"{BASE}/entries/", body, format="json", HTTP_IDEMPOTENCY_KEY="k-4a-1")
    assert first.status_code == 201, first.content
    march = _period(company_a, d(2023, 3, 1))
    assert api.post(f"{BASE}/periods/{march.pk}/lock/", format="json").status_code == 200

    replay = api.post(f"{BASE}/entries/", body, format="json", HTTP_IDEMPOTENCY_KEY="k-4a-1")
    assert replay.status_code == 201
    assert replay["Idempotent-Replayed"] == "true"
    assert replay.json()["id"] == first.json()["id"]

    fresh = api.post(f"{BASE}/entries/", body, format="json", HTTP_IDEMPOTENCY_KEY="k-4a-2")
    assert fresh.status_code == 400
    assert "está bloqueado" in fresh.json()["detail"]
    with company_context(company_a):
        assert JournalEntry.objects.count() == 1


def test_rejected_post_in_a_locked_period_does_not_consume_the_key(
    api, company_a, ledger_a, year_2023
):
    """Un 400 por periodo bloqueado no guarda la clave: tras desbloquear, la misma clave
    crea el asiento."""
    with company_context(company_a):
        journal = od_journal().pk
    march = _period(company_a, d(2023, 3, 1))
    api.post(f"{BASE}/periods/{march.pk}/lock/", format="json")
    body = _entry_body(ledger_a, journal, "2023-03-10")
    rejected = api.post(f"{BASE}/entries/", body, format="json", HTTP_IDEMPOTENCY_KEY="k-4a-3")
    assert rejected.status_code == 400
    api.post(f"{BASE}/periods/{march.pk}/unlock/", format="json")
    created = api.post(f"{BASE}/entries/", body, format="json", HTTP_IDEMPOTENCY_KEY="k-4a-3")
    assert created.status_code == 201, created.content
    assert "Idempotent-Replayed" not in created


def test_idempotent_reversal_replay_after_the_target_period_was_closed(
    api, company_a, ledger_a, year_2023
):
    with company_context(company_a):
        journal = od_journal().pk
    entry = api.post(
        f"{BASE}/entries/", _entry_body(ledger_a, journal, "2023-01-10"), format="json"
    ).json()
    reversal_body = {"date": "2023-01-20", "document_reference": "CORR-1"}
    url = f"{BASE}/entries/{entry['id']}/reverse/"
    first = api.post(url, reversal_body, format="json", HTTP_IDEMPOTENCY_KEY="rev-4a")
    assert first.status_code == 201, first.content
    january = _period(company_a, d(2023, 1, 1))
    assert api.post(f"{BASE}/periods/{january.pk}/close/", format="json").status_code == 200
    replay = api.post(url, reversal_body, format="json", HTTP_IDEMPOTENCY_KEY="rev-4a")
    assert (replay.status_code, replay.json()["id"]) == (201, first.json()["id"])
    assert replay["Idempotent-Replayed"] == "true"
    with company_context(company_a):
        assert JournalEntry.objects.count() == 2


# --------------------------------------------------------------------------- informes


def test_trial_balance_api_is_identical_before_and_after_closing(
    api, company_a, ledger_a, year_2023
):
    with company_context(company_a):
        journal = od_journal().pk
    for date in ("2023-01-05", "2023-02-14", "2023-03-31"):
        assert (
            api.post(
                f"{BASE}/entries/", _entry_body(ledger_a, journal, date), format="json"
            ).status_code
            == 201
        )
    url = f"{BASE}/reports/trial-balance/?date_from=2023-01-01&date_to=2023-12-31"
    before = api.get(url).json()
    for date in (d(2023, 1, 1), d(2023, 2, 1)):
        assert (
            api.post(
                f"{BASE}/periods/{_period(company_a, date).pk}/close/", format="json"
            ).status_code
            == 200
        )
    api.post(f"{BASE}/periods/{_period(company_a, d(2023, 3, 1)).pk}/lock/", format="json")
    assert api.get(url).json() == before
    assert before["totals"]["period_debit"] == "1500"
