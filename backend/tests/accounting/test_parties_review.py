"""Correcciones de las revisiones de la función 5:

- D-064: auditoría de terceros sin los valores de los datos de contacto (solo el campo).
- D-065: el lector no recibe email, teléfono, dirección ni notas (lista y detalle).
- ``Idempotency-Key`` en ``POST /api/parties/`` (seguridad M3).
- Límite de lectura en la lista de terceros (seguridad B4).
- Textos que se ven en blanco: servicio y CHECK de la base (tercero y justificante).
- Parámetros de informe estrictos: ``account_code`` y ``code_prefix`` no se recortan.

El trigger de cuentas que falla cerrado (seguridad B2) está en test_parties_migration.py
(necesita el rol dueño).
"""

import json

import pytest

from apps.accounting.models import JournalEntry
from apps.core.models import AuditAction, AuditLog, IdempotencyKey, Role
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from tests.conftest import company_host

from .helpers import CHECK_VIOLATION, db_rejects, raw_entry, sql
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

URL = "/api/parties/"
REPORTS = "/api/accounting/reports"
HEADER = "HTTP_IDEMPOTENCY_KEY"
KEY = "6a1d1f0e-terceros-1"
CONTACT = {
    "email": "compras@cliente.gq",
    "phone": "+240 222 000 111",
    "address": "Calle de Argelia 5, Malabo",
    "notes": "Paga a 60 días",
}
CONTACT_FIELDS = set(CONTACT)


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


@pytest.fixture
def api(client_for, admin_a, company_a):
    return _client(client_for, admin_a, company_a)


@pytest.fixture
def party(company_a, admin_a):
    with company_context(company_a):
        return make_party(admin_a, code="CLI1", tax_id="NIF1", city="Malabo", **CONTACT)


def _logs(company, party):
    with company_context(company):
        return list(
            AuditLog.objects.filter(object_type="parties.Party", object_id=str(party.pk))
            .order_by("id")
            .values_list("action", "changes")
        )


# --------------------------------------------------------------------------- D-064


def test_creation_audit_names_contact_fields_without_values(company_a, party):
    ((action, changes),) = _logs(company_a, party)
    assert action == AuditAction.CREATE
    assert changes["contact_fields_set"] == ["email", "phone", "address", "notes"]
    assert not CONTACT_FIELDS & set(changes)
    assert changes["name"] == "Cliente Uno SA" and changes["tax_id"] == "NIF1"
    assert changes["city"] == "Malabo" and changes["is_active"] is True
    text = json.dumps(changes, ensure_ascii=False)
    assert not any(value in text for value in CONTACT.values())


def test_creation_without_contact_data_lists_none(company_a, admin_a):
    with company_context(company_a):
        bare = make_party(admin_a, "Sin contacto", phone="")
    ((_, changes),) = _logs(company_a, bare)
    assert changes["contact_fields_set"] == []


def test_edit_audit_keeps_values_except_contact_fields(company_a, admin_a, party):
    with company_context(company_a):
        party_services.edit_party(
            party,
            user=admin_a,
            name="Cliente Uno Renombrado",
            tax_id="NIF2",
            email="otro@cliente.gq",
            notes="",
        )
    _, changes = _logs(company_a, party)[-1]
    assert changes == {
        "name": ["Cliente Uno SA", "Cliente Uno Renombrado"],
        "tax_id": ["NIF1", "NIF2"],
        "contact_fields_changed": ["email", "notes"],
    }


def test_edit_of_contact_fields_only_is_still_audited(company_a, admin_a, party):
    with company_context(company_a):
        party_services.edit_party(party, user=admin_a, phone="+240 333")
    action, changes = _logs(company_a, party)[-1]
    assert action == AuditAction.UPDATE
    assert changes == {"contact_fields_changed": ["phone"]}


# --------------------------------------------------------------------------- D-065


