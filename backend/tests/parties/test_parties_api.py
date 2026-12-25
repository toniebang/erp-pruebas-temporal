"""API de terceros (``/api/parties/``): permisos por rol, campos y parámetros estrictos,
filtros, búsqueda, paginación, aislamiento entre empresas y ausencia de borrado."""

import pytest
from django.test.utils import CaptureQueriesContext

from apps.core.models import AuditLog, Role
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from tests.conftest import company_host

pytestmark = pytest.mark.django_db

URL = "/api/parties/"


@pytest.fixture
def api_for(client_for, company_a):
    def _api(user, company=company_a):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company),
        )
        return client

    return _api


@pytest.fixture
def api(api_for, admin_a):
    return api_for(admin_a)


def _new(api, name="Cliente Uno SA", **extra):
    body = {"name": name, "kind": "company", "is_customer": True, **extra}
    response = api.post(URL, body, format="json")
    assert response.status_code == 201, response.data
    return response.data


# --------------------------------------------------------------------------- crear


def test_create_returns_full_party(api, admin_a):
    data = _new(api, code="cli1", tax_id="ab 123", country="gq", city="Malabo")
    assert data["code"] == "CLI1" and data["tax_id"] == "AB123" and data["country"] == "GQ"
    assert data["is_active"] is True and data["created_by_email"] == admin_a.email
    assert set(data) == {
        "id",
        "code",
        "name",
        "trade_name",
        "kind",
        "is_customer",
        "is_supplier",
        "tax_id",
        "country",
        "legal_form",
        "trade_register_number",
        "anif_code",  # P27 del contador
        "address",
        "city",
        "email",
        "phone",
        "notes",
        "payment_term_days",  # función 6a
        "supplier_payment_term_days",  # función 6b
        "is_active",
        "created_at",
        "created_by_email",
    }


def test_anif_code_is_separate_from_tax_id_and_editable(api, viewer_a, api_for, company_a):
    # P27 del contador: el código ANIF es distinto del NIF y va en su propio campo.
    data = _new(api, tax_id="N1", anif_code="  ANIF-0042  ")
    assert data["anif_code"] == "ANIF-0042" and data["tax_id"] == "N1"
    pid = data["id"]
    response = api.post(f"{URL}{pid}/edit/", {"anif_code": "ANIF-0043"}, format="json")
    assert response.status_code == 200 and response.data["anif_code"] == "ANIF-0043"
    with company_context(company_a):
        assert Party.objects.get(pk=pid).anif_code == "ANIF-0043"
    assert api_for(viewer_a).get(f"{URL}{pid}/").data["anif_code"] == "ANIF-0043"
    too_long = api.post(f"{URL}{pid}/edit/", {"anif_code": "A" * 51}, format="json")
    assert too_long.status_code == 400
    control = api.post(f"{URL}{pid}/edit/", {"anif_code": "A\nB"}, format="json")
    assert control.status_code == 400


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "company"},  # sin nombre
        {"name": "X"},  # sin tipo
        {"name": "X", "kind": "persona"},
        {"name": "X", "kind": "company", "is_active": False},  # campo no admitido
        {"name": "X", "kind": "company", "company": 2},
        {"name": "X", "kind": "company", "created_by": 1},
        {"name": "X", "kind": "company", "is_customer": "true"},
        {"name": "X", "kind": "company", "is_supplier": 1},
        {"name": "X‮", "kind": "company"},
        {"name": "X", "kind": "company", "tax_id": "N\nIF"},
        {"name": "X", "kind": "company", "country": "XX"},
        {"name": "X", "kind": "company", "email": "malo"},
        {"name": "X", "kind": "company", "code": "Ç1"},
    ],
)
def test_create_rejects_invalid_bodies(api, company_a, body):
    response = api.post(URL, body, format="json")
    assert response.status_code == 400, response.data
    with company_context(company_a):
        assert not Party.objects.exists()


def test_create_duplicate_code_or_tax_id_is_400(api):
    _new(api, code="C1", tax_id="N1")
    response = api.post(URL, {"name": "B", "kind": "company", "code": "c1"}, format="json")
    assert response.status_code == 400
    response = api.post(URL, {"name": "B", "kind": "individual", "tax_id": "n 1"}, format="json")
    assert response.status_code == 400
    assert "NIF" in response.data["detail"]


@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT])
def test_admin_and_accountant_can_write(api_for, member, admin_a, role):
    user = admin_a if role == Role.ADMIN else member(role)
    client = api_for(user)
    data = _new(client)
    pid = data["id"]
    assert client.post(f"{URL}{pid}/edit/", {"city": "Bata"}, format="json").status_code == 200
    assert client.post(f"{URL}{pid}/deactivate/", {}, format="json").data["is_active"] is False
    assert client.post(f"{URL}{pid}/activate/", {}, format="json").data["is_active"] is True


def test_viewer_reads_but_cannot_write(api, api_for, viewer_a):
    pid = _new(api)["id"]
    viewer = api_for(viewer_a)
    assert viewer.get(URL).status_code == 200
    assert viewer.get(f"{URL}{pid}/").status_code == 200
    assert viewer.post(URL, {"name": "X", "kind": "company"}, format="json").status_code == 403
    assert viewer.post(f"{URL}{pid}/edit/", {"city": "B"}, format="json").status_code == 403
    assert viewer.post(f"{URL}{pid}/deactivate/", {}, format="json").status_code == 403
    assert viewer.post(f"{URL}{pid}/activate/", {}, format="json").status_code == 403


