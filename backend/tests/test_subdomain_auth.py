"""Sesión por subdominio de empresa (D-111): login en la empresa del Host, tokens atados
a la empresa (claim ``cid``), refresh y logout en otro Host, cookie ``__Host-`` y CSRF
por Origin entre subdominios de clientes."""

from http.cookies import SimpleCookie

import pytest
from django.conf import settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import HOST_A, HOST_B, ORIGIN_A, PASSWORD


def _blacklisted(*users):
    """Tokens revocados de los usuarios de la prueba (nunca toda la tabla: las pruebas
    con datos confirmados dejan tokens de otros usuarios en la base del worker)."""
    return BlacklistedToken.objects.filter(token__user__in=users)


def _outstanding(*users):
    return OutstandingToken.objects.filter(user__in=users)


pytestmark = pytest.mark.django_db

LOGIN = "/api/auth/login/"
REFRESH = "/api/auth/refresh/"
LOGOUT = "/api/auth/logout/"
XRW = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def _name():
    return settings.JWT_REFRESH_COOKIE_NAME


def _login(host, email, password=PASSWORD, **extra):
    return APIClient(HTTP_HOST=host).post(
        LOGIN, {"email": email, "password": password}, format="json", **extra
    )


def _login_refresh(host, email):
    response = _login(host, email)
    assert response.status_code == 200, response.content
    return response.cookies[_name()].value


def _cookie_post(url, host, raw, **extra):
    client = APIClient(HTTP_HOST=host)
    client.cookies[_name()] = raw
    return client.post(url, format="json", HTTP_ORIGIN=f"http://{host}", **XRW, **extra)


def _claims(raw):
    return token_backend.decode(raw, verify=False)


