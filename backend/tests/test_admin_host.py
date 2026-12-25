"""El admin de Django solo responde en su host dedicado (DJANGO_ADMIN_HOST): en los
subdominios de empresa y en el dominio raíz /admin/ da 404, como una ruta inexistente."""

import pytest
from django.test import Client

from tests.conftest import HOST_A

ADMIN = "admin.interno.test"  # config.settings.test.ADMIN_HOST

pytestmark = [pytest.mark.django_db, pytest.mark.urls("tests.urls_admin")]


def _get(host, path="/admin/login/"):
    return Client(HTTP_HOST=host).get(path)


@pytest.mark.parametrize("host", [ADMIN, "ADMIN.Interno.test", f"{ADMIN}:8443", f"{ADMIN}."])
def test_admin_works_on_its_host(host):
    response = _get(host)
    assert response.status_code == 200
    assert b"csrfmiddlewaretoken" in response.content


def test_admin_root_redirects_to_login_on_its_host():
    response = _get(ADMIN, "/admin/")
    assert response.status_code == 302
    assert "/admin/login/" in response["Location"]


@pytest.mark.parametrize("host", [HOST_A, "erp.test", "otra-empresa.erp.test", "testserver"])
@pytest.mark.parametrize("path", ["/admin/", "/admin/login/", "/admin", "/admin/core/company/"])
def test_admin_is_404_on_any_other_host(host, path):
    response = _get(host, path)
    assert response.status_code == 404
    assert "Location" not in response  # tampoco la redirección de /admin a /admin/
    assert b"csrfmiddlewaretoken" not in response.content


def test_admin_post_is_404_on_a_company_host():
    response = Client(HTTP_HOST=HOST_A).post(
        "/admin/login/", {"username": "x@example.com", "password": "x"}
    )
    assert response.status_code == 404


def test_without_admin_host_the_admin_answers_nowhere(settings):
    settings.ADMIN_HOST = ""
    assert _get(ADMIN).status_code == 404


def test_api_is_not_affected_on_a_company_host():
    assert Client(HTTP_HOST=HOST_A).get("/api/me/").status_code == 401


def test_similar_paths_are_not_blocked_by_the_admin_rule():
    # /administracion no es /admin/: llega al resolvedor normal (404 por no existir, no
    # por la regla); /api/ sigue funcionando en el host del admin igual que antes.
    assert _get(HOST_A, "/administracion/").status_code == 404


@pytest.mark.urls("config.urls")
def test_admin_disabled_has_no_route_even_on_its_host():
    assert _get(ADMIN).status_code == 404