def test_no_put_patch_delete_or_options(api):
    pid = _new(api)["id"]
    for method in ("put", "patch", "delete", "options"):
        response = getattr(api, method)(f"{URL}{pid}/", {}, format="json")
        assert response.status_code in (403, 405), (method, response.status_code)
    assert api.delete(URL).status_code in (403, 405)
    with company_context(_company(api)):
        assert Party.objects.filter(pk=pid).exists()


def _company(api):
    from apps.core.models import Company
    from apps.core.subdomains import subdomain_from_host

    return Company.all_objects.get(subdomain=subdomain_from_host(api._credentials["HTTP_HOST"]))


# --------------------------------------------------------------------------- editar


def test_edit_is_partial_and_audited(api):
    pid = _new(api, city="Bata", tax_id="N1")["id"]
    response = api.post(f"{URL}{pid}/edit/", {"tax_id": "n 2"}, format="json")
    assert response.status_code == 200
    assert response.data["tax_id"] == "N2" and response.data["city"] == "Bata"
    with company_context(_company(api)):
        log = AuditLog.objects.filter(object_type="parties.Party", object_id=str(pid)).latest("id")
        assert log.changes == {"tax_id": ["N1", "N2"]}


@pytest.mark.parametrize(
    "body",
    [{}, {"is_active": False}, {"name": ""}, {"kind": "x"}, {"unknown": 1}, {"country": "ZZ"}],
)
def test_edit_rejects_invalid_bodies(api, body):
    pid = _new(api)["id"]
    assert api.post(f"{URL}{pid}/edit/", body, format="json").status_code == 400


def test_activate_and_deactivate_reject_a_body(api):
    pid = _new(api)["id"]
    assert api.post(f"{URL}{pid}/deactivate/", {"x": 1}, format="json").status_code == 400
    assert api.post(f"{URL}{pid}/activate/", {"is_active": True}, format="json").status_code == 400


# --------------------------------------------------------------------------- aislamiento


def test_other_company_party_is_404_everywhere(api, api_for, admin_b, company_b):
    pid = _new(api)["id"]
    other = api_for(admin_b, company_b)
    assert other.get(f"{URL}{pid}/").status_code == 404
    assert other.post(f"{URL}{pid}/edit/", {"city": "X"}, format="json").status_code == 404
    assert other.post(f"{URL}{pid}/deactivate/", {}, format="json").status_code == 404
    assert other.get(URL).data["count"] == 0


def test_user_without_membership_gets_403(api_for, admin_b, company_a):
    assert api_for(admin_b, company_a).get(URL).status_code == 403


# --------------------------------------------------------------------------- listar


def test_list_filters_search_and_order(api):
    a = _new(api, "Beta Clientes", code="B1", tax_id="NIF-001", is_customer=True)
    b = _new(api, "Alfa Proveedores", code="A1", is_customer=False, is_supplier=True)
    c = _new(api, "Gamma", trade_name="Tienda Omega", is_customer=True, is_supplier=True)
    api.post(f"{URL}{c['id']}/deactivate/", {}, format="json")

    def names(query=""):
        response = api.get(f"{URL}{query}")
        assert response.status_code == 200, response.data
        return [p["name"] for p in response.data["results"]]

    assert names() == ["Alfa Proveedores", "Beta Clientes", "Gamma"]
    assert names("?is_customer=true") == ["Beta Clientes", "Gamma"]
    assert names("?is_supplier=true&is_customer=false") == ["Alfa Proveedores"]
    assert names("?is_active=false") == ["Gamma"]
    assert names("?search=clien") == ["Beta Clientes"]
    assert names("?search=omega") == ["Gamma"]
    assert names("?search=a1") == ["Alfa Proveedores"]
    assert names("?search=nif-0 01") == ["Beta Clientes"]  # NIF normalizado
    assert names("?search=%25") == []  # comodines escapados
    assert a["id"] and b["id"]


@pytest.mark.parametrize(
    "query",
    [
        "?is_customer=1",
        "?is_active=yes",
        "?unknown=1",
        "?page=0",
        "?page=1&page=2",
        "?search=a%0Ab",
        "?search=" + "x" * 101,
    ],
)
def test_list_rejects_invalid_params(api, query):
    assert api.get(f"{URL}{query}").status_code == 400


def test_detail_rejects_query_params(api):
    pid = _new(api)["id"]
    assert api.get(f"{URL}{pid}/?x=1").status_code == 400


def test_list_is_paginated_without_n_plus_1(api, admin_a):
    from django.db import connection

    def count():
        with CaptureQueriesContext(connection) as ctx:
            response = api.get(URL)
            assert response.status_code == 200
        return len(ctx.captured_queries), response.data

    _new(api, "Uno")
    one, _ = count()
    # Por el servicio: 60 altas por la API superarían el límite de escrituras (60/min).
    with company_context(_company(api)):
        for n in range(60):
            party_services.create_party(user=admin_a, name=f"Tercero {n:02d}", kind="company")
    many, data = count()
    assert many == one
    assert data["count"] == 61 and len(data["results"]) == 50 and data["next"]
