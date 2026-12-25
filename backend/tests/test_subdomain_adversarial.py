"""Pruebas adversariales del subdominio por cliente (D-111).

Complementan test_subdomain_auth.py, test_company_scope_api.py, test_company_subdomain.py,
test_migration_subdomain.py y test_subdomain_settings.py sin repetirlas:
- Hosts raros (Unicode, punycode, espacios, puertos, IPv6, vacío, longitudes límite,
  reservados con mayúsculas, X-Forwarded-Host) en login, access y refresh.
- Access de A en el Host de B en todos los tipos de endpoint (ViewSet, APIView, informes
  non_atomic, POST con Idempotency-Key, facturación, terceros) y claims cid raros.
- Empresa o membresía desactivadas después de emitir el token.
- Refresh y logout en otro Host: ni rotan, ni revocan, ni abren la gracia ni marcan la
  sesión como cerrada; cookies duplicadas mezclando empresas.
- Login sin acceso: respuesta idéntica byte a byte (cuerpo, código y cabeceras).
- Inmutabilidad del subdominio por SQL (NULL, mismo valor, desactivar el trigger) y
  capitalización.
- Concurrencia de create_company con el mismo subdominio.
- Propiedades (hypothesis) de subdomain_from_host y del CHECK de la base.
- Efecto de change_company_subdomain en la API (dirección antigua, empresa nueva con el
  subdominio liberado).

Los defectos encontrados (marcados antes con ``xfail(strict=True)``) están corregidos.
"""

import copy
import io
import re
import threading
import time
import uuid
from datetime import timedelta

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DataError, IntegrityError, connection, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.http.request import split_domain_port
from hypothesis import HealthCheck, given
from hypothesis import settings as hsettings
from hypothesis import strategies as st
from rest_framework.test import APIClient
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from apps.core.auth import _CLOSED_KEY, _GRACE_KEY
from apps.core.models import Company, IdempotencyKey, Membership, Role, User
from apps.core.subdomains import SUBDOMAIN_CORE, subdomain_error, subdomain_from_host
from apps.core.tenancy import company_context
from apps.parties.models import Party

from .accounting.test_concurrency import _in_thread, _join
from .conftest import HOST_A, HOST_B, PASSWORD, access_token_for, company_host


def _blacklisted(*users):
    """Tokens revocados de los usuarios de la prueba. Nunca toda la tabla: las pruebas
    con datos confirmados (concurrencia) dejan tokens de otros usuarios en la base del
    worker, y en paralelo el orden de las pruebas cambia."""
    return BlacklistedToken.objects.filter(token__user__in=users)


def _outstanding(*users):
    """Tokens emitidos (refresh registrados) de los usuarios de la prueba."""
    return OutstandingToken.objects.filter(user__in=users)


LOGIN = "/api/auth/login/"
REFRESH = "/api/auth/refresh/"
LOGOUT = "/api/auth/logout/"
XRW = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
WRONG = "contraseña-incorrecta"
NO_ACCESS = {"detail": "No tienes acceso a esta empresa."}

PROPERTY_SETTINGS = hsettings(
    max_examples=300,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)

_ip_counter = iter(range(1, 10**6))


def _ip():
    """IP distinta en cada login: los límites por IP no interfieren entre casos."""
    n = next(_ip_counter)
    return f"10.{(n >> 16) & 255}.{(n >> 8) & 255}.{n & 255}"


def _cookie_name():
    return settings.JWT_REFRESH_COOKIE_NAME


def _login(host, email, password=PASSWORD, **extra):
    return APIClient(HTTP_HOST=host).post(
        LOGIN, {"email": email, "password": password}, format="json", REMOTE_ADDR=_ip(), **extra
    )


def _login_refresh(host, email):
    response = _login(host, email)
    assert response.status_code == 200, response.content
    return response.cookies[_cookie_name()].value


def _cookie_post(url, host, raw=None, cookie_header=None, **extra):
    client = APIClient(HTTP_HOST=host)
    if cookie_header is not None:
        extra["HTTP_COOKIE"] = cookie_header
    elif raw is not None:
        client.cookies[_cookie_name()] = raw
    return client.post(url, format="json", HTTP_ORIGIN=f"http://{host}", **XRW, **extra)


def _claims(raw):
    return token_backend.decode(raw, verify=False)


def _bearer(token, host):
    client = APIClient(HTTP_HOST=host)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


