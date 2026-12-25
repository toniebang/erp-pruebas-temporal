"""Autenticación JWT con el refresh en cookie httpOnly (apps.core.auth, apps.core.views).

Contrato para el frontend:
- login: cuerpo ``{"access"}``; refresh solo en la cookie (``__Host-`` en producción,
  httpOnly, SameSite=Strict, Path=/, sin Domain, Secure salvo en desarrollo, Max-Age
  hasta la caducidad). La sesión es de la empresa del Host (D-111; las pruebas entran
  por ``HOST_A``, la de ``company_a``).
- login: si llega ``Origin``, debe ser un origen permitido (si no, 403).
- refresh y logout: sin cuerpo; exigen ``Origin`` permitido y
  ``X-Requested-With: XMLHttpRequest``. La cookie repetida en la cabecera ``Cookie``:
  refresh 401 y la borra; logout 204, la borra y revoca la sesión de cada valor.
- logout revoca la sesión entera (claim ``sid`` del refresh), también un sucesor recién
  rotado por otra pestaña.
- todas las respuestas de /api/ llevan ``Cache-Control: no-store``.
"""

import re
import time
from datetime import timedelta

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from rest_framework.test import APIClient
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.accounting.services import today as malabo_today
from apps.core.auth import refresh_cookie_max_age
from apps.core.models import Company, Membership, Role, User
from tests.conftest import company_host

from .conftest import HOST_A, HOST_B, ORIGIN_A, PASSWORD

pytestmark = pytest.mark.django_db

LOGIN = "/api/auth/login/"
REFRESH = "/api/auth/refresh/"
LOGOUT = "/api/auth/logout/"
LOGOUT_ALL = "/api/auth/logout-all/"
ORIGIN = ORIGIN_A
CSRF = {"HTTP_ORIGIN": ORIGIN, "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def _name():
    return settings.JWT_REFRESH_COOKIE_NAME


def _login(client, email, password=PASSWORD, **extra):
    return client.post(LOGIN, {"email": email, "password": password}, format="json", **extra)


def _login_refresh(email, password=PASSWORD):
    """Login y devuelve el refresh de la cookie."""
    response = _login(APIClient(HTTP_HOST=HOST_A), email, password)
    assert response.status_code == 200, response.content
    return response.cookies[_name()].value


def _post_with_cookie(url, raw, headers=CSRF, **extra):
    client = APIClient(HTTP_HOST=HOST_A)
    if raw is not None:
        client.cookies[_name()] = raw
    return client.post(url, format="json", **{**headers, **extra})


def _refresh(raw, **extra):
    return _post_with_cookie(REFRESH, raw, **extra)


def _new_refresh(response):
    """Refresh nuevo puesto en la cookie por la respuesta (o None si no la toca)."""
    morsel = response.cookies.get(_name())
    return morsel.value if morsel is not None else None


def _jti(raw):
    return token_backend.decode(raw, verify=False)["jti"]


def _assert_cookie_deleted(response):
    morsel = response.cookies[_name()]
    assert morsel.value == ""
    assert morsel["max-age"] == 0
    assert morsel["path"] == "/"


def test_health_endpoint_is_public():
    response = APIClient(HTTP_HOST=HOST_A).get("/api/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# --------------------------------------------------------------------------- login


def test_login_returns_access_in_body_and_refresh_only_in_cookie(admin_a):
    response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email)
    assert response.status_code == 200
    assert set(response.json()) == {"access"}
    assert "refresh" not in response.content.decode()
    assert "no-store" in response["Cache-Control"]
    raw = response.cookies[_name()].value
    assert token_backend.decode(raw, verify=True)["token_type"] == "refresh"


def test_login_cookie_has_secure_flags(admin_a):
    morsel = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email).cookies[_name()]
    assert morsel["httponly"] is True
    assert morsel["samesite"] == "Strict"
    assert morsel["path"] == "/"
    assert morsel["secure"] is True  # en pruebas como en producción
    assert not morsel["domain"]  # solo el host que la emite
    lifetime = settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds()
    assert lifetime - 5 <= morsel["max-age"] <= lifetime


def test_cookie_secure_flag_follows_setting(admin_a, settings):
    settings.JWT_REFRESH_COOKIE_SECURE = False  # solo desarrollo (HTTP)
    assert not _login(APIClient(HTTP_HOST=HOST_A), admin_a.email).cookies[_name()]["secure"]


