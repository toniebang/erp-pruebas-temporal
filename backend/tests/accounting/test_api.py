"""API de contabilidad: comportamiento, validación de entrada y aislamiento entre empresas.

El aislamiento se prueba una vez por tipo de acceso (ver por id, listar, revertir, usar
una cuenta ajena, cabecera de otra empresa); la matriz por rol está en
test_api_permissions.py.
"""

import datetime

import pytest

from apps.accounting.models import MAX_ENTRY_LINES, Account, JournalEntry
from apps.core.models import AuditAction, AuditLog, Role
from apps.core.tenancy import company_context, get_current_company_id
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
def entry_a(company_a, ledger_a, admin_a):
    with company_context(company_a):
        return simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="1000")


@pytest.fixture
def entry_b(company_b, ledger_b, admin_b):
    with company_context(company_b):
        return simple_entry(admin_b, ledger_b["601"], ledger_b["571"], amount="7000")


def _header(ledger):
    """Diario (el OD de la empresa del plan) y justificante, obligatorios en el POST."""
    with company_context(ledger["601"].company_id):
        journal_id = od_journal().pk
    return {"journal": journal_id, "document_reference": "FAC-2026-0001"}


def _body(ledger, debit="500", credit="500", **extra):
    return {
        **_header(ledger),
        "date": "2026-03-02",
        "description": "Compra al contado",
        "lines": [
            {"account": ledger["601"].pk, "debit": debit},
            {"account": ledger["571"].pk, "credit": credit},
        ],
        **extra,
    }


def _count_entries(company):
    with company_context(company):
        return JournalEntry.objects.count()


# --------------------------------------------------------------------------- cuentas


def test_list_accounts_is_paginated_and_ordered_by_code(api, ledger_a):
    data = api.get(f"{BASE}/accounts/").json()
    assert data["count"] == 4
    assert [a["code"] for a in data["results"]] == ["521", "571", "601", "701"]


def test_list_accounts_filters_by_code_prefix_and_active(api, company_a, ledger_a, admin_a):
    assert [a["code"] for a in api.get(f"{BASE}/accounts/?code_prefix=5").json()["results"]] == [
        "521",
        "571",
    ]
    api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/deactivate/")
    inactive = api.get(f"{BASE}/accounts/?is_active=false").json()["results"]
    assert [a["code"] for a in inactive] == ["521"]


@pytest.mark.parametrize("query", ["code_prefix=5a", "code_prefix=%20", "is_active=quizas"])
def test_list_accounts_rejects_invalid_filters(api, ledger_a, query):
    assert api.get(f"{BASE}/accounts/?{query}").status_code == 400


def test_create_account_returns_it_with_parent_and_leaves_audit(api, company_a, ledger_a, admin_a):
    response = api.post(f"{BASE}/accounts/", {"code": "5211", "name": "Banco A"}, format="json")
    assert response.status_code == 201
    body = response.json()
    assert body["code"] == "5211"
    assert body["parent_code"] == "521"
    with company_context(company_a):
        log = AuditLog.objects.get(object_type="accounting.Account", object_id=str(body["id"]))
        assert log.user == admin_a
        assert log.action == AuditAction.CREATE


@pytest.mark.parametrize(
    "payload",
    [
        {"code": "60A", "name": "X"},
        {"code": "", "name": "X"},
        {"code": "6" * 21, "name": "X"},
        {"code": "609", "name": ""},
        {"code": "609"},
        {"code": "609", "name": "X", "parent": 1},  # campo no admitido
        {"code": 609, "name": "X", "is_active": False},
    ],
)
def test_create_account_rejects_invalid_input(api, company_a, ledger_a, payload):
    response = api.post(f"{BASE}/accounts/", payload, format="json")
    assert response.status_code == 400
    with company_context(company_a):
        assert Account.objects.count() == 4


def test_create_duplicate_account_gives_readable_400(api, ledger_a):
    response = api.post(f"{BASE}/accounts/", {"code": "601", "name": "Otra"}, format="json")
    assert response.status_code == 400
    assert response.json() == {
        "detail": "Ya existe la cuenta 601.",
        "code": "duplicate",
        "field": "code",
    }