@pytest.fixture
def both(admin_a, company_b):
    """admin_a, también ADMIN en la empresa B: la barrera solo puede ser el claim cid."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    return admin_a


# ===================================================================== hosts raros

# Hosts que Django rechaza antes de llegar a la vista (DisallowedHost: 400) o que no
# resuelven ninguna empresa. Ninguno puede dar una sesión ni datos.
WEIRD_HOSTS = [
    "",  # vacío
    " empresa-a.erp.test",  # espacio delante
    "empresa-a.erp.test ",  # espacio detrás
    "empresa-a .erp.test",  # espacio dentro
    "empresá.erp.test",  # Unicode sin codificar
    "EMPRESÁ.erp.test",
    "xn--empres-gva.erp.test",  # punycode (IDN)
    "xn--empresa-a.erp.test",
    "empresa-a.erp.test.",  # punto final
    "empresa-a.erp.test.:8000",
    "empresa-a.erp.test..",
    "empresa-a..erp.test",
    "empresa-a.erp.test:",  # puerto vacío
    "empresa-a.erp.test:abc",  # puerto no numérico
    "empresa-a.erp.test:-1",
    "empresa-a.erp.test:80:80",
    "[::1]",  # IPv6
    "[::1]:8000",
    "[::ffff:127.0.0.1]",
    "127.0.0.1",
    "ab.erp.test",  # 2 caracteres
    f"{'a' * 41}.erp.test",  # 41 caracteres
    "-empresa-a.erp.test",  # guion al principio
    "empresa-a-.erp.test",  # guion al final
    "empresa--a.erp.test",  # dos guiones
    "WWW.erp.test",  # reservados con mayúsculas
    "Admin.erp.test",
    "API.ERP.TEST",
    "erp.test",  # dominio raíz
    ".erp.test",
    "x.empresa-a.erp.test",  # dos etiquetas
    "empresa-a.erp.test.evil.com",
    "evil.com",
    "empresa-a.erp.test@evil.com",
    "empresa-a.erp.test/x",
    "empresa-a.erp.test\x00",
    "empresa-a_b.erp.test",
]


@pytest.mark.django_db
@pytest.mark.parametrize("host", WEIRD_HOSTS)
def test_weird_host_never_gives_a_session_on_login(admin_a, company_a, host):
    """Email y contraseña correctos en un Host raro: 400 (Host no permitido) o la misma
    respuesta que una contraseña errónea; nunca 200, cookie ni token registrado."""
    outstanding = _outstanding(admin_a).count()
    good = _login(host, admin_a.email)
    assert good.status_code in (400, 401), (host, good.status_code)
    assert _cookie_name() not in good.cookies
    assert _outstanding(admin_a).count() == outstanding
    if good.status_code == 401:
        bad = _login(HOST_A, admin_a.email, WRONG)
        assert good.content == bad.content


@pytest.mark.django_db
@pytest.mark.parametrize("host", WEIRD_HOSTS)
def test_weird_host_never_accepts_the_access_token_of_a(admin_a, company_a, host):
    token = access_token_for(admin_a, company_a)
    response = _bearer(token, host).get("/api/me/")
    assert response.status_code in (400, 401), (host, response.status_code)
    assert b"Empresa A" not in response.content


@pytest.mark.django_db
@pytest.mark.parametrize("host", WEIRD_HOSTS)
def test_weird_host_never_rotates_or_revokes_a_refresh_of_a(admin_a, company_a, host):
    raw = _login_refresh(HOST_A, admin_a.email)
    response = _cookie_post(REFRESH, host, raw)
    assert response.status_code in (400, 401, 403), (host, response.status_code)
    assert not _blacklisted(admin_a).exists()
    logout = _cookie_post(LOGOUT, host, raw)
    assert logout.status_code in (204, 400, 403)
    assert not _blacklisted(admin_a).exists()
    assert _cookie_post(REFRESH, HOST_A, raw).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("port", ["1", "08000", "65535", "99999"])
def test_any_numeric_port_resolves_the_same_company(admin_a, company_a, port):
    """El puerto no cambia la empresa: el token de A sigue siendo de A (y solo de A)."""
    token = access_token_for(admin_a, company_a)
    response = _bearer(token, f"{HOST_A}:{port}").get("/api/me/")
    assert response.status_code == 200
    assert response.json()["company"]["id"] == company_a.pk


@pytest.mark.django_db
def test_login_on_mixed_case_host_binds_the_lowercase_company(admin_a, company_a):
    response = _login("EmPrEsA-a.ErP.tEsT", admin_a.email)
    assert response.status_code == 200
    assert _claims(response.json()["access"])["cid"] == company_a.pk


@pytest.mark.django_db
def test_x_forwarded_host_does_not_choose_the_company(both, company_a, company_b):
    """USE_X_FORWARDED_HOST está desactivado: la cabecera no cambia la empresa."""
    token_a = access_token_for(both, company_a)
    # Host de B, X-Forwarded-Host de A: es B (401 con el token de A).
    response = _bearer(token_a, HOST_B).get("/api/me/", HTTP_X_FORWARDED_HOST=HOST_A)
    assert response.status_code == 401
    # Host de A, X-Forwarded-Host de B: sigue siendo A.
    response = _bearer(token_a, HOST_A).get(
        "/api/me/", HTTP_X_FORWARDED_HOST=HOST_B, HTTP_FORWARDED=f"host={HOST_B}"
    )
    assert response.status_code == 200
    assert response.json()["company"]["id"] == company_a.pk
    # Login en el dominio raíz diciendo ser A por X-Forwarded-Host: sin sesión.
    login = _login("erp.test", both.email, HTTP_X_FORWARDED_HOST=HOST_A)
    assert login.status_code == 401


@pytest.mark.django_db
def test_x_forwarded_host_does_not_let_a_foreign_origin_pass_the_csrf_check(admin_a):
    raw = _login_refresh(HOST_A, admin_a.email)
    client = APIClient(HTTP_HOST=HOST_A)
    client.cookies[_cookie_name()] = raw
    response = client.post(
        REFRESH, HTTP_ORIGIN=f"http://{HOST_B}", HTTP_X_FORWARDED_HOST=HOST_B, **XRW
    )
    assert response.status_code == 403


# ============================================================ tokens y tipos de endpoint

PARTY_BODY = {"name": "Tercero adversarial", "kind": "company", "is_customer": True}

# (método, ruta, cuerpo): un endpoint de cada tipo.
ENDPOINTS = [
    ("get", "/api/me/", None),  # APIView de core
    ("get", "/api/audit-log/", None),  # ListAPIView
    ("get", "/api/accounting/accounts/", None),  # ViewSet
    ("get", "/api/accounting/entries/", None),
    ("get", "/api/accounting/fiscal-years/", None),
    ("get", "/api/accounting/reports/trial-balance/", None),  # informe non_atomic
    ("get", "/api/accounting/reports/party-balance/", None),
    ("get", "/api/invoicing/settings/", None),  # APIView de facturación
    ("get", "/api/invoicing/company-profile/", None),
    ("get", "/api/invoicing/invoices/", None),  # ViewSet de facturación
    ("get", "/api/invoicing/reports/issued-invoices/", None),
    ("get", "/api/parties/", None),  # terceros
    ("post", "/api/parties/", PARTY_BODY),  # POST con Idempotency-Key
    ("post", "/api/accounting/accounts/", {"code": "5711", "name": "Caja adversarial"}),
    ("post", "/api/auth/logout-all/", None),
]
ENDPOINT_IDS = [f"{m}:{p}" for m, p, _ in ENDPOINTS]


def _call(client, method, path, body, key):
    extra = {"HTTP_IDEMPOTENCY_KEY": key} if method == "post" else {}
    if body is None:
        return getattr(client, method)(path, **extra)
    return getattr(client, method)(path, body, format="json", **extra)


def _nothing_written(user, *companies):
    for company in companies:
        with company_context(company):
            assert not Party.objects.exists()
            assert not IdempotencyKey.objects.exists()
    assert not _blacklisted(user).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS, ids=ENDPOINT_IDS)
def test_access_of_a_is_401_on_host_of_b_in_every_endpoint_type(
    both, company_a, company_b, method, path, body
):
    """El usuario es ADMIN en A y en B: el access emitido en A no vale en B (401) en
    ningún tipo de endpoint, y no escribe nada (ni la clave de idempotencia)."""
    token_a = access_token_for(both, company_a)
    response = _call(_bearer(token_a, HOST_B), method, path, body, f"k-{uuid.uuid4().hex}")
    assert response.status_code == 401, response.content
    assert b"Empresa B" not in response.content
    _nothing_written(both, company_a, company_b)


@pytest.mark.django_db
def test_control_access_of_a_works_on_host_of_a(both, company_a):
    """Control positivo de la prueba anterior: en A, el mismo token y los mismos
    cuerpos funcionan (las rutas y cuerpos son válidos)."""
    token_a = access_token_for(both, company_a)
    client = _bearer(token_a, HOST_A)
    for method, path, body in ENDPOINTS:
        if path == "/api/auth/logout-all/":
            continue
        response = _call(client, method, path, body, f"k-{uuid.uuid4().hex}")
        assert response.status_code not in (401, 403), (path, response.content)
    with company_context(company_a):
        assert Party.objects.filter(name=PARTY_BODY["name"]).count() == 1


CLAIMS = {
    "negativo": lambda c: -c.pk,
    "cero": lambda c: 0,
    "menos-uno": lambda c: -1,
    "enorme": lambda c: 2**80,
    "int64-max": lambda c: 2**63 - 1,
    "texto-vacio": lambda c: "",
    "texto-con-espacio": lambda c: f" {c.pk}",
    "subdominio": lambda c: c.subdomain,
    "objeto": lambda c: {"id": c.pk},
    "lista-anidada": lambda c: [[c.pk]],
    "decimal-exacto": lambda c: c.pk + 0.0,
    "infinito": lambda c: float("inf"),
    "nan": lambda c: float("nan"),
    "falso": lambda c: False,
}


@pytest.mark.django_db
@pytest.mark.parametrize("claim", list(CLAIMS), ids=list(CLAIMS))
@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS, ids=ENDPOINT_IDS)
def test_odd_company_claim_is_401_and_never_500(admin_a, company_a, claim, method, path, body):
    token = AccessToken.for_user(admin_a)
    token["cid"] = CLAIMS[claim](company_a)
    response = _call(_bearer(str(token), HOST_A), method, path, body, f"k-{uuid.uuid4().hex}")
    assert response.status_code == 401, response.content
    _nothing_written(admin_a, company_a)


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["empresa-inactiva", "membresia-inactiva", "sin-membresia"])
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [e for e in ENDPOINTS if e[1] != "/api/auth/logout-all/"],
    ids=[i for i in ENDPOINT_IDS if "logout-all" not in i],
)
def test_access_issued_before_losing_access_is_403_everywhere(
    admin_a, company_a, change, method, path, body
):
    """Token emitido (cid correcto) y después la empresa se desactiva, la membresía se
    desactiva o se borra: 403 "No tienes acceso" en todos los endpoints de empresa, sin
    escribir nada."""
    token = access_token_for(admin_a, company_a)
    if change == "empresa-inactiva":
        with company_context(company_a):
            Company.all_objects.filter(pk=company_a.pk).update(is_active=False)
    elif change == "membresia-inactiva":
        Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    else:
        Membership.objects.filter(user=admin_a, company=company_a).delete()
    response = _call(_bearer(token, HOST_A), method, path, body, f"k-{uuid.uuid4().hex}")
    assert response.status_code == 403, response.content
    assert response.json() == NO_ACCESS
    _nothing_written(admin_a, company_a)


@pytest.mark.django_db
def test_access_with_refresh_type_or_foreign_signature_is_401(admin_a, company_a):
    refresh = RefreshToken.for_user(admin_a)
    refresh["cid"] = company_a.pk
    assert _bearer(str(refresh), HOST_A).get("/api/me/").status_code == 401
    import jwt

    forged = jwt.encode(
        {**_claims(access_token_for(admin_a, company_a))},
        "otra-clave-de-al-menos-treinta-y-dos-bytes!!",
        algorithm="HS256",
    )
    assert _bearer(forged, HOST_A).get("/api/me/").status_code == 401


@pytest.mark.django_db
def test_me_on_host_of_a_reveals_nothing_about_b(both, company_a, company_b):
    response = _bearer(access_token_for(both, company_a), HOST_A).get("/api/me/")
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "id",
        "email",
        "full_name",
        "company",
        "role",
        "can_view_dashboard",
        "two_factor",
        "today",
    }
    assert set(data["company"]) == {"id", "name", "subdomain", "base_currency"}
    assert data["company"] == {
        "id": company_a.pk,
        "name": "Empresa A",
        "subdomain": "empresa-a",
        "base_currency": company_a.base_currency,
    }
    assert b"empresa-b" not in response.content and b"Empresa B" not in response.content


# ===================================================================== refresh y logout


def _refresh_with_claim(user, value, **extra):
    token = RefreshToken.for_user(user)  # registrado en OutstandingToken
    token["auth_time"] = int(time.time())
    token["sid"] = uuid.uuid4().hex
    if value is not _MISSING:
        token["cid"] = value
    for key, val in extra.items():
        token[key] = val
    return str(token)


_MISSING = object()


REFRESH_CLAIMS = {
    "sin-cid": lambda c: _MISSING,
    "nulo": lambda c: None,
    "texto": lambda c: str(c.pk),
    "negativo": lambda c: -c.pk,
    "cero": lambda c: 0,
    "enorme": lambda c: 2**80,
    "bool": lambda c: True,
    "float": lambda c: float(c.pk),
    "lista": lambda c: [c.pk],
    "otra-empresa": lambda c: c.pk + 1000,
}


@pytest.mark.django_db
@pytest.mark.parametrize("claim", list(REFRESH_CLAIMS), ids=list(REFRESH_CLAIMS))
def test_refresh_with_odd_company_claim_is_401_without_rotation_or_revocation(
    admin_a, company_a, claim
):
    session = _login_refresh(HOST_A, admin_a.email)
    raw = _refresh_with_claim(admin_a, REFRESH_CLAIMS[claim](company_a))
    outstanding = _outstanding(admin_a).count()
    response = _cookie_post(REFRESH, HOST_A, raw)
    assert response.status_code == 401
    assert _outstanding(admin_a).count() == outstanding  # no rota
    assert not _blacklisted(admin_a).exists()  # no revoca
    assert cache_get(_GRACE_KEY % _claims(raw)["jti"]) is None  # no abre la gracia
    assert _cookie_post(REFRESH, HOST_A, session).status_code == 200


def cache_get(key):
    from django.core.cache import cache

    return cache.get(key)


@pytest.mark.django_db
def test_refresh_on_another_host_does_not_open_the_grace_nor_use_it(both, settings):
    """Con gracia activa: el refresh de A presentado en B no abre la gracia; y un
    refresh de A recién rotado (dentro de la gracia, mismo cliente) presentado en B no
    recibe el access de la gracia ni revoca nada."""
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(seconds=30)
    first = _login_refresh(HOST_A, both.email)
    jti = _claims(first)["jti"]

    assert _cookie_post(REFRESH, HOST_B, first).status_code == 401
    assert cache_get(_GRACE_KEY % jti) is None

    rotated = _cookie_post(REFRESH, HOST_A, first)
    assert rotated.status_code == 200
    successor = rotated.cookies[_cookie_name()].value
    assert cache_get(_GRACE_KEY % jti) is not None  # gracia abierta en A

    response = _cookie_post(REFRESH, HOST_B, first)
    assert response.status_code == 401
    assert "access" not in response.json()
    # Solo el token rotado está revocado; el sucesor sigue vivo.
    assert list(_blacklisted(both).values_list("token__jti", flat=True)) == [jti]
    assert _cookie_post(REFRESH, HOST_A, successor).status_code == 200


@pytest.mark.django_db
def test_logout_on_another_host_does_not_mark_the_session_as_closed(both, settings):
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(seconds=30)
    raw = _login_refresh(HOST_A, both.email)
    sid = _claims(raw)["sid"]
    response = _cookie_post(LOGOUT, HOST_B, raw)
    assert response.status_code == 204
    assert cache_get(_CLOSED_KEY % sid) is None
    assert not _blacklisted(both).exists()


@pytest.mark.django_db
def test_logout_with_duplicated_cookies_only_revokes_the_host_session(both, company_b):
    """Cookie duplicada en B con un valor de B y otro de A (p. ej. inyectada): el logout
    revoca la sesión de B y no toca la de A."""
    raw_a = _login_refresh(HOST_A, both.email)
    raw_b = _login_refresh(HOST_B, both.email)
    name = _cookie_name()
    response = _cookie_post(LOGOUT, HOST_B, cookie_header=f"{name}={raw_b}; {name}={raw_a}")
    assert response.status_code == 204
    revoked = set(_blacklisted(both).values_list("token__jti", flat=True))
    assert _claims(raw_b)["jti"] in revoked
    assert _claims(raw_a)["jti"] not in revoked
    assert _cookie_post(REFRESH, HOST_A, raw_a).status_code == 200
    assert _cookie_post(REFRESH, HOST_B, raw_b).status_code == 401


@pytest.mark.django_db
def test_refresh_with_duplicated_cookies_of_two_companies_rotates_and_revokes_nothing(both):
    raw_a = _login_refresh(HOST_A, both.email)
    raw_b = _login_refresh(HOST_B, both.email)
    name = _cookie_name()
    for host, header in (
        (HOST_B, f"{name}={raw_b}; {name}={raw_a}"),
        (HOST_B, f"{name}={raw_a}; {name}={raw_b}"),
        (HOST_A, f"{name}={raw_a}; {name}={raw_b}"),
    ):
        outstanding = _outstanding(both).count()
        response = _cookie_post(REFRESH, host, cookie_header=header)
        assert response.status_code == 401
        assert _outstanding(both).count() == outstanding
    assert not _blacklisted(both).exists()
    assert _cookie_post(REFRESH, HOST_A, raw_a).status_code == 200
    assert _cookie_post(REFRESH, HOST_B, raw_b).status_code == 200


@pytest.mark.django_db
def test_logout_all_on_host_of_b_with_token_of_a_revokes_nothing(both):
    raw_a = _login_refresh(HOST_A, both.email)
    access_a = _login(HOST_A, both.email).json()["access"]
    response = _bearer(access_a, HOST_B).post("/api/auth/logout-all/")
    assert response.status_code == 401
    assert not _blacklisted(both).exists()
    assert _cookie_post(REFRESH, HOST_A, raw_a).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["membresia-inactiva", "empresa-inactiva"])
def test_refresh_after_losing_access_to_the_company_is_401(admin_a, company_a, change):
    raw = _login_refresh(HOST_A, admin_a.email)
    if change == "membresia-inactiva":
        Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    else:
        with company_context(company_a):
            Company.all_objects.filter(pk=company_a.pk).update(is_active=False)
    assert _cookie_post(REFRESH, HOST_A, raw).status_code == 401


@pytest.mark.django_db
def test_losing_access_revokes_only_that_session(both, company_a):
    """Tras perder el acceso a A, el refresh de A da 401 y revoca esa sesión (aunque se
    devuelva el acceso, no revive); la sesión del mismo usuario en B sigue viva."""
    raw_a = _login_refresh(HOST_A, both.email)
    raw_b = _login_refresh(HOST_B, both.email)
    Membership.objects.filter(user=both, company=company_a).update(is_active=False)
    assert _cookie_post(REFRESH, HOST_A, raw_a).status_code == 401
    Membership.objects.filter(user=both, company=company_a).update(is_active=True)
    assert _cookie_post(REFRESH, HOST_A, raw_a).status_code == 401
    assert _cookie_post(REFRESH, HOST_B, raw_b).status_code == 200


# ======================================================= login: respuesta idéntica


_CLOCK_HEADERS = {"date", "expires"}  # marcas de tiempo: cambian de un segundo a otro


def _relevant(response):
    headers = {k.lower(): v for k, v in response.headers.items()}
    clock = {k: headers.pop(k, None) is not None for k in _CLOCK_HEADERS}
    return response.status_code, response.content, headers, dict(response.cookies), clock


@pytest.mark.django_db
@pytest.mark.parametrize(
    "case",
    [
        "empresa-ajena",
        "empresa-inexistente",
        "empresa-inactiva",
        "membresia-inactiva",
        "dominio-raiz",
        "reservado",
        "punto-final",
        "usuario-inexistente",
        "usuario-inactivo",
    ],
)
def test_login_without_access_is_byte_identical_to_a_wrong_password(
    admin_a, company_a, company_b, case
):
    host = {
        "empresa-ajena": HOST_B,
        "empresa-inexistente": "no-existe.erp.test",
        "dominio-raiz": "erp.test",
        "reservado": "www.erp.test",
        "punto-final": f"{HOST_A}.",
    }.get(case, HOST_A)
    email = admin_a.email
    if case == "membresia-inactiva":
        Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    if case == "empresa-inactiva":
        with company_context(company_a):
            Company.all_objects.filter(pk=company_a.pk).update(is_active=False)
    if case == "usuario-inexistente":
        email = "nadie@example.com"
    if case == "usuario-inactivo":
        User.objects.filter(pk=admin_a.pk).update(is_active=False)
    last_login = User.objects.get(pk=admin_a.pk).last_login

    good = _login(host, email)
    bad = _login(host, email, WRONG)
    reference = _login(HOST_A, admin_a.email, WRONG)

    assert _relevant(good) == _relevant(bad) == _relevant(reference)
    assert good.status_code == 401
    assert User.objects.get(pk=admin_a.pk).last_login == last_login


@pytest.mark.django_db
def test_login_in_foreign_company_counts_for_the_account_limit_on_every_host(admin_a, company_b):
    """Los intentos correctos en B, en el dominio raíz y en un host inexistente suman al
    mismo límite por cuenta (5): el sexto, ya en A, es 429."""
    hosts = [HOST_B, "erp.test", "no-existe.erp.test", HOST_B, "www.erp.test"]
    assert [_login(h, admin_a.email).status_code for h in hosts] == [401] * 5
    assert _login(HOST_A, admin_a.email).status_code == 429


# ============================================================== inmutabilidad por SQL


def _sql(sql, params=None):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        return cursor.rowcount


def _current_subdomain(company):
    with connection.cursor() as cursor:
        cursor.execute("SELECT subdomain FROM core_company WHERE id = %s", [company.pk])
        return cursor.fetchone()[0]


@pytest.mark.django_db
def test_app_role_cannot_set_the_subdomain_to_null(company_a):
    with company_context(company_a), pytest.raises(IntegrityError) as excinfo:
        _sql("UPDATE core_company SET subdomain = NULL WHERE id = %s", [company_a.pk])
    assert excinfo.value.__cause__.sqlstate == "23514"
    assert "no se cambia desde la aplicación" in str(excinfo.value)
    assert _current_subdomain(company_a) == "empresa-a"


@pytest.mark.django_db
def test_app_role_update_to_another_valid_value_is_stopped_by_the_trigger(company_a):
    """23514 también lo da un CHECK: aquí el valor es válido, así que es el trigger."""
    with company_context(company_a), pytest.raises(IntegrityError) as excinfo:
        _sql("UPDATE core_company SET subdomain = 'empresa-z' WHERE id = %s", [company_a.pk])
    assert excinfo.value.__cause__.diag.constraint_name is None
    assert "no se cambia desde la aplicación" in str(excinfo.value)
    assert _current_subdomain(company_a) == "empresa-a"


@pytest.mark.django_db
def test_app_role_update_to_the_same_value_is_allowed(company_a):
    with company_context(company_a):
        assert (
            _sql(
                "UPDATE core_company SET subdomain = lower(subdomain), name = name WHERE id = %s",
                [company_a.pk],
            )
            == 1
        )
    assert _current_subdomain(company_a) == "empresa-a"


@pytest.mark.django_db
def test_app_role_cannot_change_the_subdomain_of_all_companies_at_once(company_a, company_b):
    """Sin empresa activa, la RLS no deja modificar nada; con la empresa activa, el
    trigger impide el cambio de la suya y la RLS oculta las demás."""
    assert _sql("UPDATE core_company SET subdomain = subdomain || '-x'") == 0
    with company_context(company_a), pytest.raises(IntegrityError):
        _sql("UPDATE core_company SET subdomain = subdomain || '-x'")
    assert _current_subdomain(company_a) == "empresa-a"
    assert _current_subdomain(company_b) == "empresa-b"


@pytest.mark.django_db
def test_app_role_cannot_swap_subdomains_between_companies(company_a, company_b):
    with company_context(company_a), pytest.raises(IntegrityError):
        _sql(
            "UPDATE core_company SET subdomain = CASE WHEN id = %s THEN 'empresa-b' "
            "ELSE 'empresa-a' END",
            [company_a.pk],
        )
    assert (_current_subdomain(company_a), _current_subdomain(company_b)) == (
        "empresa-a",
        "empresa-b",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE core_company DISABLE TRIGGER core_company_subdomain_guard",
        "ALTER TABLE core_company DISABLE TRIGGER ALL",
        "DROP TRIGGER core_company_subdomain_guard ON core_company",
        "SET LOCAL session_replication_role = replica",
        "CREATE OR REPLACE FUNCTION core_company_subdomain_guard() RETURNS trigger "
        "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END; $$",
        "ALTER TABLE core_company DROP CONSTRAINT company_subdomain_format",
    ],
    ids=["disable", "disable-all", "drop", "replica", "replace-function", "drop-check"],
)
def test_app_role_cannot_disable_the_guard(company_a, sql):
    with pytest.raises(Exception) as excinfo:  # noqa: B017 (permiso denegado: 42501)
        _sql(sql)
    assert getattr(excinfo.value.__cause__, "sqlstate", None) == "42501", excinfo.value


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["EMPRESA-A", "Empresa-A", "empresa-A", "empresa-a "])
def test_uniqueness_cannot_be_dodged_with_capitalization_or_spaces(company_a, value):
    """El subdominio solo admite minúsculas: una variante en mayúsculas o con espacios
    de uno existente no se puede crear (CHECK de formato), ni como empresa nueva."""
    with pytest.raises(IntegrityError) as excinfo:
        _sql(
            "INSERT INTO core_company (name, subdomain, tax_id, base_currency, is_active, "
            "created_at) VALUES ('Copia', %s, '', 'XAF', true, now())",
            [value],
        )
    assert excinfo.value.__cause__.diag.constraint_name == "company_subdomain_format"


# ===================================================================== propiedades

BASE = "erp.test"
_HOST_ALPHABET = st.sampled_from(list("abez019-.:_ AEZ") + ["erp", "test", ".erp.test"])
ascii_hosts = st.one_of(
    st.lists(_HOST_ALPHABET, max_size=20).map("".join),
    st.builds(
        lambda label, suffix, port: f"{label}{suffix}{port}",
        st.text(alphabet=st.sampled_from(list("abcxyz019-AZ.")), max_size=45),
        st.sampled_from([".erp.test", ".ERP.test", ".erp.test.", ".erp.tes", "erp.test", ""]),
        st.one_of(st.just(""), st.integers(0, 99999).map(lambda p: f":{p}"), st.just(":")),
    ),
)
_ORACLE = re.compile(r"([a-z0-9-]+)\.erp\.test(?::[0-9]+)?", re.ASCII)


def _oracle(host: str):
    """Especificación independiente: ``<sub>.erp.test[:puerto]`` sin distinguir
    mayúsculas, con ``sub`` válido según la regla de formato y reservados."""
    match = _ORACLE.fullmatch(host.lower())
    if match is None or subdomain_error(match.group(1)) is not None:
        return None
    return match.group(1)


@pytest.mark.slow
@PROPERTY_SETTINGS
@given(host=ascii_hosts)
def test_property_subdomain_from_host_matches_the_specification(host):
    assert subdomain_from_host(host, BASE) == _oracle(host)


@pytest.mark.slow
@PROPERTY_SETTINGS
@given(host=st.text(max_size=60))
def test_property_resolved_subdomain_is_always_valid(host):
    """Para cualquier texto: si resuelve, el subdominio pasa validate_subdomain y el
    dominio del Host es exactamente ``<sub>.erp.test``."""
    resolved = subdomain_from_host(host, BASE)
    if resolved is not None:
        assert subdomain_error(resolved) is None
        assert split_domain_port(host)[0] == f"{resolved}.{BASE}"


valid_subdomains = st.from_regex(SUBDOMAIN_CORE, fullmatch=True).filter(
    lambda s: subdomain_error(s) is None
)


@pytest.mark.slow
@PROPERTY_SETTINGS
@given(
    sub=valid_subdomains,
    flips=st.lists(st.booleans(), min_size=60, max_size=60),
    port=st.one_of(st.none(), st.integers(0, 65535)),
)
def test_property_every_valid_subdomain_resolves_in_any_case_and_port(sub, flips, port):
    host = f"{sub}.{BASE}"
    host = "".join(c.upper() if f else c for c, f in zip(host, flips, strict=False))
    if port is not None:
        host = f"{host}:{port}"
    assert subdomain_from_host(host, BASE) == sub


def test_non_ascii_host_never_resolves():
    assert subdomain_from_host("empresa-\u212a.erp.test", BASE) is None


_DB_ALPHABET = st.sampled_from(
    list("abcxyz0129-AZ_. ") + ["\u212a", "\u0131", "\uff41", "\u0661", "é", "\n", "ß"]
)


@pytest.mark.slow
@pytest.mark.django_db
@PROPERTY_SETTINGS
@given(
    value=st.one_of(
        st.text(alphabet=_DB_ALPHABET, max_size=42),
        valid_subdomains,
        st.sampled_from(["www", "admin", "xn--abc", "a" * 40, "a" * 41]),
    )
)
def test_property_database_check_agrees_with_validate_subdomain(value):
    """La base acepta un subdominio si y solo si la regla de Python lo acepta (el CHECK
    se genera de la misma regla, pero Postgres y Python tienen motores de regex
    distintos: rangos, Unicode y fin de texto)."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO core_company (name, subdomain, tax_id, base_currency, "
                "is_active, created_at) VALUES ('P', %s, '', 'XAF', true, now())",
                [value],
            )
            accepted = True
            transaction.set_rollback(True)
    except (IntegrityError, DataError):
        accepted = False
    assert accepted == (subdomain_error(value) is None), value


