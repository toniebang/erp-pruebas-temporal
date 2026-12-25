"""Aislamiento multiempresa en la API: empresa del Host (subdominio, D-111) + claim de
empresa del token + membresía + rol (conjunto reducido de D-009)."""

import pytest

from apps.core.models import Company, Membership, Role
from apps.core.tenancy import company_context, get_current_company_id

from .conftest import AUTO_BEARER, ROOT_HOST, access_token_for, company_host

pytestmark = pytest.mark.django_db

URL = "/api/audit-log/"
NO_ACCESS = {"detail": "No tienes acceso a esta empresa."}


def _get(client, company_or_host):
    host = company_or_host if isinstance(company_or_host, str) else company_host(company_or_host)
    return client.get(URL, HTTP_HOST=host)


def test_company_endpoint_without_company_host_is_refused(admin_a, client_for):
    """Dominio raíz (antes: sin cabecera X-Company, 400): ningún token vale en él."""
    assert client_for(admin_a).get(URL).status_code == 401
    assert _get(client_for(admin_a), "erp.test").status_code == 401


def test_company_endpoint_requires_authentication(company_a):
    from rest_framework.test import APIClient

    assert _get(APIClient(), company_a).status_code == 401


def test_member_only_sees_rows_of_own_company(admin_a, company_a, audit_rows, client_for):
    response = _get(client_for(admin_a), company_a)
    assert response.status_code == 200
    # Con la auditoría del diario "OD" de company_a, que se crea con la empresa.
    assert sorted(r["object_type"] for r in response.json()["results"]) == [
        "accounting.Journal",
        "test.A",
    ]


def test_user_cannot_access_company_host_without_membership(
    admin_a, company_b, audit_rows, client_for
):
    """Host de empresa sin membresía (antes: X-Company sin membresía): 403. El token es de
    la empresa B (como si el usuario hubiera iniciado sesión allí), así que la barrera es
    la membresía."""
    response = _get(client_for(admin_a), company_b)
    assert response.status_code == 403
    assert response.json() == NO_ACCESS


@pytest.mark.parametrize(
    "host",
    [
        "desconocida.erp.test",  # empresa inexistente
        "erp.test",  # dominio raíz
        ROOT_HOST,  # otro dominio permitido (sin empresa)
        "a.empresa-a.erp.test",  # dos etiquetas
        "empresa-a.erp.test.",  # punto final
        "www.erp.test",  # reservado
        "xn--empresa.erp.test",  # punycode
    ],
)
def test_host_without_company_never_authenticates(admin_a, company_a, client_for, host):
    """Un Host que no resuelve una empresa: ningún token vale (no hay empresa con la que
    coincida el claim): 401, sin datos ni pistas de qué existe."""
    response = _get(client_for(admin_a), host)
    assert response.status_code == 401
    assert "test.A" not in response.content.decode()


def test_unknown_host_and_foreign_company_reveal_nothing(admin_a, company_b, client_for):
    """Empresa ajena (403) y empresa inexistente (401): ninguno revela nombres ni ids."""
    foreign = _get(client_for(admin_a), company_b)
    missing = _get(client_for(admin_a), "no-existe.erp.test")
    for response in (foreign, missing):
        assert "Empresa B" not in response.content.decode()
        assert str(company_b.pk) not in response.json().get("detail", "")


@pytest.mark.parametrize(
    "host",
    [
        "EMPRESA-A.ERP.TEST",
        "Empresa-A.Erp.Test",
        "empresa-a.erp.test:8000",
        "EMPRESA-A.erp.test:443",
    ],
)
def test_host_is_case_insensitive_and_ignores_port(
    admin_a, company_a, audit_rows, client_for, host
):
    response = _get(client_for(admin_a), host)
    assert response.status_code == 200
    assert "test.A" in response.content.decode()


