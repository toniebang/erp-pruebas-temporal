"""API de diarios y campos nuevos de los asientos (diario, número, justificante, fechas).

La matriz de permisos por rol de /journals/ está en test_api_permissions.py.
"""

import datetime

import pytest

from apps.accounting import services
from apps.accounting.models import Journal, JournalEntry
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import malabo_today, od_journal, reverse_entry, simple_entry

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"


@pytest.fixture
def api(admin_a, company_a, client_for):
    client = client_for(admin_a)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    return client


@pytest.fixture
def journals_a(company_a, admin_a):
    with company_context(company_a):
        od = od_journal()
        sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    return {"OD": od, "VEN": sales}


def _body(ledger, journal, **extra):
    return {
        "journal": journal.pk,
        "date": "2026-03-02",
        "description": "Venta al contado",
        "document_reference": "FAC-2026-0001",  # no "FV-…": reservado a las facturas (D2)
        "lines": [
            {"account": ledger["571"].pk, "debit": "500"},
            {"account": ledger["701"].pk, "credit": "500"},
        ],
        **extra,
    }


def _count_entries(company):
    with company_context(company):
        return JournalEntry.objects.count()


# --------------------------------------------------------------------------- diarios


def test_list_and_detail_journals(api, journals_a):
    data = api.get(f"{BASE}/journals/").json()
    assert [(j["code"], j["name"], j["is_active"]) for j in data["results"]] == [
        ("OD", "Operaciones diversas", True),
        ("VEN", "Ventas", True),
    ]
    detail = api.get(f"{BASE}/journals/{journals_a['VEN'].pk}/").json()
    assert set(detail) == {"id", "code", "name", "is_active", "created_at"}
    assert detail["code"] == "VEN"


def test_create_journal_returns_201_and_leaves_audit(api, company_a, admin_a):
    response = api.post(f"{BASE}/journals/", {"code": "ban1", "name": "Banco 1"}, format="json")
    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["code"], body["name"], body["is_active"]) == ("BAN1", "Banco 1", True)
    with company_context(company_a):
        log = AuditLog.objects.get(object_type="accounting.Journal", object_id=str(body["id"]))
    assert (log.action, log.user) == (AuditAction.CREATE, admin_a)


@pytest.mark.parametrize(
    "payload",
    [
        {"code": "V", "name": "X"},
        {"code": "1AB", "name": "X"},
        {"code": "VENTAS", "name": "X"},
        {"code": "VEN", "name": ""},
        {"code": "VEN", "name": "x" * 101},
        {"code": "VEN"},
        {"name": "X"},
        {"code": "VEN", "name": "X", "is_active": False},  # campo no admitido
    ],
)
def test_create_journal_rejects_invalid_input(api, company_a, payload):
    assert api.post(f"{BASE}/journals/", payload, format="json").status_code == 400
    with company_context(company_a):
        assert Journal.objects.count() == 1


def test_create_duplicate_journal_gives_readable_400(api, journals_a):
    response = api.post(f"{BASE}/journals/", {"code": "VEN", "name": "Otra"}, format="json")
    assert response.status_code == 400
    assert response.json() == {
        "detail": "Ya existe el diario VEN.",
        "code": "duplicate",
        "field": "code",
    }


def test_rename_journal_keeps_code(api, journals_a):
    url = f"{BASE}/journals/{journals_a['VEN'].pk}/rename/"
    response = api.post(url, {"name": "Ventas nacionales"}, format="json")
    assert response.status_code == 200
    assert (response.json()["code"], response.json()["name"]) == ("VEN", "Ventas nacionales")
    assert api.post(url, {"code": "XX", "name": "Y"}, format="json").status_code == 400


def test_deactivate_and_activate_journal(api, journals_a):
    url = f"{BASE}/journals/{journals_a['VEN'].pk}"
    assert api.post(f"{url}/deactivate/").json()["is_active"] is False
    assert api.post(f"{url}/activate/").json()["is_active"] is True