def test_deactivate_account_leaves_audit(api, company_a, ledger_a, admin_a):
    response = api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/deactivate/")
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    with company_context(company_a):
        log = AuditLog.objects.get(
            object_type="accounting.Account",
            object_id=str(ledger_a["521"].pk),
            action=AuditAction.UPDATE,
        )
        assert log.user == admin_a
        assert log.changes == {"is_active": [True, False]}


# --------------------------------------------------------------------------- asientos


def test_create_entry_returns_detail_with_string_amounts(api, company_a, ledger_a, admin_a):
    response = api.post(f"{BASE}/entries/", _body(ledger_a), format="json")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["number"] == "OD-2026-000001"
    assert body["line_count"] == 2
    assert body["created_by_email"] == admin_a.email
    assert [(ln["account_code"], ln["debit"], ln["credit"]) for ln in body["lines"]] == [
        ("601", "500.00", "0.00"),
        ("571", "0.00", "500.00"),
    ]
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="accounting.JournalEntry").count() == 1


def test_create_entry_in_foreign_currency(company_eur, ledger_eur, admin_a, client_for):
    client = client_for(admin_a)
    lines = [
        {
            "account": ledger_eur["601"].pk,
            "debit": "152.45",
            "currency": "XAF",
            "amount_currency": "100000",
            "exchange_rate": "0.00152449",
        },
        {"account": ledger_eur["571"].pk, "credit": "152.45"},
    ]
    response = client.post(
        f"{BASE}/entries/",
        {
            **_header(ledger_eur),
            "date": "2026-03-02",
            "description": "Compra en XAF",
            "lines": lines,
        },
        format="json",
        HTTP_HOST=company_host(company_eur),
    )
    assert response.status_code == 201, response.content
    first = response.json()["lines"][0]
    assert (first["currency"], first["amount_currency"], first["exchange_rate"]) == (
        "XAF",
        "100000.00",
        "0.00152449",
    )


def test_list_entries_filters_by_date_range(api, company_a, ledger_a, admin_a):
    with company_context(company_a):
        for day in (1, 10, 20):
            simple_entry(
                admin_a, ledger_a["601"], ledger_a["571"], date=datetime.date(2026, 3, day)
            )
    data = api.get(f"{BASE}/entries/?date_from=2026-03-05&date_to=2026-03-20").json()
    assert [e["date"] for e in data["results"]] == ["2026-03-10", "2026-03-20"]
    assert data["count"] == 2


@pytest.mark.parametrize(
    "query", ["date_from=2026-13-01", "date_from=ayer", "date_from=2026-03-10&date_to=2026-03-01"]
)
def test_list_entries_rejects_invalid_dates(api, ledger_a, query):
    assert api.get(f"{BASE}/entries/?{query}").status_code == 400


def test_unbalanced_entry_gives_readable_400(api, company_a, ledger_a):
    response = api.post(f"{BASE}/entries/", _body(ledger_a, credit="400"), format="json")
    assert response.status_code == 400
    assert response.json() == {
        "code": "unbalanced_entry",
        "field": "lines",
        "detail": "El asiento no cuadra: Debe 500 y Haber 400.",
    }
    assert _count_entries(company_a) == 0


@pytest.mark.parametrize(
    "amount, message",
    [
        (500.5, "como texto"),
        (500, "como texto"),
        ("1e3", "Importe no válido"),
        ("-500", "Los importes negativos no se admiten"),
        (" 500", "Importe no válido"),
        ("500.001", "Importe no válido"),
        ("NaN", "Importe no válido"),
        ("Infinity", "Importe no válido"),
        ("1" * 19, "Importe no válido"),
        (True, "como texto"),
    ],
)
def test_amounts_must_be_decimal_strings(api, company_a, ledger_a, amount, message):
    body = _body(ledger_a)
    body["lines"][0]["debit"] = amount
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert message in response.json()["lines"]["0"]["debit"][0]
    assert _count_entries(company_a) == 0