def test_cookie_name_is_configurable(admin_a, settings):
    settings.JWT_REFRESH_COOKIE_NAME = "otra_cookie"
    response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email)
    assert "otra_cookie" in response.cookies
    assert _refresh(response.cookies["otra_cookie"].value).status_code == 200


def test_cookie_max_age_is_capped_by_session_max_age(admin_a, settings):
    settings.JWT_SESSION_MAX_AGE = timedelta(hours=2)
    max_age = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email).cookies[_name()]["max-age"]
    assert 7200 - 5 <= max_age <= 7200


def test_failed_login_sets_no_cookie(admin_a):
    response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email, "incorrecta")
    assert response.status_code == 401
    assert _name() not in response.cookies


def test_login_with_wrong_password_is_rejected(admin_a):
    assert _login(APIClient(HTTP_HOST=HOST_A), admin_a.email, "incorrecta").status_code == 401


def test_login_of_inactive_user_is_rejected(make_user):
    user = make_user("baja@example.com", is_active=False)
    assert _login(APIClient(HTTP_HOST=HOST_A), user.email).status_code == 401


def test_protected_endpoint_without_token_returns_401():
    assert APIClient(HTTP_HOST=HOST_A).get("/api/me/").status_code == 401


def test_access_token_works_on_protected_endpoint(admin_a):
    client = APIClient(HTTP_HOST=HOST_A)
    access = _login(client, admin_a.email).json()["access"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get("/api/me/").json()["email"] == admin_a.email


# ------------------------------------------------------------------------------- me


def test_me_returns_user_host_company_and_role_only(admin_a, company_a, company_b, client_for):
    """Contrato de /api/me/ (D-111): el usuario, la empresa del Host y su rol en ella.
    No lista las demás empresas del usuario (cada dirección es una zona aislada)."""
    eur = Company.all_objects.create(name="Bata SL", subdomain="bata-sl", base_currency="EUR")
    Membership.objects.create(user=admin_a, company=eur, role=Role.VIEWER)
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ACCOUNTANT)

    response = client_for(admin_a, HOST_A).get("/api/me/")

    assert response.status_code == 200
    assert response.json() == {
        "id": admin_a.id,
        "email": admin_a.email,
        "full_name": admin_a.full_name,
        "company": {
            "id": company_a.id,
            "name": "Empresa A",
            "subdomain": "empresa-a",
            "base_currency": "XAF",
        },
        "role": "admin",
        "can_view_dashboard": True,  # administrador: siempre
        "two_factor": {
            "enabled": False,
            "required": True,
            "deadline": None,  # el plazo empieza en el primer inicio de sesión
            "setup_required": False,
        },
        "today": malabo_today().isoformat(),
    }
    body = response.content.decode()
    assert "Bata SL" not in body and "Empresa B" not in body


def test_me_on_another_company_host_gives_its_own_company_and_role(
    admin_a, company_a, company_b, client_for
):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.VIEWER)
    body = client_for(admin_a, HOST_B).get("/api/me/").json()
    assert body["company"]["id"] == company_b.id
    assert body["role"] == "viewer"
    assert "Empresa A" not in str(body)