def test_journal_of_another_company_gives_404(api, company_b, admin_b):
    with company_context(company_b):
        foreign = od_journal()
    assert api.get(f"{BASE}/journals/{foreign.pk}/").status_code == 404
    assert api.post(f"{BASE}/journals/{foreign.pk}/deactivate/").status_code == 404
    with company_context(company_b):
        foreign.refresh_from_db()
    assert foreign.is_active


# ------------------------------------------------------------ asientos con diario


def test_create_entry_response_has_journal_number_and_document(api, ledger_a, journals_a):
    body = _body(ledger_a, journals_a["VEN"], document_date="2026-03-01")
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 201, response.content
    data = response.json()
    assert (data["journal"], data["journal_code"], data["number"]) == (
        journals_a["VEN"].pk,
        "VEN",
        "VEN-2026-000001",
    )
    assert (data["document_reference"], data["document_date"]) == ("FAC-2026-0001", "2026-03-01")
    listed = api.get(f"{BASE}/entries/").json()["results"][0]
    assert {k: listed[k] for k in ("journal_code", "number", "document_reference")} == {
        "journal_code": "VEN",
        "number": "VEN-2026-000001",
        "document_reference": "FAC-2026-0001",
    }


def test_document_reference_is_trimmed(api, ledger_a, journals_a):
    body = _body(ledger_a, journals_a["OD"], document_reference="  REC-1  ")
    assert api.post(f"{BASE}/entries/", body, format="json").json()["document_reference"] == "REC-1"