def test_float_exchange_rate_is_rejected(company_eur, ledger_eur, admin_a, client_for):
    lines = [
        {
            "account": ledger_eur["601"].pk,
            "debit": "152.45",
            "currency": "XAF",
            "amount_currency": "100000",
            "exchange_rate": 0.00152449,
        },
        {"account": ledger_eur["571"].pk, "credit": "152.45"},
    ]
    response = client_for(admin_a).post(
        f"{BASE}/entries/",
        {**_header(ledger_eur), "date": "2026-03-02", "description": "X", "lines": lines},
        format="json",
        HTTP_HOST=company_host(company_eur),
    )
    assert response.status_code == 400
    assert "exchange_rate" in response.json()["lines"]["0"]


def test_decimals_not_allowed_in_xaf_give_readable_400(api, ledger_a):
    response = api.post(
        f"{BASE}/entries/", _body(ledger_a, debit="500.50", credit="500.50"), format="json"
    )
    assert response.status_code == 400
    assert "decimales en XAF" in response.json()["detail"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.pop("date"),
        lambda b: b.update(date="02/03/2026"),
        lambda b: b.update(description=""),
        lambda b: b.update(lines=[]),
        lambda b: b.update(lines=b["lines"][:1]),
        lambda b: b.update(lines="no es una lista"),
        lambda b: b.update(reversal_of=1),  # campo no admitido
        lambda b: b["lines"][0].update(account="abc"),
        lambda b: b["lines"][0].update(account=999_999),
        lambda b: b["lines"][0].update(currency="GBP"),
        lambda b: b["lines"][0].update(line_no=1),  # campo no admitido
        lambda b: b.pop("journal"),
        lambda b: b.update(journal="OD"),
        lambda b: b.update(journal=999_999),
        lambda b: b.pop("document_reference"),
        lambda b: b.update(document_reference=""),
        lambda b: b.update(document_reference="   "),
        lambda b: b.update(document_reference="x" * 101),
        lambda b: b.update(document_date="02/03/2026"),
    ],
)
def test_entry_rejects_invalid_input(api, company_a, ledger_a, mutate):
    body = _body(ledger_a)
    mutate(body)
    assert api.post(f"{BASE}/entries/", body, format="json").status_code == 400
    assert _count_entries(company_a) == 0


def test_entry_with_more_than_500_lines_is_rejected(api, company_a, ledger_a):
    n = MAX_ENTRY_LINES + 1
    lines = [{"account": ledger_a["601"].pk, "debit": "1"} for _ in range(n - 1)]
    lines.append({"account": ledger_a["571"].pk, "credit": str(n - 1)})
    body = {**_header(ledger_a), "date": "2026-03-02", "description": "Demasiadas", "lines": lines}
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert response.json() == {
        "error_codes": {"lines": ["max_length"]},
        "lines": ["Un asiento admite como máximo 500 líneas."],
    }
    assert _count_entries(company_a) == 0


def test_reverse_entry_requires_a_date(api, company_a, entry_a):
    """Decisión del usuario: la fecha de la reversión es obligatoria (sin "hoy" implícito)."""
    response = api.post(f"{BASE}/entries/{entry_a.pk}/reverse/", {}, format="json")
    assert response.status_code == 400
    assert "date" in response.json()
    assert _count_entries(company_a) == 1


def test_partial_reversal_history_and_pending_amounts(api, entry_a):
    url = f"{BASE}/entries/{entry_a.pk}/"
    body = {
        "date": "2026-03-05",
        "document_reference": "P-1",
        "allocations": [{"line_no": 1, "amount": "200"}, {"line_no": 2, "amount": "200"}],
    }
    first = api.post(url + "reverse/", body, format="json")
    assert first.status_code == 201, first.content
    assert first.json()["is_partial"]
    assert first.json()["lines"][1]["original_line_no"] == 2
    original = api.get(url).json()
    assert original["reversed_by"] is None
    assert original["corrections"][0]["id"] == first.json()["id"]
    assert [item["remaining"] for item in original["lines"]] == ["800.00", "800.00"]
    assert api.post(url + "reverse/", body, format="json").status_code == 400
    body["previous_corrections"] = 1
    assert api.post(url + "reverse/", body, format="json").status_code == 201
    del body["allocations"]
    body["previous_corrections"] = 2
    final = api.post(url + "reverse/", body, format="json")
    assert final.status_code == 201, final.content
    assert final.json()["lines"][0]["debit"] == "-600.00"
    closed = api.get(url).json()
    assert closed["reversed_by"] == final.json()["id"]
    assert len(closed["corrections"]) == 3
    assert [item["remaining"] for item in closed["lines"]] == ["0.00", "0.00"]