def test_me_today_is_the_server_date_in_malabo(admin_a, client_for):
    """``today`` es la fecha del servidor en Africa/Malabo (la de los servicios y los
    triggers), no la del reloj del sistema en UTC."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT (now() AT TIME ZONE 'Africa/Malabo')::date")
        expected = cursor.fetchone()[0]
    today = client_for(admin_a, HOST_A).get("/api/me/").json()["today"]
    assert today == expected.isoformat()
    assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", today)


@pytest.mark.parametrize("case", ["sin-membresia", "membresia-inactiva", "empresa-inactiva"])
def test_me_without_active_access_to_host_company_is_403(admin_a, company_a, client_for, case):
    from apps.core.tenancy import company_context

    if case == "membresia-inactiva":
        Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    elif case == "empresa-inactiva":
        with company_context(company_a):
            Company.all_objects.filter(pk=company_a.pk).update(is_active=False)
    else:
        Membership.objects.filter(user=admin_a, company=company_a).delete()
    response = client_for(admin_a, HOST_A).get("/api/me/")
    assert response.status_code == 403
    assert response.json() == {"detail": "No tienes acceso a esta empresa."}


def test_me_on_root_domain_is_401(admin_a, client_for):
    assert client_for(admin_a).get("/api/me/").status_code == 401


# ---------------------------------------------------------------------------- refresh


def test_refresh_reads_cookie_rotates_and_sets_new_cookie(admin_a):
    old = _login_refresh(admin_a.email)

    response = _refresh(old)

    assert response.status_code == 200
    assert set(response.json()) == {"access"}
    assert "no-store" in response["Cache-Control"]
    new = _new_refresh(response)
    assert new and new != old
    morsel = response.cookies[_name()]
    assert morsel["httponly"] and morsel["secure"]
    assert morsel["samesite"] == "Strict" and morsel["path"] == "/"
    access = response.json()["access"]
    client = APIClient(HTTP_HOST=HOST_A)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get("/api/me/").status_code == 200
    assert _refresh(new).status_code == 200


def test_refresh_ignores_token_in_body(admin_a):
    """El refresh solo se acepta en la cookie: en el cuerpo no sirve."""
    raw = _login_refresh(admin_a.email)
    client = APIClient(HTTP_HOST=HOST_A)
    response = client.post(REFRESH, {"refresh": raw}, format="json", **CSRF)
    assert response.status_code == 401
    _assert_cookie_deleted(response)


def test_refresh_without_cookie_returns_401(db):
    response = _refresh(None)
    assert response.status_code == 401
    _assert_cookie_deleted(response)


def test_refresh_with_garbage_cookie_returns_401_and_deletes_it(db):
    response = _refresh("no-es-un-token")
    assert response.status_code == 401
    _assert_cookie_deleted(response)


def test_refresh_with_access_token_in_cookie_is_rejected(admin_a):
    access = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email).json()["access"]
    assert _refresh(access).status_code == 401


def test_rotated_cookie_keeps_session_start(admin_a, settings):
    first = _login_refresh(admin_a.email)
    second = _new_refresh(_refresh(first))
    a = token_backend.decode(first, verify=False)
    b = token_backend.decode(second, verify=False)
    assert a["auth_time"] == b["auth_time"]
    assert refresh_cookie_max_age(second) <= settings.JWT_SESSION_MAX_AGE.total_seconds()


# ------------------------------------------------------------------- CSRF / Origin


@pytest.mark.parametrize("url", [REFRESH, LOGOUT])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"},  # sin Origin
        {"HTTP_ORIGIN": ORIGIN},  # sin la cabecera de la aplicación
        {"HTTP_ORIGIN": ORIGIN, "HTTP_X_REQUESTED_WITH": "fetch"},
        {"HTTP_ORIGIN": "https://evil.example", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"},
        {"HTTP_ORIGIN": "null", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"},
        {"HTTP_ORIGIN": "https://empresa-a.erp.test", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"},
        {
            "HTTP_ORIGIN": "http://empresa-a.erp.test.evil",
            "HTTP_X_REQUESTED_WITH": "XMLHttpRequest",
        },
        {"HTTP_ORIGIN": "http://empresa-b.erp.test", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"},
        {"HTTP_ORIGIN": "http://erp.test", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"},
    ],
    ids=[
        "nada",
        "sin-origin",
        "sin-cabecera",
        "cabecera-mal",
        "otro-origen",
        "origin-null",
        "otro-esquema",
        "sufijo",
        "otro-subdominio-de-cliente",
        "dominio-raiz",
    ],
)
def test_cookie_endpoints_reject_cross_site_requests(admin_a, url, headers):
    raw = _login_refresh(admin_a.email)

    response = _post_with_cookie(url, raw, headers=headers)

    assert response.status_code == 403
    assert _name() not in response.cookies  # ni rota ni borra
    assert _refresh(raw).status_code == 200  # el token sigue intacto


def test_trusted_origin_from_settings_is_accepted(admin_a, settings):
    settings.AUTH_TRUSTED_ORIGINS = ["http://localhost:5173"]
    raw = _login_refresh(admin_a.email)
    headers = {"HTTP_ORIGIN": "http://localhost:5173", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
    assert _refresh(raw, **headers).status_code == 200


def test_origin_comparison_is_case_insensitive(admin_a):
    raw = _login_refresh(admin_a.email)
    assert _refresh(raw, HTTP_ORIGIN="HTTP://Empresa-A.ERP.test").status_code == 200


@pytest.mark.parametrize(
    "value", ["http://a.example/", "http://a.example/ruta", "a.example", "ftp://a.example", "*"]
)
def test_invalid_trusted_origins_are_rejected_at_startup(value):
    import importlib

    from django.core.exceptions import ImproperlyConfigured

    base = importlib.import_module("config.settings.base")
    with pytest.raises(ImproperlyConfigured):
        base.trusted_origins("AUTH_TRUSTED_ORIGINS", [value])


def test_production_trusted_origins_must_be_https():
    import importlib

    from django.core.exceptions import ImproperlyConfigured

    base = importlib.import_module("config.settings.base")
    assert base.trusted_origins("X", ["https://app.example.gq"], require_https=True)
    with pytest.raises(ImproperlyConfigured):
        base.trusted_origins("X", ["http://app.example.gq"], require_https=True)


# ------------------------------------------------------- reutilización y gracia


def test_reuse_outside_grace_revokes_all_sessions(admin_a, settings):
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(0)
    first = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))

    response = _refresh(first)  # reutilización: posible robo
    assert response.status_code == 401
    _assert_cookie_deleted(response)
    assert _refresh(rotated).status_code == 401
    assert _refresh(other_session).status_code == 401


def test_reuse_after_grace_expires_revokes_all_sessions(admin_a, settings):
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(seconds=1)
    first = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))

    time.sleep(1.5)

    assert _refresh(first).status_code == 401
    assert _refresh(rotated).status_code == 401
    assert _refresh(other_session).status_code == 401


def test_reuse_within_grace_from_same_client_gives_access_without_rotating(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))
    outstanding = OutstandingToken.objects.filter(user=admin_a).count()

    response = _refresh(first)  # otra pestaña, mismo navegador, a la vez

    assert response.status_code == 200
    assert set(response.json()) == {"access"}
    assert _name() not in response.cookies  # no toca la cookie (ya tiene el sucesor)
    assert OutstandingToken.objects.filter(user=admin_a).count() == outstanding  # sin refresh
    client = APIClient(HTTP_HOST=HOST_A)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
    assert client.get("/api/me/").status_code == 200
    assert _refresh(rotated).status_code == 200  # la sesión sigue viva


def test_reuse_within_grace_from_another_ip_revokes_all(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first, REMOTE_ADDR="10.0.0.1"))

    assert _refresh(first, REMOTE_ADDR="10.0.0.2").status_code == 401
    assert _refresh(rotated, REMOTE_ADDR="10.0.0.1").status_code == 401


def test_reuse_within_grace_from_another_user_agent_revokes_all(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first, HTTP_USER_AGENT="Navegador A"))

    assert _refresh(first, HTTP_USER_AGENT="Navegador B").status_code == 401
    assert _refresh(rotated, HTTP_USER_AGENT="Navegador A").status_code == 401


def test_spoofed_x_forwarded_for_does_not_match_grace_fingerprint(admin_a):
    """Con NUM_PROXIES=0 la huella usa REMOTE_ADDR: falsear X-Forwarded-For no ayuda."""
    first = _login_refresh(admin_a.email)
    _refresh(first, REMOTE_ADDR="10.0.0.1")
    response = _refresh(first, REMOTE_ADDR="10.0.0.2", HTTP_X_FORWARDED_FOR="10.0.0.1")
    assert response.status_code == 401


def test_grace_does_not_survive_logout(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))
    assert _post_with_cookie(LOGOUT, rotated).status_code == 204

    assert _refresh(first).status_code == 401


def test_grace_does_not_survive_logout_all(admin_a, client_for):
    first = _login_refresh(admin_a.email)
    _refresh(first)
    assert client_for(admin_a, HOST_A).post(LOGOUT_ALL).status_code == 204

    assert _refresh(first).status_code == 401


def test_grace_does_not_survive_password_change(admin_a):
    first = _login_refresh(admin_a.email)
    _refresh(first)
    admin_a.set_password("Otra-contraseña-456")
    admin_a.save()

    assert _refresh(first).status_code == 401


def test_grace_respects_session_max_age(admin_a, settings):
    first = _login_refresh(admin_a.email)
    _refresh(first)
    settings.JWT_SESSION_MAX_AGE = timedelta(seconds=-1)

    assert _refresh(first).status_code == 401


def test_grace_respects_inactive_user(admin_a):
    first = _login_refresh(admin_a.email)
    _refresh(first)
    User.objects.filter(pk=admin_a.pk).update(is_active=False)

    assert _refresh(first).status_code == 401


def test_grace_entry_stores_no_token(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))
    entry = cache.get(f"jwt_refresh_grace:{_jti(first)}")
    assert set(entry) == {"fp", "successor"}
    assert entry["successor"] == _jti(rotated)
    assert first not in str(entry) and rotated not in str(entry)


def test_grace_reuse_of_older_token_in_chain_revokes_all(admin_a):
    """Solo el último token rotado tiene gracia: el anterior al anterior no."""
    first = _login_refresh(admin_a.email)
    second = _new_refresh(_refresh(first))
    third = _new_refresh(_refresh(second))

    assert _refresh(first).status_code == 401  # su sucesor (second) ya está revocado
    assert _refresh(third).status_code == 401


def test_invalid_grace_setting_is_rejected_at_startup(monkeypatch):
    import importlib

    from django.core.exceptions import ImproperlyConfigured

    monkeypatch.setenv("JWT_REFRESH_REUSE_GRACE_SECONDS", "61")
    base = importlib.import_module("config.settings.base")
    with pytest.raises(ImproperlyConfigured):
        importlib.reload(base)
    monkeypatch.setenv("JWT_REFRESH_REUSE_GRACE_SECONDS", "10")
    importlib.reload(base)


# ----------------------------------------------------------------------------- logout


def test_logout_revokes_cookie_refresh_and_deletes_cookie(admin_a):
    raw = _login_refresh(admin_a.email)

    response = _post_with_cookie(LOGOUT, raw)

    assert response.status_code == 204
    _assert_cookie_deleted(response)
    assert response.cookies[_name()]["secure"] and response.cookies[_name()]["httponly"]
    assert response.cookies[_name()]["samesite"] == "Strict"
    assert _refresh(raw).status_code == 401


def test_logout_does_not_need_access_token(admin_a):
    raw = _login_refresh(admin_a.email)
    assert _post_with_cookie(LOGOUT, raw).status_code == 204


def test_logout_without_cookie_or_with_invalid_cookie_is_204(db):
    assert _post_with_cookie(LOGOUT, None).status_code == 204
    _assert_cookie_deleted(_post_with_cookie(LOGOUT, "basura"))


def test_logout_with_revoked_cookie_does_not_revoke_all(admin_a):
    first = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    _post_with_cookie(LOGOUT, first)

    assert _post_with_cookie(LOGOUT, first).status_code == 204
    assert _refresh(other_session).status_code == 200


def test_logout_ignores_refresh_in_body(admin_a):
    raw = _login_refresh(admin_a.email)
    client = APIClient(HTTP_HOST=HOST_A)
    assert client.post(LOGOUT, {"refresh": raw}, format="json", **CSRF).status_code == 204
    assert _refresh(raw).status_code == 200


def test_logout_only_revokes_its_own_session(admin_a):
    one = _login_refresh(admin_a.email)
    two = _login_refresh(admin_a.email)
    _post_with_cookie(LOGOUT, one)
    assert _refresh(two).status_code == 200


def test_logout_is_throttled_per_ip(db):
    statuses = [_post_with_cookie(LOGOUT, None).status_code for _ in range(31)]
    assert statuses == [204] * 30 + [429]


def test_logout_all_revokes_every_refresh_token_and_deletes_cookie(admin_a, client_for):
    one = _login_refresh(admin_a.email)
    two = _login_refresh(admin_a.email)

    response = client_for(admin_a, HOST_A).post(LOGOUT_ALL)

    assert response.status_code == 204
    _assert_cookie_deleted(response)
    assert _refresh(one).status_code == 401
    assert _refresh(two).status_code == 401


def test_logout_all_requires_access_token(admin_a):
    raw = _login_refresh(admin_a.email)
    assert _post_with_cookie(LOGOUT_ALL, raw).status_code == 401
    assert _refresh(raw).status_code == 200


# ---------------------------------------------------------------- límites y sesión


def test_login_is_limited_per_account_even_if_ip_changes(admin_a):
    client = APIClient(HTTP_HOST=HOST_A)
    statuses = [
        _login(client, admin_a.email, "mala", REMOTE_ADDR=f"10.0.0.{i}").status_code
        for i in range(6)
    ]
    assert statuses == [401] * 5 + [429]


def test_login_is_limited_per_ip_even_if_email_changes(db):
    client = APIClient(HTTP_HOST=HOST_A)
    statuses = [_login(client, f"u{i}@example.com").status_code for i in range(11)]
    assert statuses == [401] * 10 + [429]


def test_spoofed_x_forwarded_for_does_not_bypass_ip_limit(db):
    client = APIClient(HTTP_HOST=HOST_A)
    statuses = [
        _login(client, f"u{i}@example.com", HTTP_X_FORWARDED_FOR=f"1.2.3.{i}").status_code
        for i in range(11)
    ]
    assert statuses[-1] == 429


def test_refresh_limit_is_independent_from_login_limit(admin_a):
    refresh = _login_refresh(admin_a.email)
    for i in range(10):
        _login(APIClient(HTTP_HOST=HOST_A), f"u{i}@example.com")
    assert _refresh(refresh).status_code == 200


def test_refresh_is_throttled_per_ip_and_failures_count(db):
    statuses = [_refresh("basura").status_code for _ in range(31)]
    assert statuses == [401] * 30 + [429]


def test_throttled_refresh_does_not_delete_cookie(db):
    for _ in range(30):
        _refresh("basura")
    response = _refresh("basura")
    assert response.status_code == 429
    assert _name() not in response.cookies


def test_password_change_invalidates_existing_access_and_refresh(admin_a):
    response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email)
    access, raw = response.json()["access"], response.cookies[_name()].value
    admin_a.set_password("Otra-contraseña-456")
    admin_a.save()

    client = APIClient(HTTP_HOST=HOST_A)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get("/api/me/").status_code == 401
    assert _refresh(raw).status_code == 401


def test_session_cannot_be_extended_beyond_max_age(admin_a, settings):
    refresh = _login_refresh(admin_a.email)
    settings.JWT_SESSION_MAX_AGE = timedelta(seconds=-1)
    response = _refresh(refresh)
    assert response.status_code == 401
    _assert_cookie_deleted(response)


def test_refresh_of_deleted_user_returns_401_not_500(make_user, company_a):
    user = make_user("borrado@example.com")
    membership = Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    refresh = _login_refresh(user.email)
    Membership.objects.filter(pk=membership.pk).delete()
    User.objects.filter(pk=user.pk).delete()
    assert _refresh(refresh).status_code == 401


def test_refresh_of_inactive_user_is_rejected(admin_a):
    refresh = _login_refresh(admin_a.email)
    User.objects.filter(pk=admin_a.pk).update(is_active=False)
    assert _refresh(refresh).status_code == 401


# ------------------------------------------------------------- sesión (claim sid)


def test_refresh_carries_session_id_preserved_on_rotation_but_access_does_not(admin_a):
    response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email)
    first = response.cookies[_name()].value
    second = _new_refresh(_refresh(first))
    sid = token_backend.decode(first, verify=False)["sid"]
    assert sid and token_backend.decode(second, verify=False)["sid"] == sid
    assert "sid" not in token_backend.decode(response.json()["access"], verify=False)
    assert _login_refresh(admin_a.email) != first
    assert token_backend.decode(_login_refresh(admin_a.email), verify=False)["sid"] != sid


def test_logout_with_old_rotated_token_revokes_live_head_of_its_session_only(admin_a, settings):
    """Fuera de la gracia y varias rotaciones después: el logout con cualquier token de
    la sesión revoca su refresh vigente (p. ej. si fue un ladrón quien siguió rotando),
    sin revocar las otras sesiones."""
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(0)
    first = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    third = _new_refresh(_refresh(_new_refresh(_refresh(first))))

    response = _post_with_cookie(LOGOUT, first)

    assert response.status_code == 204
    _assert_cookie_deleted(response)
    # Se comprueba en la lista negra: refrescar con third (gracia 0) sería reutilización.
    assert BlacklistedToken.objects.filter(token__jti=_jti(third)).exists()
    assert not BlacklistedToken.objects.filter(token__jti=_jti(other_session)).exists()
    assert _refresh(other_session).status_code == 200


def test_logout_of_legacy_token_without_session_revokes_grace_successor(admin_a, company_a):
    """Refresh sin claim sid: el logout revoca su sucesor de la entrada de gracia. (Desde
    D-111 todo refresh válido lleva cid y se emite con sid; se conserva la rama.)"""
    from rest_framework_simplejwt.tokens import RefreshToken

    legacy = RefreshToken.for_user(admin_a)
    legacy["auth_time"] = int(time.time())
    legacy["cid"] = company_a.pk
    first = str(legacy)
    rotated = _new_refresh(_refresh(first))
    assert "sid" not in token_backend.decode(rotated, verify=False)

    assert _post_with_cookie(LOGOUT, first).status_code == 204
    assert _refresh(rotated).status_code == 401


def test_refresh_right_after_logout_from_same_client_does_not_revoke_other_sessions(admin_a):
    """Logout y refresh simultáneos de dos pestañas (el logout confirma primero): el
    refresh ve el token revocado, pero no es una reutilización sospechosa: 401 sin
    revocar las demás sesiones."""
    raw = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    assert _post_with_cookie(LOGOUT, raw).status_code == 204

    response = _refresh(raw)

    assert response.status_code == 401
    _assert_cookie_deleted(response)
    assert _refresh(other_session).status_code == 200


def test_reuse_after_logout_from_another_client_still_revokes_all(admin_a):
    raw = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    _post_with_cookie(LOGOUT, raw, REMOTE_ADDR="10.0.0.1")

    assert _refresh(raw, REMOTE_ADDR="10.0.0.2").status_code == 401
    assert _refresh(other_session).status_code == 401  # posible robo: revoca todo


def test_reuse_after_logout_outside_grace_still_revokes_all(admin_a, settings):
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(seconds=1)
    raw = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    _post_with_cookie(LOGOUT, raw)
    time.sleep(1.5)

    assert _refresh(raw).status_code == 401
    assert _refresh(other_session).status_code == 401


def test_logout_closed_marker_stores_no_token_nor_ip(admin_a):
    raw = _login_refresh(admin_a.email)
    _post_with_cookie(LOGOUT, raw, REMOTE_ADDR="10.9.8.7", HTTP_USER_AGENT="Navegador")
    sid = token_backend.decode(raw, verify=False)["sid"]
    marker = cache.get(f"jwt_session_closed:{sid}")
    assert isinstance(marker, str) and len(marker) == 64
    assert "10.9.8.7" not in marker and raw not in marker


# ------------------------------------------------------------ Origin en el login


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "null",
        "",
        "https://empresa-a.erp.test",
        "http://empresa-a.erp.test.evil",
        "http://empresa-a.erp.test/",
        "http://empresa-b.erp.test",
    ],
    ids=["otro-origen", "null", "vacio", "otro-esquema", "sufijo", "barra-final", "otro-cliente"],
)
def test_login_with_foreign_origin_is_403_without_cookie(admin_a, origin):
    response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email, HTTP_ORIGIN=origin)
    assert response.status_code == 403
    assert _name() not in response.cookies
    assert "access" not in response.json()


def test_login_with_own_or_trusted_origin_or_without_origin_works(admin_a, settings):
    settings.AUTH_TRUSTED_ORIGINS = ["http://localhost:5173"]
    for extra in ({"HTTP_ORIGIN": ORIGIN}, {"HTTP_ORIGIN": "HTTP://LOCALHOST:5173"}, {}):
        response = _login(APIClient(HTTP_HOST=HOST_A), admin_a.email, **extra)
        assert response.status_code == 200, extra
        assert _name() in response.cookies


def test_login_origin_rejections_do_not_consume_login_throttle(admin_a):
    for _ in range(15):
        assert (
            _login(
                APIClient(HTTP_HOST=HOST_A), admin_a.email, HTTP_ORIGIN="https://evil.example"
            ).status_code
            == 403
        )
    assert _login(APIClient(HTTP_HOST=HOST_A), admin_a.email).status_code == 200


# -------------------------------------------------------- Cache-Control en /api/


def test_business_responses_are_not_cacheable(admin_a, company_a, client_for):
    client = client_for(admin_a, HOST_A)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    for url in ("/api/me/", "/api/audit-log/", "/api/accounting/accounts/", "/api/health/"):
        response = client.get(url)
        assert response.status_code == 200, url
        assert "no-store" in response["Cache-Control"], url
        assert "private" in response["Cache-Control"], url


def test_api_errors_and_unknown_api_paths_are_not_cacheable(db):
    for response in (
        APIClient(HTTP_HOST=HOST_A).get("/api/me/"),  # 401
        APIClient(HTTP_HOST=HOST_A).get("/api/no-existe/"),  # 404 fuera de DRF
    ):
        assert "no-store" in response["Cache-Control"]


def test_non_api_responses_are_untouched(db):
    assert "Cache-Control" not in APIClient(HTTP_HOST=HOST_A).get("/no-existe/")


# ---------------------------------------------------- huellas con HMAC (B2)


def test_grace_fingerprint_and_email_throttle_key_are_keyed_hmacs(admin_a, settings):
    import hashlib

    from django.test import RequestFactory

    from apps.core.auth import LoginEmailThrottle, client_fingerprint

    request = RequestFactory().post("/", REMOTE_ADDR="10.1.2.3", HTTP_USER_AGENT="UA")
    plain = hashlib.sha256(b"10.1.2.3\nUA").hexdigest()
    fingerprint = client_fingerprint(request)
    assert fingerprint != plain and len(fingerprint) == 64

    def email_key():
        fake = type("R", (), {"data": {"email": " Admin.A@Example.com "}})()
        return LoginEmailThrottle().get_cache_key(fake, None)

    key = email_key()
    assert hashlib.sha256(b"admin.a@example.com").hexdigest() not in key
    assert "admin" not in key.lower()
    settings.SECRET_KEY = "otra-clave-" + "x" * 50
    assert email_key() != key
    assert client_fingerprint(request) != fingerprint


# ------------------------------------------------- nombre de la cookie (B1)


@pytest.mark.parametrize("value", ["erp_refresh", "__Host-erp_refresh", "a", "x-y.z~1"])
def test_valid_refresh_cookie_names(value):
    from config.settings.base import refresh_cookie_name

    assert refresh_cookie_name(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "erp refresh",
        "erp;refresh",
        "erp=refresh",
        '"erp"',
        "erp,refresh",
        "erp/refresh",
        "erp\trefresh",
        "eñe",
        "sessionid",
        "CSRFTOKEN",
        "django_language",
        "__Secure-erp_refresh",
        "__secure-erp_refresh",
        "__host-erp_refresh",
        "__HOST-erp_refresh",
    ],
)
def test_invalid_refresh_cookie_names_are_rejected_at_startup(value):
    from django.core.exceptions import ImproperlyConfigured

    from config.settings.base import refresh_cookie_name

    with pytest.raises(ImproperlyConfigured):
        refresh_cookie_name(value)


# ------------------------------------------- NUM_PROXIES obligatorio en producción


def _import_prod_settings(**env):
    import os
    import subprocess
    import sys
    from pathlib import Path

    environ = {k: v for k, v in os.environ.items() if k != "DJANGO_NUM_PROXIES"}
    environ.update(
        {
            "DJANGO_ALLOWED_HOSTS": ".example.com",
            "TENANT_BASE_DOMAIN": "example.com",
            # Correo obligatorio en producción (invitaciones, D-152).
            "EMAIL_HOST": "smtp.example.com",
            "DEFAULT_FROM_EMAIL": "no-reply@example.com",
            "TWO_FACTOR_ENCRYPTION_KEYS": "A" * 43 + "=",  # clave Fernet de pruebas
            **env,
        }
    )
    code = "from config.settings import prod; print(prod.REST_FRAMEWORK['NUM_PROXIES'])"
    return subprocess.run(  # noqa: S603 (intérprete y código fijos)
        [sys.executable, "-c", code],
        cwd=Path(settings.BASE_DIR),
        env=environ,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_production_requires_num_proxies():
    result = _import_prod_settings()
    assert result.returncode != 0
    assert "DJANGO_NUM_PROXIES" in result.stderr


@pytest.mark.parametrize("value", ["0", "1", "2"])
def test_production_accepts_explicit_num_proxies(value):
    result = _import_prod_settings(DJANGO_NUM_PROXIES=value)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == value


@pytest.mark.parametrize("value", ["-1", "6", "uno", ""])
def test_production_rejects_invalid_num_proxies(value):
    assert _import_prod_settings(DJANGO_NUM_PROXIES=value).returncode != 0