def test_reversal_keeps_journal_and_has_its_own_document(api, ledger_a, journals_a):
    """Decisión del usuario: la reversión lleva su propio justificante (no hereda)."""
    created = api.post(
        f"{BASE}/entries/",
        _body(ledger_a, journals_a["VEN"], document_date="2026-03-01"),
        format="json",
    ).json()
    response = api.post(
        f"{BASE}/entries/{created['id']}/reverse/",
        {
            "date": "2026-03-05",
            "document_reference": " NC-2026-0003 ",
            "document_date": "2026-03-04",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    data = response.json()
    assert (data["journal_code"], data["number"], data["reversal_of_number"]) == (
        "VEN",
        "VEN-2026-000002",
        "VEN-2026-000001",
    )
    assert (data["document_reference"], data["document_date"]) == ("NC-2026-0003", "2026-03-04")
    assert data["registration_number"] == created["registration_number"] + 1
    original = api.get(f"{BASE}/entries/{created['id']}/").json()
    assert original["reversed_by_number"] == "VEN-2026-000002"


@pytest.mark.parametrize(
    "payload, field",
    [
        ({"date": "2026-03-05"}, "document_reference"),  # sin valor por defecto
        ({"date": "2026-03-05", "document_reference": ""}, "document_reference"),
        ({"date": "2026-03-05", "document_reference": "   "}, "document_reference"),
        ({"date": "2026-03-05", "document_reference": "x" * 101}, "document_reference"),
        ({"date": "2026-03-05", "document_reference": "NC‮1"}, "document_reference"),
        (
            {"date": "2026-03-05", "document_reference": "NC-1", "document_date": "05/03/2026"},
            "document_date",
        ),
        ({"date": "2026-03-05", "document_reference": "NC-1", "journal": 1}, "journal"),
    ],
)
def test_reverse_validates_its_document_and_rejects_journal(
    api, company_a, ledger_a, journals_a, payload, field
):
    created = api.post(f"{BASE}/entries/", _body(ledger_a, journals_a["VEN"]), format="json")
    response = api.post(f"{BASE}/entries/{created.json()['id']}/reverse/", payload, format="json")
    assert response.status_code == 400
    assert field in response.json()
    assert _count_entries(company_a) == 1


def test_reverse_with_future_document_date_gives_400(api, company_a, ledger_a, journals_a):
    with company_context(company_a):
        tomorrow = (malabo_today() + datetime.timedelta(days=1)).isoformat()
    created = api.post(f"{BASE}/entries/", _body(ledger_a, journals_a["VEN"]), format="json")
    response = api.post(
        f"{BASE}/entries/{created.json()['id']}/reverse/",
        {"date": "2026-03-05", "document_reference": "NC-1", "document_date": tomorrow},
        format="json",
    )
    assert response.status_code == 400
    assert "fecha del justificante" in response.json()["detail"]
    assert _count_entries(company_a) == 1


def test_list_entries_filters_by_journal(api, company_a, ledger_a, admin_a, journals_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        ven = simple_entry(admin_a, ledger_a["571"], ledger_a["701"], journal=journals_a["VEN"])
    data = api.get(f"{BASE}/entries/?journal={journals_a['VEN'].pk}").json()
    assert [e["id"] for e in data["results"]] == [ven.pk]
    assert api.get(f"{BASE}/entries/").json()["count"] == 2


@pytest.mark.parametrize("query", ["journal=abc", "journal=0", "journal=-1"])
def test_list_entries_rejects_invalid_journal_filter(api, ledger_a, query):
    assert api.get(f"{BASE}/entries/?{query}").status_code == 400


def test_list_entries_filter_by_foreign_journal_is_empty(
    api, company_a, company_b, ledger_a, admin_a
):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    with company_context(company_b):
        foreign = od_journal().pk
    response = api.get(f"{BASE}/entries/?journal={foreign}")
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_entry_in_inactive_journal_gives_readable_400(api, company_a, ledger_a, journals_a):
    api.post(f"{BASE}/journals/{journals_a['VEN'].pk}/deactivate/")
    response = api.post(f"{BASE}/entries/", _body(ledger_a, journals_a["VEN"]), format="json")
    assert response.status_code == 400
    assert response.json() == {
        "detail": "El diario VEN está desactivado.",
        "code": "inactive_journal",
        "field": "journal",
    }
    assert _count_entries(company_a) == 0


def test_entry_with_journal_of_another_company_does_not_reveal_it(
    api, company_a, company_b, ledger_a, journals_a
):
    """Aislamiento: un diario ajeno da el mismo error que uno inexistente."""
    with company_context(company_b):
        foreign_journal = od_journal()
    foreign = _body(ledger_a, foreign_journal)
    missing = {**_body(ledger_a, journals_a["OD"]), "journal": 999_999}
    r_foreign = api.post(f"{BASE}/entries/", foreign, format="json")
    r_missing = api.post(f"{BASE}/entries/", missing, format="json")
    assert r_foreign.status_code == r_missing.status_code == 400
    assert (
        r_foreign.json()
        == r_missing.json()
        == {"journal": ["El diario no existe."], "error_codes": {"journal": ["invalid"]}}
    )
    assert _count_entries(company_a) == 0
    assert _count_entries(company_b) == 0


def test_entry_dated_after_today_in_malabo_gives_400(api, company_a, ledger_a, journals_a):
    with company_context(company_a):
        tomorrow = (malabo_today() + datetime.timedelta(days=1)).isoformat()
    response = api.post(
        f"{BASE}/entries/", _body(ledger_a, journals_a["OD"], date=tomorrow), format="json"
    )
    assert response.status_code == 400
    assert "no puede ser posterior a hoy" in response.json()["detail"]
    assert _count_entries(company_a) == 0


def test_document_date_after_today_gives_400(api, company_a, ledger_a, journals_a):
    with company_context(company_a):
        tomorrow = (malabo_today() + datetime.timedelta(days=1)).isoformat()
    body = _body(ledger_a, journals_a["OD"], document_date=tomorrow)
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert "fecha del justificante" in response.json()["detail"]


def test_document_date_can_be_null(api, ledger_a, journals_a):
    body = _body(ledger_a, journals_a["OD"], document_date=None)
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 201
    assert response.json()["document_date"] is None


def test_entry_list_with_several_journals_has_no_n_plus_one(
    api, company_a, ledger_a, admin_a, journals_a
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def count():
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(f"{BASE}/entries/").status_code == 200
        return len(ctx.captured_queries)

    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["571"], ledger_a["701"], journal=journals_a["VEN"])
    one = count()
    with company_context(company_a):
        reverse_entry(entry, date=entry.date, user=admin_a)
        third = services.create_journal(code="BAN", name="Banco", user=admin_a)
        for journal in (journals_a["OD"], third, journals_a["VEN"]):
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"], journal=journal)
    assert count() == one