def test_reverse_entry_links_both_ways_with_readable_numbers(api, company_a, entry_a):
    response = api.post(
        f"{BASE}/entries/{entry_a.pk}/reverse/",
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["reversal_of"], body["reversal_of_number"]) == (entry_a.pk, "OD-2026-000001")
    assert body["date"] == "2026-03-05"
    # Storno: mismas cuentas y columnas que el original, en negativo (0021).
    assert [(ln["debit"], ln["credit"]) for ln in body["lines"]] == [
        ("-1000.00", "0.00"),
        ("0.00", "-1000.00"),
    ]
    original = api.get(f"{BASE}/entries/{entry_a.pk}/").json()
    assert (original["reversed_by"], original["reversed_by_number"]) == (
        body["id"],
        "OD-2026-000002",
    )
    listed = {e["id"]: e for e in api.get(f"{BASE}/entries/").json()["results"]}
    assert listed[entry_a.pk]["reversed_by_number"] == "OD-2026-000002"
    assert listed[body["id"]]["reversal_of_number"] == "OD-2026-000001"
    assert listed[body["id"]]["reversed_by_number"] is None


def test_reverse_a_reversal_gives_400(api, company_a, entry_a):
    url = f"{BASE}/entries/{entry_a.pk}/reverse/"
    reversal = api.post(
        url, {"date": "2026-03-05", "document_reference": "CORR-1"}, format="json"
    ).json()
    response = api.post(
        f"{BASE}/entries/{reversal['id']}/reverse/",
        {"date": "2026-03-06", "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 400
    assert "ya es una reversión" in response.json()["detail"]
    assert _count_entries(company_a) == 2


def _used_settled_and_deactivated(api, company_a, ledger_a, admin_a):
    """521 se usa (+300), se salda (-300) y se desactiva. Devuelve el primer asiento."""
    with company_context(company_a):
        first = simple_entry(admin_a, ledger_a["521"], ledger_a["571"], amount="300")
        simple_entry(admin_a, ledger_a["571"], ledger_a["521"], amount="300")
    assert api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/deactivate/").status_code == 200
    return first


def test_reversal_that_would_leave_balance_on_deactivated_account_gives_400(
    api, company_a, ledger_a, admin_a
):
    """Decisión del usuario (opción b): no se deja saldo en una cuenta desactivada."""
    first = _used_settled_and_deactivated(api, company_a, ledger_a, admin_a)
    response = api.post(
        f"{BASE}/entries/{first.pk}/reverse/",
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "inactive_account_balance",
        "detail": "La reversión dejaría la cuenta 521 desactivada con saldo -300; "
        "un administrador debe reactivarla antes.",
    }
    assert _count_entries(company_a) == 2


def test_reversal_is_accepted_after_reactivating_the_account(api, company_a, ledger_a, admin_a):
    first = _used_settled_and_deactivated(api, company_a, ledger_a, admin_a)
    assert api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/activate/").status_code == 200
    response = api.post(
        f"{BASE}/entries/{first.pk}/reverse/",
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 201, response.content


def test_reversal_leaving_zero_balance_on_deactivated_account_is_accepted(
    api, company_a, ledger_a, admin_a
):
    """La exención de cuenta activa sigue valiendo si la cuenta queda a cero."""
    body = {
        **_header(ledger_a),
        "date": "2026-03-02",
        "description": "Traspaso dentro de 521",
        "lines": [
            {"account": ledger_a["521"].pk, "debit": "300"},
            {"account": ledger_a["521"].pk, "credit": "300"},
            {"account": ledger_a["601"].pk, "debit": "100"},
            {"account": ledger_a["571"].pk, "credit": "100"},
        ],
    }
    entry = api.post(f"{BASE}/entries/", body, format="json").json()
    assert api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/deactivate/").status_code == 200
    response = api.post(
        f"{BASE}/entries/{entry['id']}/reverse/",
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 201, response.content


def test_reverse_with_future_date_is_rejected(api, company_a, entry_a):
    """Decisión del usuario (2b-2): ninguna fecha posterior a hoy en Malabo, tampoco en
    las reversiones."""
    with company_context(company_a):
        tomorrow = (malabo_today() + datetime.timedelta(days=1)).isoformat()
    response = api.post(
        f"{BASE}/entries/{entry_a.pk}/reverse/",
        {"date": tomorrow, "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 400
    assert "no puede ser posterior a hoy" in response.json()["detail"]
    assert _count_entries(company_a) == 1


def test_reverse_twice_gives_readable_400(api, entry_a):
    url = f"{BASE}/entries/{entry_a.pk}/reverse/"
    assert (
        api.post(
            url, {"date": "2026-03-05", "document_reference": "CORR-1"}, format="json"
        ).status_code
        == 201
    )
    response = api.post(url, {"date": "2026-03-06", "document_reference": "CORR-1"}, format="json")
    assert response.status_code == 400
    assert response.json() == {
        "code": "already_reversed",
        "detail": "El asiento OD-2026-000001 ya está revertido.",
    }


@pytest.mark.parametrize(
    "payload, status",
    [
        ({"date": "2026-02-01", "document_reference": "CORR-1"}, 400),  # anterior al original
        ({"date": "mañana"}, 400),
        ({"lines": []}, 400),  # campo no admitido
    ],
)
def test_reverse_rejects_invalid_input(api, company_a, entry_a, payload, status):
    response = api.post(f"{BASE}/entries/{entry_a.pk}/reverse/", payload, format="json")
    assert response.status_code == status
    assert _count_entries(company_a) == 1


def test_business_error_rolls_back_and_clears_active_company(api, company_a, ledger_a):
    api.post(f"{BASE}/entries/", _body(ledger_a, credit="1"), format="json")
    assert get_current_company_id() is None
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="accounting.JournalEntry").count() == 0


# ------------------------------------------------- aislamiento entre empresas (reducido)


def test_detail_of_another_company_gives_404(api, ledger_b, entry_b):
    """(1) Ver por id una cuenta y un asiento de otra empresa."""
    assert api.get(f"{BASE}/accounts/{ledger_b['601'].pk}/").status_code == 404
    assert api.get(f"{BASE}/entries/{entry_b.pk}/").status_code == 404


def test_lists_do_not_include_another_company(api, ledger_a, entry_a, entry_b):
    """(2) Listar no incluye datos de otra empresa."""
    accounts = api.get(f"{BASE}/accounts/").json()["results"]
    entries = api.get(f"{BASE}/entries/").json()["results"]
    assert {a["id"] for a in accounts} == {a.pk for a in ledger_a.values()}
    assert [e["id"] for e in entries] == [entry_a.pk]


def test_reverse_entry_of_another_company_gives_404(api, company_b, entry_b):
    """(3) Revertir un asiento de otra empresa."""
    response = api.post(f"{BASE}/entries/{entry_b.pk}/reverse/", {}, format="json")
    assert response.status_code == 404
    assert _count_entries(company_b) == 1


def test_entry_with_account_of_another_company_does_not_reveal_it(
    api, company_a, ledger_a, ledger_b
):
    """(4) Una cuenta ajena da el mismo error que una inexistente."""
    foreign, missing = _body(ledger_a), _body(ledger_a)
    foreign["lines"][0]["account"] = ledger_b["601"].pk
    missing["lines"][0]["account"] = 999_999
    r_foreign = api.post(f"{BASE}/entries/", foreign, format="json")
    r_missing = api.post(f"{BASE}/entries/", missing, format="json")
    assert r_foreign.status_code == r_missing.status_code == 400
    assert (
        r_foreign.json()
        == r_missing.json()
        == {
            "lines": {"0": {"account": ["La cuenta no existe."]}},
            "error_codes": {"lines": {"0": {"account": ["invalid"]}}},
        }
    )
    assert _count_entries(company_a) == 0


def test_company_host_without_membership_is_rejected(admin_a, client_for, company_b, ledger_b):
    """(5) Host de una empresa sin membresía: 403, igual que si no existiera. Un Host de
    una empresa inexistente no tiene ningún token válido (401, sin revelar nada)."""
    api = client_for(admin_a)
    foreign = api.get(f"{BASE}/accounts/", HTTP_HOST=company_host(company_b))
    assert foreign.status_code == 403
    assert foreign.json() == {"detail": "No tienes acceso a esta empresa."}
    missing = api.get(f"{BASE}/accounts/", HTTP_HOST="no-existe.erp.test")
    assert missing.status_code == 401


# ----------------------------------------------------------- multimoneda (formato)


def _foreign_body(ledger, **overrides):
    first = {
        "account": ledger["601"].pk,
        "debit": "152.45",
        "currency": "XAF",
        "amount_currency": "100000",
        "exchange_rate": "0.00152449",
        **overrides,
    }
    return {
        **_header(ledger),
        "date": "2026-03-02",
        "description": "Compra en XAF",
        "lines": [first, {"account": ledger["571"].pk, "credit": "152.45"}],
    }


def test_amount_currency_with_decimals_in_xaf_gives_400(
    company_eur, ledger_eur, admin_a, client_for
):
    response = client_for(admin_a).post(
        f"{BASE}/entries/",
        _foreign_body(ledger_eur, amount_currency="100000.50"),
        format="json",
        HTTP_HOST=company_host(company_eur),
    )
    assert response.status_code == 400
    assert "decimales en XAF" in response.json()["detail"]


def test_exchange_rate_with_9_decimals_gives_400(company_eur, ledger_eur, admin_a, client_for):
    response = client_for(admin_a).post(
        f"{BASE}/entries/",
        _foreign_body(ledger_eur, exchange_rate="0.001524491"),
        format="json",
        HTTP_HOST=company_host(company_eur),
    )
    assert response.status_code == 400
    assert "exchange_rate" in response.json()["lines"]["0"]


# ------------------------------------------------------------- cuentas: más acciones


def test_account_shows_whether_it_accepts_entries(api, company_a, ledger_a):
    api.post(f"{BASE}/accounts/", {"code": "5211", "name": "Banco A"}, format="json")
    api.post(f"{BASE}/accounts/{ledger_a['571'].pk}/deactivate/")
    accounts = {a["code"]: a for a in api.get(f"{BASE}/accounts/").json()["results"]}
    assert accounts["521"]["accepts_entries"] is False  # tiene subcuenta
    assert accounts["5211"]["accepts_entries"] is True
    assert accounts["571"]["accepts_entries"] is False  # desactivada
    assert accounts["601"]["accepts_entries"] is True
    detail = api.get(f"{BASE}/accounts/{ledger_a['521'].pk}/").json()
    assert detail["accepts_entries"] is False


def test_activate_account_leaves_audit(api, company_a, ledger_a, admin_a):
    api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/deactivate/")
    response = api.post(f"{BASE}/accounts/{ledger_a['521'].pk}/activate/")
    assert response.status_code == 200
    assert response.json()["is_active"] is True
    assert response.json()["accepts_entries"] is True
    with company_context(company_a):
        log = AuditLog.objects.filter(
            object_type="accounting.Account", object_id=str(ledger_a["521"].pk)
        ).order_by("-id")[0]
        assert log.changes == {"is_active": [False, True]}
        assert log.user == admin_a


def test_deactivate_account_with_balance_gives_readable_400(api, company_a, entry_a, ledger_a):
    response = api.post(f"{BASE}/accounts/{ledger_a['601'].pk}/deactivate/")
    assert response.status_code == 400
    assert response.json() == {
        "code": "outstanding_balance",
        "field": "is_active",
        "detail": "La cuenta 601 tiene saldo (1000): no se puede desactivar hasta saldarla.",
    }
    with company_context(company_a):
        assert Account.objects.get(pk=ledger_a["601"].pk).is_active


def test_deactivate_account_whose_entries_were_reversed(api, company_a, entry_a, ledger_a):
    """Con su asiento revertido, el saldo vuelve a cero y se puede desactivar."""
    api.post(
        f"{BASE}/entries/{entry_a.pk}/reverse/",
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        format="json",
    )
    assert api.post(f"{BASE}/accounts/{ledger_a['601'].pk}/deactivate/").status_code == 200


def test_rename_account(api, company_a, ledger_a):
    response = api.post(
        f"{BASE}/accounts/{ledger_a['521'].pk}/rename/", {"name": "Bancos locales"}, format="json"
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Bancos locales"


@pytest.mark.parametrize("payload", [{}, {"name": ""}, {"name": "X", "code": "9"}])
def test_rename_account_rejects_invalid_input(api, ledger_a, payload):
    url = f"{BASE}/accounts/{ledger_a['521'].pk}/rename/"
    assert api.post(url, payload, format="json").status_code == 400


# ------------------------------------------------------------------ ids fuera de rango


def test_account_id_out_of_bigint_range_gives_400(api, company_a, ledger_a):
    body = _body(ledger_a)
    body["lines"][0]["account"] = 2**63
    response = api.post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert "account" in response.json()["lines"]["0"]


@pytest.mark.parametrize("path", ["accounts/{}/", "entries/{}/", "entries/{}/reverse/"])
def test_url_id_out_of_bigint_range_gives_404(api, path):
    url = f"{BASE}/" + path.format(2**64)
    response = (
        api.post(url, {"date": "2026-03-05", "document_reference": "CORR-1"}, format="json")
        if "reverse" in path
        else (api.get(url))
    )
    assert response.status_code == 404


def test_host_with_out_of_range_numeric_subdomain_gives_401(admin_a, client_for):
    """Antes: X-Company fuera del rango de bigint. Ahora el subdominio es texto: un Host
    con un número enorme no resuelve empresa y ningún token vale en él."""
    host = f"{2**64}.erp.test"
    response = client_for(admin_a).get(f"{BASE}/accounts/", HTTP_HOST=host)
    assert response.status_code == 401


# ------------------------------------------------------------- número de consultas


def test_entry_list_query_count_does_not_grow_with_entries(
    api, company_a, ledger_a, admin_a, django_assert_max_num_queries
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def count():
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(f"{BASE}/entries/").status_code == 200
        return len(ctx.captured_queries)

    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    one = count()
    with company_context(company_a):
        reverse_entry(entry, date=entry.date, user=admin_a)
        for _ in range(4):
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    assert count() == one


def test_account_list_query_count_does_not_grow_with_accounts(api, company_a, ledger_a):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def count():
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(f"{BASE}/accounts/").status_code == 200
        return len(ctx.captured_queries)

    one = count()
    for code in ("5211", "5212", "6011", "6012"):
        api.post(f"{BASE}/accounts/", {"code": code, "name": f"C {code}"}, format="json")
    assert count() == one


def test_entry_reads_are_limited_per_user(
    api, entry_a, client_for, user_with_role, company_a, settings
):
    settings.ENTRY_READ_THROTTLE_RATE = "2/min"
    assert api.get(f"{BASE}/entries/").status_code == 200
    assert api.get(f"{BASE}/entries/{entry_a.pk}/").status_code == 200
    assert api.get(f"{BASE}/entries/", {"search": "a"}).status_code == 429
    # Las cuentas no gastan de este límite, y cada persona tiene el suyo.
    assert api.get(f"{BASE}/accounts/").status_code == 200
    other = client_for(user_with_role(Role.VIEWER), company_a)
    assert other.get(f"{BASE}/entries/").status_code == 200