@pytest.mark.parametrize(
    ("role", "sees_contact"),
    [(Role.ADMIN, True), (Role.ACCOUNTANT, True), (Role.VIEWER, False)],
)
def test_contact_fields_by_role_in_list_and_detail(
    client_for, company_a, admin_a, user_with_role, party, role, sees_contact
):
    user = admin_a if role == Role.ADMIN else user_with_role(role)
    client = _client(client_for, user, company_a)
    listed = client.get(URL)
    detail = client.get(f"{URL}{party.pk}/")
    assert listed.status_code == detail.status_code == 200
    for data in (listed.data["results"][0], detail.data):
        assert (set(data) >= CONTACT_FIELDS) is sees_contact
        assert not sees_contact or data["email"] == CONTACT["email"]
        if not sees_contact:
            assert not CONTACT_FIELDS & set(data)
        # El resto de la ficha, para todos.
        assert data["name"] == "Cliente Uno SA" and data["tax_id"] == "NIF1"
        assert data["city"] == "Malabo"


def test_viewer_search_does_not_match_contact_fields(client_for, company_a, user_with_role, party):
    client = _client(client_for, user_with_role(Role.VIEWER), company_a)
    assert client.get(URL, {"search": "compras@"}).data["count"] == 0
    assert client.get(URL, {"search": "Cliente Uno"}).data["count"] == 1


def test_accountant_write_responses_include_contact_fields(
    client_for, company_a, user_with_role, party
):
    client = _client(client_for, user_with_role(Role.ACCOUNTANT), company_a)
    created = client.post(
        URL, {"name": "Nuevo", "kind": "company", "email": "a@b.gq"}, format="json"
    )
    assert created.status_code == 201 and created.data["email"] == "a@b.gq"
    edited = client.post(f"{URL}{party.pk}/edit/", {"city": "Bata"}, format="json")
    assert edited.data["phone"] == CONTACT["phone"]


def test_reports_and_entry_lines_expose_no_contact_fields(
    client_for, company_a, admin_a, user_with_role, party
):
    """Mayor y balance auxiliares y líneas de asiento: código, nombre y NIF del tercero,
    nunca datos de contacto (también para el lector)."""
    from .helpers import line, post

    ledger = make_party_ledger(company_a, admin_a)
    with company_context(company_a):
        entry = post(
            admin_a,
            [line(ledger["411"], debit="100", party=party), line(ledger["701"], credit="100")],
        )
    client = _client(client_for, user_with_role(Role.VIEWER), company_a)
    responses = [
        client.get(f"{REPORTS}/party-ledger/", {"party": party.pk, "date_from": "2026-01-01"}),
        client.get(f"{REPORTS}/party-balance/", {"date_from": "2026-01-01"}),
        client.get(f"/api/accounting/entries/{entry.pk}/"),
    ]
    for response in responses:
        assert response.status_code == 200, response.data
        text = json.dumps(response.data, default=str, ensure_ascii=False)
        assert not any(value in text for value in CONTACT.values())


# --------------------------------------------------------------------------- Idempotency


def _counts(company):
    with company_context(company):
        return Party.objects.count(), AuditLog.objects.count(), IdempotencyKey.objects.count()


def test_create_with_same_key_and_body_replays(api, company_a, admin_a):
    body = {"name": "Cliente Idempotente", "kind": "company", "code": "IDEM"}
    first = api.post(URL, body, format="json", **{HEADER: KEY})
    assert first.status_code == 201
    after = _counts(company_a)
    again = api.post(URL, body, format="json", **{HEADER: KEY})
    assert again.status_code == 201
    assert again["Idempotent-Replayed"] == "true"
    assert again.content == first.content
    assert _counts(company_a) == after
    with company_context(company_a):
        assert list(IdempotencyKey.objects.values_list("endpoint", "key")) == [
            ("POST /api/parties/", KEY)
        ]


def test_create_with_same_key_and_other_body_is_422(api, company_a):
    first = api.post(URL, {"name": "Uno", "kind": "company"}, format="json", **{HEADER: KEY})
    assert first.status_code == 201
    before = _counts(company_a)
    response = api.post(URL, {"name": "Dos", "kind": "company"}, format="json", **{HEADER: KEY})
    assert response.status_code == 422
    assert _counts(company_a) == before


def test_create_without_key_is_unchanged_and_failed_create_stores_no_key(api, company_a):
    body = {"name": "Sin clave", "kind": "company"}
    assert api.post(URL, body, format="json").status_code == 201
    assert api.post(URL, body, format="json").status_code == 201
    bad = api.post(URL, {"name": "", "kind": "company"}, format="json", **{HEADER: KEY})
    assert bad.status_code == 400
    with company_context(company_a):
        assert not IdempotencyKey.objects.exists()