# ===================================================== concurrencia y comandos (confirma)


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def committed(django_db_setup, django_db_blocker):
    """Datos confirmados (los hilos y la conexión del dueño no ven la transacción de una
    prueba): nombres únicos y sin borrar (la base de pruebas se destruye al final)."""
    with django_db_blocker.unblock():
        assert connection.settings_dict["NAME"].startswith("test_")
        assert connection.get_autocommit(), "Los datos deben confirmarse."
        yield


@pytest.mark.exclusive
@pytest.mark.no_fiscal_years
def test_concurrent_create_company_with_the_same_subdomain(committed, monkeypatch):
    tag = uuid.uuid4().hex[:10]
    users = [User.objects.create_user(f"carrera-{tag}-{i}@example.com", "x") for i in range(2)]
    subdomain = f"carrera-{tag}"
    barrier = threading.Barrier(2, timeout=10)
    manager = Company.all_objects
    real_create = manager.create

    def create(**kwargs):
        barrier.wait()  # las dos ya pasaron la comprobación de "en uso"
        return real_create(**kwargs)

    monkeypatch.setattr(manager, "create", create)

    def run(i):
        call_command(
            "create_company", f"Carrera {tag} {i}", "--admin-email", users[i].email,
            "--subdomain", subdomain, stdout=io.StringIO(),
        )  # fmt: skip

    t1, o1 = _in_thread(lambda: run(0))
    t2, o2 = _in_thread(lambda: run(1))
    _join(t1, t2)
    monkeypatch.undo()

    assert Company.all_objects.filter(subdomain=subdomain).count() == 1
    errors = [o.get("error") for o in (o1, o2)]
    assert sum(e is None for e in errors) == 1, errors
    failed = next(e for e in errors if e is not None)
    assert isinstance(failed, CommandError), repr(failed)
    assert "en uso" in str(failed)