def test_access_token_of_company_a_is_rejected_on_host_of_b(
    admin_a, company_a, company_b, audit_rows, client_for
):
    """Mismo usuario con membresía en A y en B: el access emitido en A no vale en el
    Host de B (401), aunque allí también tenga acceso."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    from rest_framework.test import APIClient

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token_for(admin_a, company_a)}")
    assert client.get(URL, HTTP_HOST=company_host(company_a)).status_code == 200
    response = client.get(URL, HTTP_HOST=company_host(company_b))
    assert response.status_code == 401
    assert "test.B" not in response.content.decode()


def test_access_token_without_company_claim_is_rejected(admin_a, company_a, audit_rows):
    """Tokens anteriores a D-111 (sin claim cid): 401."""
    from rest_framework.test import APIClient

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token_for(admin_a, None)}")
    assert client.get(URL, HTTP_HOST=company_host(company_a)).status_code == 401


@pytest.mark.parametrize(
    "claim",
    [
        lambda company: str(company.pk),
        lambda company: float(company.pk),
        lambda company: True,  # True == 1 en Python: no debe pasar por el id 1
        lambda company: None,
        lambda company: [company.pk],
        lambda company: company.pk + 1,
    ],
    ids=["texto", "decimal", "booleano", "nulo", "lista", "otro-id"],
)
def test_company_claim_must_be_the_exact_integer_id(admin_a, company_a, claim):
    from rest_framework.test import APIClient
    from rest_framework_simplejwt.tokens import AccessToken

    token = AccessToken.for_user(admin_a)
    token["cid"] = claim(company_a)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get(URL, HTTP_HOST=company_host(company_a)).status_code == 401


def test_x_company_header_is_ignored(admin_a, company_a, company_b, audit_rows, client_for):
    """La cabecera X-Company ya no existe: no cambia la empresa del Host."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    response = client_for(admin_a).get(
        URL, HTTP_HOST=company_host(company_a), HTTP_X_COMPANY=str(company_b.pk)
    )
    assert response.status_code == 200
    body = response.content.decode()
    assert "test.A" in body and "test.B" not in body


def test_refresh_cookie_alone_does_not_authenticate_company_endpoints(admin_a, company_a):
    """La cookie del refresh (Path=/, viaja en todas las peticiones) no autentica nada
    fuera de refresh y logout."""
    from django.conf import settings
    from rest_framework.test import APIClient

    client = APIClient(HTTP_HOST=company_host(company_a))
    login = client.post(
        "/api/auth/login/",
        {"email": admin_a.email, "password": "Contraseña-segura-123"},
        format="json",
    )
    assert login.status_code == 200
    raw = login.cookies[settings.JWT_REFRESH_COOKIE_NAME].value
    other = APIClient(HTTP_HOST=company_host(company_a))
    other.cookies[settings.JWT_REFRESH_COOKIE_NAME] = raw
    for url in (URL, "/api/me/", "/api/accounting/accounts/"):
        assert other.get(url).status_code == 401, url
    assert other.post("/api/auth/logout-all/").status_code == 401


def test_inactive_membership_loses_access_immediately(admin_a, company_a, client_for):
    client = client_for(admin_a)  # token emitido antes de la baja
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    assert _get(client, company_a).status_code == 403


def test_inactive_company_is_not_accessible(admin_a, company_a, client_for):
    with company_context(company_a):  # RLS de core_company: solo la empresa activa
        company_a.is_active = False
        company_a.save()
    response = _get(client_for(admin_a), company_a)
    assert response.status_code == 403
    assert response.json() == NO_ACCESS


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_audit_log_is_restricted_to_admin_role(make_user, company_a, client_for, role):
    user = make_user(f"{role}@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    assert _get(client_for(user), company_a).status_code == 403


def test_active_company_is_cleared_after_request(admin_a, company_a, client_for):
    _get(client_for(admin_a), company_a)
    assert get_current_company_id() is None


def test_auto_token_marker_is_not_a_real_token(admin_a, company_a, audit_rows):
    """El cliente de pruebas sustituye la marca; enviada tal cual, es un 401."""
    from rest_framework.test import APIClient

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
    assert client.get(URL, HTTP_HOST=company_host(company_a)).status_code == 401


def test_test_companies_get_a_unique_subdomain(db):
    one = Company.all_objects.create(name="Sin subdominio 1")
    two = Company.all_objects.create(name="Sin subdominio 2")
    assert one.subdomain and two.subdomain and one.subdomain != two.subdomain