@pytest.fixture
def both(admin_a, company_b):
    """admin_a, con membresía también en la empresa B."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ACCOUNTANT)
    return admin_a


# ------------------------------------------------------------------------------ login


def test_login_tokens_carry_the_host_company(admin_a, company_a):
    response = _login(HOST_A, admin_a.email)
    assert response.status_code == 200
    refresh = response.cookies[_name()].value
    assert _claims(refresh)["cid"] == company_a.pk
    assert _claims(response.json()["access"])["cid"] == company_a.pk


def test_same_email_gets_separate_sessions_per_company(both, company_a, company_b):
    raw_a = _login_refresh(HOST_A, both.email)
    raw_b = _login_refresh(HOST_B, both.email)
    assert _claims(raw_a)["cid"] == company_a.pk
    assert _claims(raw_b)["cid"] == company_b.pk
    assert _claims(raw_a)["sid"] != _claims(raw_b)["sid"]
    # Cerrar la sesión de A no toca la de B.
    assert _cookie_post(LOGOUT, HOST_A, raw_a).status_code == 204
    assert _cookie_post(REFRESH, HOST_B, raw_b).status_code == 200


def _wrong_password(host, email):
    return _login(host, email, "contraseña-incorrecta")


@pytest.mark.parametrize(
    "case",
    [
        "empresa-ajena",
        "empresa-inexistente",
        "dominio-raiz",
        "testserver",
        "dos-etiquetas",
        "membresia-inactiva",
        "empresa-inactiva",
    ],
)
def test_login_without_access_to_host_company_looks_like_a_wrong_password(
    admin_a, company_a, company_b, case
):
    """Email y contraseña correctos, pero sin acceso a la empresa del Host: la misma
    respuesta que una contraseña errónea (código y cuerpo), sin cookie, sin token
    registrado y sin actualizar last_login."""
    host = {
        "empresa-ajena": HOST_B,
        "empresa-inexistente": "no-existe.erp.test",
        "dominio-raiz": "erp.test",
        "testserver": "testserver",
        "dos-etiquetas": f"x.{HOST_A}",
        "membresia-inactiva": HOST_A,
        "empresa-inactiva": HOST_A,
    }[case]
    if case == "membresia-inactiva":
        Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    if case == "empresa-inactiva":
        with company_context(company_a):
            Company.all_objects.filter(pk=company_a.pk).update(is_active=False)
    outstanding = _outstanding(admin_a).count()
    last_login = User.objects.get(pk=admin_a.pk).last_login

    good = _login(host, admin_a.email)
    bad = _wrong_password(HOST_A if case != "empresa-ajena" else HOST_B, admin_a.email)

    assert good.status_code == bad.status_code == 401
    assert good.json() == bad.json()
    assert _name() not in good.cookies
    assert "access" not in good.json()
    assert _outstanding(admin_a).count() == outstanding
    assert User.objects.get(pk=admin_a.pk).last_login == last_login


def test_login_in_foreign_company_counts_for_the_account_limit(admin_a, company_b):
    """Cinco logins correctos en una empresa ajena agotan el límite por cuenta: el sexto
    (incluso en la propia empresa) es 429, como con contraseñas erróneas."""
    statuses = [
        _login(HOST_B, admin_a.email, REMOTE_ADDR=f"10.0.1.{i}").status_code for i in range(5)
    ]
    assert statuses == [401] * 5
    assert _login(HOST_A, admin_a.email, REMOTE_ADDR="10.0.1.99").status_code == 429


def test_login_in_foreign_company_counts_for_the_ip_limit(admin_a, company_b, make_user):
    statuses = [_login(HOST_B, admin_a.email).status_code for _ in range(5)]
    statuses += [_login(HOST_B, f"otro{i}@example.com").status_code for i in range(5)]
    assert statuses == [401] * 10
    assert _login(HOST_A, "tercero@example.com").status_code == 429


def test_login_in_foreign_company_checks_the_password(admin_a, company_b, monkeypatch):
    """Mismo coste: la contraseña se comprueba aunque la empresa del Host no sirva."""
    from django.contrib.auth.hashers import MD5PasswordHasher

    calls = []
    original = MD5PasswordHasher.verify

    def spy(self, password, encoded):
        calls.append(password)
        return original(self, password, encoded)

    monkeypatch.setattr(MD5PasswordHasher, "verify", spy)
    for host in (HOST_B, "erp.test", "no-existe.erp.test"):
        calls.clear()
        assert _login(host, admin_a.email).status_code == 401
        assert calls == [PASSWORD], host


# ---------------------------------------------------------------- tokens y otro Host


def test_access_token_of_a_is_401_on_host_of_b(both):
    access = _login(HOST_A, both.email).json()["access"]
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get("/api/me/", HTTP_HOST=HOST_A).status_code == 200
    assert client.get("/api/me/", HTTP_HOST=HOST_B).status_code == 401
    assert client.get("/api/me/", HTTP_HOST="erp.test").status_code == 401
    assert client.post("/api/auth/logout-all/", HTTP_HOST=HOST_B).status_code == 401


def test_rotation_keeps_company_claim(admin_a, company_a):
    first = _login_refresh(HOST_A, admin_a.email)
    response = _cookie_post(REFRESH, HOST_A, first)
    assert response.status_code == 200
    second = response.cookies[_name()].value
    assert _claims(second)["cid"] == company_a.pk
    assert _claims(response.json()["access"])["cid"] == company_a.pk


def test_refresh_of_a_on_host_of_b_is_401_without_revoking_anything(both):
    raw_a = _login_refresh(HOST_A, both.email)
    other_a = _login_refresh(HOST_A, both.email)
    raw_b = _login_refresh(HOST_B, both.email)

    response = _cookie_post(REFRESH, HOST_B, raw_a)

    assert response.status_code == 401
    assert not _blacklisted(both).exists()  # ni se rota ni se revoca nada
    for raw, host in ((raw_a, HOST_A), (other_a, HOST_A), (raw_b, HOST_B)):
        assert _cookie_post(REFRESH, host, raw).status_code == 200


def test_revoked_refresh_of_a_on_host_of_b_does_not_trigger_reuse_revocation(both, settings):
    """Un refresh ya rotado (revocado) de A presentado en B no es una reutilización:
    401 sin revocar las demás sesiones (en A sí lo sería)."""
    settings.JWT_REFRESH_REUSE_GRACE = __import__("datetime").timedelta(0)
    first = _login_refresh(HOST_A, both.email)
    rotated = _cookie_post(REFRESH, HOST_A, first).cookies[_name()].value
    session_b = _login_refresh(HOST_B, both.email)

    assert _cookie_post(REFRESH, HOST_B, first).status_code == 401
    assert _cookie_post(REFRESH, HOST_A, rotated).status_code == 200
    assert _cookie_post(REFRESH, HOST_B, session_b).status_code == 200


def test_refresh_on_root_domain_is_401(admin_a):
    raw = _login_refresh(HOST_A, admin_a.email)
    client = APIClient(HTTP_HOST="erp.test")
    client.cookies[_name()] = raw
    response = client.post(REFRESH, HTTP_ORIGIN="http://erp.test", **XRW)
    assert response.status_code == 401
    assert _cookie_post(REFRESH, HOST_A, raw).status_code == 200


def test_refresh_without_company_claim_is_401_without_revocation(admin_a):
    import time

    from rest_framework_simplejwt.tokens import RefreshToken

    legacy = RefreshToken.for_user(admin_a)  # anterior a D-111: sin cid
    legacy["auth_time"] = int(time.time())
    legacy["sid"] = "a" * 32
    session = _login_refresh(HOST_A, admin_a.email)

    assert _cookie_post(REFRESH, HOST_A, str(legacy)).status_code == 401
    assert not _blacklisted(admin_a).exists()
    assert _cookie_post(REFRESH, HOST_A, session).status_code == 200


def test_logout_on_another_host_does_not_revoke_the_session(both):
    raw_a = _login_refresh(HOST_A, both.email)
    response = _cookie_post(LOGOUT, HOST_B, raw_a)
    assert response.status_code == 204  # siempre 204, y borra la cookie de ESE host
    assert not _blacklisted(both).exists()
    assert _cookie_post(REFRESH, HOST_A, raw_a).status_code == 200


# ---------------------------------------------------------------------- CSRF / Origin


@pytest.mark.parametrize(
    "origin", ["http://empresa-b.erp.test", "http://erp.test", "http://x.empresa-a.erp.test"]
)
def test_origin_of_another_subdomain_is_rejected(admin_a, origin):
    raw = _login_refresh(HOST_A, admin_a.email)
    for url in (REFRESH, LOGOUT):
        client = APIClient(HTTP_HOST=HOST_A)
        client.cookies[_name()] = raw
        response = client.post(url, HTTP_ORIGIN=origin, **XRW)
        assert response.status_code == 403, (url, origin)
    login = _login(HOST_A, admin_a.email, HTTP_ORIGIN=origin)
    assert login.status_code == 403
    assert _cookie_post(REFRESH, HOST_A, raw).status_code == 200


# ---------------------------------------------------------------- cookie __Host-


def test_production_cookie_has_host_prefix_and_attributes(admin_a, settings):
    settings.JWT_REFRESH_COOKIE_NAME = "__Host-erp_refresh"
    settings.JWT_REFRESH_COOKIE_SECURE = True
    response = _login(HOST_A, admin_a.email, HTTP_ORIGIN=ORIGIN_A)
    header = response.cookies["__Host-erp_refresh"].output(header="").strip()
    parsed = SimpleCookie()
    parsed.load(header)
    morsel = parsed["__Host-erp_refresh"]
    assert morsel["path"] == "/"
    assert morsel["secure"] is True or "Secure" in header
    assert morsel["httponly"] is True or "HttpOnly" in header
    assert morsel["samesite"] == "Strict"
    assert not morsel["domain"]
    assert "domain=" not in header.lower()
    for url in (REFRESH, LOGOUT):
        client = APIClient(HTTP_HOST=HOST_A)
        client.cookies["__Host-erp_refresh"] = response.cookies["__Host-erp_refresh"].value
        done = client.post(url, HTTP_ORIGIN=ORIGIN_A, **XRW)
        assert done.status_code in (200, 204)
        cookie = done.cookies["__Host-erp_refresh"]
        assert cookie["path"] == "/" and cookie["secure"] and not cookie["domain"]


def test_default_test_cookie_name_uses_the_host_prefix():
    assert settings.JWT_REFRESH_COOKIE_NAME == "__Host-erp_refresh"


def test_duplicated_host_cookie_is_still_rejected(admin_a):
    raw = _login_refresh(HOST_A, admin_a.email)
    header = f"{_name()}={raw}; {_name()}={raw}"
    response = APIClient(HTTP_HOST=HOST_A).post(
        REFRESH, HTTP_COOKIE=header, HTTP_ORIGIN=ORIGIN_A, **XRW
    )
    assert response.status_code == 401