OWNER_ALIAS = "subdomain_adv_owner"


@pytest.fixture
def owner_alias(committed):
    from tests.conftest import _REAL_DB_NAME

    settings_dict = {
        **copy.deepcopy(connections["default"].settings_dict),
        **settings.TEST_OWNER_DB_CREDENTIALS,
    }
    assert settings_dict["NAME"].startswith("test_") and settings_dict["NAME"] != _REAL_DB_NAME
    conn = DatabaseWrapper(settings_dict, alias=OWNER_ALIAS)
    connections[OWNER_ALIAS] = conn
    try:
        yield OWNER_ALIAS
    finally:
        conn.close()
        del connections[OWNER_ALIAS]


@pytest.mark.no_fiscal_years
def test_changed_subdomain_old_address_dies_and_a_new_owner_of_it_gets_no_old_tokens(
    owner_alias,
):
    """Tras change_company_subdomain: la dirección antigua no resuelve (token, refresh y
    login fallan); el token sigue valiendo en la nueva (mismo cid). Si otra empresa
    recibe después el subdominio liberado, los tokens de la primera no valen en ella."""
    tag = uuid.uuid4().hex[:10]
    old, new = f"viejo-{tag}", f"nuevo-{tag}"
    company = Company.all_objects.create(name=f"Cambia {tag}", subdomain=old)
    user = User.objects.create_user(f"cambia-{tag}@example.com", PASSWORD)
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    old_host, new_host = f"{old}.{settings.TENANT_BASE_DOMAIN}", f"{new}.{BASE}"

    raw = _login_refresh(old_host, user.email)
    access = access_token_for(user, company)
    assert _bearer(access, old_host).get("/api/me/").status_code == 200

    call_command(
        "change_company_subdomain", "--company", str(company.pk), "--subdomain", new,
        "--operator", "soporte@proveedor.example", "--database", owner_alias,
        stdout=io.StringIO(),
    )  # fmt: skip

    assert _bearer(access, old_host).get("/api/me/").status_code == 401
    assert _cookie_post(REFRESH, old_host, raw).status_code == 401
    assert _login(old_host, user.email).status_code == 401
    me = _bearer(access, new_host).get("/api/me/")
    assert me.status_code == 200 and me.json()["company"]["subdomain"] == new

    # Otra empresa con el subdominio liberado: un usuario de las dos no entra con el
    # token de la primera.
    squatter = Company.all_objects.create(name=f"Ocupa {tag}", subdomain=old)
    Membership.objects.create(user=user, company=squatter, role=Role.ADMIN)
    assert _bearer(access, old_host).get("/api/me/").status_code == 401
    assert _cookie_post(REFRESH, old_host, raw).status_code == 401
    assert (
        _bearer(access_token_for(user, squatter), old_host).get("/api/me/").json()["company"]["id"]
        == squatter.pk
    )
    assert company_host(squatter) == old_host