def test_invalid_key_is_400(api, company_a):
    response = api.post(
        URL, {"name": "X", "kind": "company"}, format="json", **{HEADER: "con espacio"}
    )
    assert response.status_code == 400
    assert _counts(company_a)[0] == 0


# El 409 (misma clave en curso) depende solo de apps.core.idempotency.run, que esta vista
# usa igual que los asientos: lo cubre test_idempotency_concurrency.py
# (test_second_request_gets_409_after_lock_timeout).


# --------------------------------------------------------------------------- Límite lista


def test_party_list_has_its_own_read_limit(api, settings):
    settings.PARTY_LIST_THROTTLE_RATE = "3/min"
    for _ in range(3):
        assert api.get(URL).status_code == 200
    response = api.get(URL)
    assert response.status_code == 429 and "Retry-After" in response


def test_detail_and_writes_do_not_use_the_list_limit(api, settings, party):
    settings.PARTY_LIST_THROTTLE_RATE = "1/min"
    assert api.get(URL).status_code == 200
    assert api.get(URL).status_code == 429
    assert api.get(f"{URL}{party.pk}/").status_code == 200
    assert api.post(f"{URL}{party.pk}/edit/", {"city": "Bata"}, format="json").status_code == 200


# --------------------------------------------------------------------------- Textos en blanco

FILLERS = ["ㅤ", "⠀", "ᅟ", "ᅠ", "ﾠ", "\U000e0100"]


@pytest.mark.parametrize("filler", FILLERS)
def test_db_rejects_party_name_without_visible_characters(company_a, admin_a, filler):
    with company_context(company_a):
        state = db_rejects(
            lambda: sql(
                "INSERT INTO parties_party (company_id, code, name, trade_name, kind, "
                "is_customer, is_supplier, tax_id, country, legal_form, "
                "trade_register_number, address, city, email, phone, notes, is_active, "
                "created_at, created_by_id) VALUES (%s, '', %s, '', 'company', true, false, "
                "'', 'GQ', '', '', '', '', '', '', '', true, now(), %s)",
                [company_a.pk, f" {filler}​{filler} ", admin_a.pk],
            )
        )
        assert state == CHECK_VIOLATION


@pytest.mark.parametrize("filler", FILLERS)
def test_db_rejects_document_reference_without_visible_characters(
    company_a, admin_a, ledger_a, filler
):
    with company_context(company_a):
        state = db_rejects(
            lambda: raw_entry(company_a.pk, admin_a.pk, document_reference=f"{filler} {filler}")
        )
        assert state == CHECK_VIOLATION
        assert not JournalEntry.objects.exists()


@pytest.mark.parametrize("field", ["description", "document_reference"])
@pytest.mark.parametrize("filler", ["ㅤ", "⠀"])
def test_api_rejects_fillers_in_entry_texts(api, company_a, ledger_a, field, filler):
    from .helpers import DOCUMENT, od_journal

    with company_context(company_a):
        journal = od_journal().pk
    body = {
        "journal": journal,
        "date": "2026-03-02",
        "description": "Compra",
        "document_reference": DOCUMENT,
        "lines": [
            {"account": ledger_a["601"].pk, "debit": "10"},
            {"account": ledger_a["571"].pk, "credit": "10"},
        ],
    }
    body[field] = f"Texto{filler}"
    response = api.post("/api/accounting/entries/", body, format="json")
    assert response.status_code == 400, response.data


# --------------------------------------------------------------------------- Parámetros


@pytest.mark.parametrize("value", ["4 ", " 4", "4\n", "\t4", "4 "])
@pytest.mark.parametrize(
    ("path", "params"),
    [
        (f"{REPORTS}/party-balance/", {}),
        (f"{REPORTS}/party-ledger/", {"party": 1}),
        (f"{REPORTS}/ledger/", {}),
    ],
)
def test_account_code_is_not_trimmed(api, path, params, value):
    response = api.get(path, {**params, "account_code": value})
    assert response.status_code == 400
    assert "account_code" in response.data


@pytest.mark.parametrize("value", ["4 ", " 4", "4\n"])
def test_account_code_prefix_filter_is_not_trimmed(api, value):
    response = api.get("/api/accounting/accounts/", {"code_prefix": value})
    assert response.status_code == 400
    assert "code_prefix" in response.data
