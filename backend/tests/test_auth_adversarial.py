"""Pruebas adversariales de la autenticación con el refresh en cookie httpOnly
(apps.core.auth, apps.core.views): métodos HTTP, variantes de Origin, cookies raras,
periodo de gracia, borde de la sesión máxima, límites de frecuencia y cabeceras.

Las pruebas marcadas ``xfail(strict=True)`` documentan defectos reales encontrados: deben
fallar hasta que se corrija el código (entonces el xfail estricto obliga a quitar la marca).
"""

import threading
import time
import types
import uuid
from datetime import timedelta

import jwt
import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from rest_framework.test import APIClient
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.core import auth as auth_module
from apps.core.auth import RefreshSerializer
from apps.core.models import Company, Membership, Role, User
from apps.core.views import RefreshView
from tests.conftest import HOST_A, ORIGIN_A

from .accounting.test_concurrency import _in_thread, _join, _sessions_waiting_on_lock, _wait_until
from .conftest import PASSWORD

LOGIN = "/api/auth/login/"
REFRESH = "/api/auth/refresh/"
LOGOUT = "/api/auth/logout/"
LOGOUT_ALL = "/api/auth/logout-all/"
ORIGIN = ORIGIN_A
XRW = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
CSRF = {"HTTP_ORIGIN": ORIGIN, **XRW}


def _name():
    return settings.JWT_REFRESH_COOKIE_NAME


@pytest.fixture
def admin_b(admin_b, company_a):
    """En este módulo admin_b es también miembro de company_a: las pruebas con la cookie de
    otro usuario (o de un atacante) son en el mismo Host (D-111)."""
    Membership.objects.create(user=admin_b, company=company_a, role=Role.ADMIN)
    return admin_b


def _login(email, password=PASSWORD, client=None, **extra):
    client = client or APIClient(HTTP_HOST=HOST_A)
    return client.post(LOGIN, {"email": email, "password": password}, format="json", **extra)


def _login_refresh(email, password=PASSWORD):
    response = _login(email, password)
    assert response.status_code == 200, response.content
    return response.cookies[_name()].value


def _post(url, raw, headers=CSRF, method="post", **extra):
    client = APIClient(HTTP_HOST=HOST_A)
    if raw is not None:
        client.cookies[_name()] = raw
    return getattr(client, method)(url, **{**headers, **extra})


def _refresh(raw, **extra):
    return _post(REFRESH, raw, **extra)


def _new_refresh(response):
    morsel = response.cookies.get(_name())
    return morsel.value if morsel is not None else None


def _me(access):
    client = APIClient(HTTP_HOST=HOST_A)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return client.get("/api/me/")


def _outstanding(user):
    return OutstandingToken.objects.filter(user=user).count()


# ===================================================================== métodos HTTP


@pytest.mark.django_db
@pytest.mark.parametrize("url", [REFRESH, LOGOUT])
@pytest.mark.parametrize("method", ["get", "put", "patch", "delete", "head"])
def test_cookie_endpoints_only_act_on_post(admin_a, url, method):
    """Con las cabeceras anti-CSRF correctas, un método distinto de POST da 405: ni
    rota, ni revoca, ni borra la cookie."""
    raw = _login_refresh(admin_a.email)
    before = _outstanding(admin_a)

    response = _post(url, raw, method=method)

    assert response.status_code == 405
    assert _name() not in response.cookies
    assert _outstanding(admin_a) == before
    assert _refresh(raw).status_code == 200  # el token seguía intacto


@pytest.mark.django_db
@pytest.mark.parametrize("url", [REFRESH, LOGOUT])
def test_cookie_endpoints_options_neither_rotates_nor_revokes(admin_a, url):
    raw = _login_refresh(admin_a.email)
    before = _outstanding(admin_a)

    response = _post(url, raw, method="options")

    assert response.status_code in (200, 403, 405)
    assert _name() not in response.cookies
    assert raw not in response.content.decode()
    assert _outstanding(admin_a) == before
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("url", [REFRESH, LOGOUT])
@pytest.mark.parametrize("method", ["get", "put", "delete"])
def test_cookie_endpoints_non_post_without_csrf_headers_are_rejected(admin_a, url, method):
    raw = _login_refresh(admin_a.email)
    response = _post(url, raw, headers={}, method=method)
    assert response.status_code in (403, 405)
    assert _name() not in response.cookies
    assert _refresh(raw).status_code == 200


# ========================================================================== Origin


@pytest.mark.django_db
@pytest.mark.parametrize("url", [REFRESH, LOGOUT])
@pytest.mark.parametrize(
    "origin",
    [
        "http://empresa-a.erp.test/",  # barra final
        "http://empresa-a.erp.test:80",  # puerto por defecto explícito (un navegador no lo envía)
        "http://empresa-a.erp.test:8000",  # otro puerto
        " http://empresa-a.erp.test",  # espacio delante
        "http://empresa-a.erp.test ",  # espacio detrás
        "http://empresa-a.erp.test, https://evil.example",  # dos cabeceras Origin combinadas
        "https://evil.example, http://empresa-a.erp.test",
        "http://empresa-a.erp.test.",  # punto final
        "http://empresa-a.erp.test@evil.example",
        "http://evil.example/http://empresa-a.erp.test",
        "",
        "null",
    ],
    ids=[
        "barra-final",
        "puerto-80",
        "otro-puerto",
        "espacio-delante",
        "espacio-detras",
        "dos-origin-propio-primero",
        "dos-origin-ajeno-primero",
        "punto-final",
        "userinfo",
        "ruta",
        "vacio",
        "null",
    ],
)
def test_cookie_endpoints_reject_origin_variants(admin_a, url, origin):
    raw = _login_refresh(admin_a.email)

    response = _post(url, raw, headers={"HTTP_ORIGIN": origin, **XRW})

    assert response.status_code == 403
    assert _name() not in response.cookies
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["xmlhttprequest", "XMLHTTPREQUEST", " XMLHttpRequest", "1"])
def test_requested_with_header_must_match_exactly(admin_a, value):
    raw = _login_refresh(admin_a.email)
    response = _refresh(raw, HTTP_X_REQUESTED_WITH=value)
    assert response.status_code == 403
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
def test_referer_without_origin_is_not_enough(admin_a):
    raw = _login_refresh(admin_a.email)
    response = _refresh(raw, headers=XRW, HTTP_REFERER="http://empresa-a.erp.test/app")
    assert response.status_code == 403


@pytest.mark.django_db
def test_own_origin_with_non_default_port_matches_host_with_port(admin_a):
    raw = _login_refresh(admin_a.email)
    response = _refresh(
        raw,
        headers={"HTTP_ORIGIN": "http://empresa-a.erp.test:8000", **XRW},
        HTTP_HOST="empresa-a.erp.test:8000",
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_spoofed_host_matching_spoofed_origin_is_rejected(admin_a):
    """El origen propio sale del Host validado contra ALLOWED_HOSTS: un Host ajeno da 400
    y no rota el token."""
    raw = _login_refresh(admin_a.email)
    before = _outstanding(admin_a)

    response = _refresh(
        raw, headers={"HTTP_ORIGIN": "http://evil.example", **XRW}, HTTP_HOST="evil.example"
    )

    assert response.status_code == 400
    assert _name() not in response.cookies
    assert _outstanding(admin_a) == before


@pytest.mark.django_db
def test_trusted_origin_with_other_case_is_accepted_but_other_port_is_not(admin_a, settings):
    settings.AUTH_TRUSTED_ORIGINS = ["http://localhost:5173"]
    raw = _login_refresh(admin_a.email)
    ok = _refresh(raw, headers={"HTTP_ORIGIN": "HTTP://LOCALHOST:5173", **XRW})
    assert ok.status_code == 200
    bad = _refresh(_new_refresh(ok), headers={"HTTP_ORIGIN": "http://localhost:5174", **XRW})
    assert bad.status_code == 403


# ========================================================================== cookies


@pytest.mark.django_db
def test_duplicate_refresh_cookies_rotate_at_most_once_and_never_500(admin_a):
    """Dos cookies con el mismo nombre (p. ej. otra con Path=/ inyectada desde un
    subdominio): Django usa una sola (la última). Nunca rota dos tokens ni da 500."""
    raw = _login_refresh(admin_a.email)
    before = _outstanding(admin_a)

    for header in (f"{_name()}=basura; {_name()}={raw}", f"{_name()}={raw}; {_name()}=basura"):
        response = APIClient(HTTP_HOST=HOST_A).post(REFRESH, HTTP_COOKIE=header, **CSRF)
        assert response.status_code in (200, 401)

    assert _outstanding(admin_a) <= before + 1


@pytest.mark.django_db
def test_cookie_of_another_user_refreshes_that_user_only(admin_a, admin_b):
    raw_b = _login_refresh(admin_b.email)

    response = _refresh(raw_b)

    assert response.status_code == 200
    assert _me(response.json()["access"]).json()["email"] == admin_b.email


@pytest.mark.django_db
def test_access_token_in_cookie_on_logout_revokes_nothing(admin_a):
    response = _login(admin_a.email)
    access, raw = response.json()["access"], response.cookies[_name()].value

    assert _post(LOGOUT, access).status_code == 204
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value",
    [
        "a" * 65536,
        "x.y.z" * 5000,
        "eyJhbGciOiJIUzI1NiJ9." * 3,
        '"comillas"',
        "%00%ff",
        "..",
    ],
    ids=["enorme", "puntos", "cabecera-sola", "comillas", "percent", "puntos-solos"],
)
def test_garbage_cookie_gives_401_not_500(db, value):
    response = _refresh(value)
    assert response.status_code == 401
    assert _post(LOGOUT, value).status_code == 204


@pytest.mark.django_db
def test_non_ascii_cookie_bytes_give_401_not_500(db):
    """Un servidor WSGI entrega la cabecera Cookie decodificada en latin-1: bytes UTF-8
    no ASCII (o inválidos) en la cookie no deben dar 500."""
    for raw_bytes in ("ñandú-€-漢字".encode(), bytes([0xFF, 0xFE, 0x80])):
        header = f"{_name()}=" + raw_bytes.decode("latin-1")
        assert (
            APIClient(HTTP_HOST=HOST_A).post(REFRESH, HTTP_COOKIE=header, **CSRF).status_code == 401
        )
        assert (
            APIClient(HTTP_HOST=HOST_A).post(LOGOUT, HTTP_COOKIE=header, **CSRF).status_code == 204
        )


@pytest.mark.django_db
def test_unsigned_alg_none_refresh_is_rejected_and_revokes_nothing(admin_a):
    raw = _login_refresh(admin_a.email)
    payload = token_backend.decode(raw, verify=False)
    forged = jwt.encode(payload, key=None, algorithm="none")

    assert _refresh(forged).status_code == 401
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
def test_forged_reuse_of_rotated_jti_does_not_revoke_victim_sessions(admin_a):
    """Un token con el jti de uno ya rotado pero firmado con otra clave no debe disparar
    la revocación de todas las sesiones de la víctima (sería un DoS sin conocer la
    clave)."""
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first, REMOTE_ADDR="10.0.0.1"))
    payload = token_backend.decode(first, verify=False)
    forged = jwt.encode(payload, key="otra-clave-de-al-menos-32-bytes-xxxxxx", algorithm="HS256")

    assert _refresh(forged, REMOTE_ADDR="10.9.9.9").status_code == 401
    assert _refresh(rotated, REMOTE_ADDR="10.0.0.1").status_code == 200


@pytest.mark.django_db
def test_expired_rotated_token_reuse_does_not_revoke_all(admin_a, settings):
    """Un refresh rotado y además caducado no pasa la firma/caducidad: no se trata como
    reutilización (no revoca), solo 401."""
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(0)
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))
    payload = token_backend.decode(first, verify=False)
    payload["exp"] = int(time.time()) - 10
    expired = token_backend.encode(payload)

    assert _refresh(expired).status_code == 401
    assert _refresh(rotated).status_code == 200


@pytest.mark.django_db
def test_stale_authorization_header_does_not_break_refresh(admin_a):
    """El frontend puede enviar un Bearer caducado o basura: refresh no autentica con
    él, ni lo rechaza ni borra la cookie."""
    raw = _login_refresh(admin_a.email)
    response = _refresh(raw, HTTP_AUTHORIZATION="Bearer basura")
    assert response.status_code == 200
    assert _new_refresh(response)


# ============================================================ periodo de gracia


@pytest.mark.django_db
def test_grace_reused_twice_gives_two_accesses_without_new_refresh(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))
    count = _outstanding(admin_a)

    one, two = _refresh(first), _refresh(first)

    assert one.status_code == 200 and two.status_code == 200
    assert _name() not in one.cookies and _name() not in two.cookies
    assert _outstanding(admin_a) == count
    assert _refresh(rotated).status_code == 200


@pytest.mark.django_db
def test_grace_after_successor_rotated_again_revokes_all(admin_a):
    first = _login_refresh(admin_a.email)
    other = _login_refresh(admin_a.email)
    second = _new_refresh(_refresh(first))
    assert _refresh(first).status_code == 200  # gracia
    third = _new_refresh(_refresh(second))

    assert _refresh(first).status_code == 401  # sucesor revocado: reutilización
    assert _refresh(third).status_code == 401
    assert _refresh(other).status_code == 401


@pytest.mark.django_db
def test_grace_access_does_not_bypass_membership_revocation(admin_a, company_a):
    """El refresh (también por la vía de gracia) comprueba la membresía en la empresa del
    host: tras revocarla no hay access nuevo (401). Antes era 200 con un access que luego
    no veía la empresa; cambió con la corrección B2 (refresh comprueba el acceso)."""
    first = _login_refresh(admin_a.email)
    second = _refresh(first)
    assert second.status_code == 200
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)

    assert _refresh(first).status_code == 401
    # La sesión queda revocada: tampoco vale el refresh vigente si se reactiva el acceso.
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=True)
    assert _refresh(_new_refresh(second)).status_code == 401


@pytest.mark.django_db
def test_grace_after_user_deleted_is_401_not_500(make_user, company_a):
    user = make_user("gracia-borrado@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    first = _login_refresh(user.email)
    _refresh(first)
    Membership.objects.filter(user=user).delete()
    User.objects.filter(pk=user.pk).delete()
    assert _refresh(first).status_code == 401


@pytest.mark.django_db
def test_grace_after_password_change_and_back_is_still_rejected(admin_a):
    """El hash de la contraseña lleva sal: volver a poner la misma contraseña también
    invalida los tokens anteriores."""
    first = _login_refresh(admin_a.email)
    _refresh(first)
    admin_a.set_password(PASSWORD)
    admin_a.save()
    assert _refresh(first).status_code == 401


@pytest.mark.django_db
def test_grace_disabled_with_zero_revokes_on_first_reuse(admin_a, settings):
    settings.JWT_REFRESH_REUSE_GRACE = timedelta(0)
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))
    jti = token_backend.decode(first, verify=False)["jti"]
    assert cache.get(f"jwt_refresh_grace:{jti}") is None
    assert _refresh(first).status_code == 401
    assert _refresh(rotated).status_code == 401


@pytest.mark.django_db
def test_grace_without_user_agent_must_match_absent_user_agent(admin_a):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))  # sin User-Agent
    assert _refresh(first, HTTP_USER_AGENT="Mozilla").status_code == 401
    assert _refresh(rotated).status_code == 401


@pytest.mark.django_db
def test_logout_with_just_rotated_token_also_revokes_its_successor(admin_a):
    """Si otra pestaña rota el token mientras esta cierra sesión (el logout no va bajo el
    Web Lock del refresh), el navegador puede acabar con la cookie del sucesor: el
    logout revoca también el sucesor para que la sesión no siga viva."""
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))  # otra pestaña rota; su respuesta aún no llegó

    assert _post(LOGOUT, first).status_code == 204  # esta pestaña cierra sesión con el viejo

    assert _refresh(rotated).status_code == 401


# ============================================================ sesión máxima (borde)


def _frozen_time(monkeypatch, at):
    monkeypatch.setattr(auth_module, "time", types.SimpleNamespace(time=lambda: at))


@pytest.mark.django_db
def test_session_max_age_exact_edge(admin_a, settings, monkeypatch):
    """Justo en auth_time + máximo la sesión vale; un segundo después, no. En el borde la
    cookie nueva sale con Max-Age 0: nunca dura más que la sesión."""
    raw = _login_refresh(admin_a.email)
    auth_time = token_backend.decode(raw, verify=False)["auth_time"]
    settings.JWT_SESSION_MAX_AGE = timedelta(hours=1)

    _frozen_time(monkeypatch, auth_time + 3600)
    at_edge = _refresh(raw)
    assert at_edge.status_code == 200
    assert at_edge.cookies[_name()]["max-age"] == 0

    _frozen_time(monkeypatch, auth_time + 3601)
    assert _refresh(_new_refresh(at_edge)).status_code == 401


@pytest.mark.django_db
def test_cookie_max_age_never_exceeds_remaining_session(admin_a, settings, monkeypatch):
    raw = _login_refresh(admin_a.email)
    auth_time = token_backend.decode(raw, verify=False)["auth_time"]
    settings.JWT_SESSION_MAX_AGE = timedelta(hours=1)
    _frozen_time(monkeypatch, auth_time + 3000)

    response = _refresh(raw)

    assert response.status_code == 200
    assert response.cookies[_name()]["max-age"] <= 600


# ======================================================= límites con la cookie


@pytest.mark.django_db
def test_throttled_refresh_with_valid_cookie_does_not_rotate_or_delete(admin_a):
    raw = _login_refresh(admin_a.email)
    for _ in range(30):
        _refresh("basura")
    before = _outstanding(admin_a)

    response = _refresh(raw)

    assert response.status_code == 429
    assert _name() not in response.cookies
    assert _outstanding(admin_a) == before
    assert raw not in response.content.decode()
    cache.clear()
    assert _refresh(raw).status_code == 200  # el 429 no lo consumió


@pytest.mark.django_db
def test_throttled_logout_does_not_revoke(admin_a):
    raw = _login_refresh(admin_a.email)
    for _ in range(30):
        _post(LOGOUT, None)

    response = _post(LOGOUT, raw)

    assert response.status_code == 429
    cache.clear()
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
def test_csrf_rejections_do_not_consume_refresh_throttle(admin_a):
    raw = _login_refresh(admin_a.email)
    for _ in range(40):
        assert _refresh(raw, headers={}).status_code == 403
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
def test_refresh_throttle_is_per_ip(admin_a):
    for _ in range(30):
        _refresh("basura", REMOTE_ADDR="10.1.1.1")
    raw = _login_refresh(admin_a.email)
    assert _refresh("basura", REMOTE_ADDR="10.1.1.1").status_code == 429
    assert _refresh(raw, REMOTE_ADDR="10.1.1.2").status_code == 200


# ============================================================== logout-all


@pytest.mark.django_db
def test_logout_all_then_refresh_and_grace_fail_but_login_works_again(admin_a, client_for):
    first = _login_refresh(admin_a.email)
    rotated = _new_refresh(_refresh(first))

    assert client_for(admin_a, HOST_A).post(LOGOUT_ALL).status_code == 204

    assert _refresh(rotated).status_code == 401
    assert _refresh(first).status_code == 401  # tampoco por la gracia
    assert _refresh(_login_refresh(admin_a.email)).status_code == 200


@pytest.mark.django_db
def test_logout_all_only_affects_its_own_user(admin_a, admin_b, client_for):
    raw_b = _login_refresh(admin_b.email)
    assert client_for(admin_a, HOST_A).post(LOGOUT_ALL).status_code == 204
    assert _refresh(raw_b).status_code == 200


@pytest.mark.django_db
def test_logout_all_ignores_cookie_of_another_user(admin_a, admin_b, client_for):
    raw_b = _login_refresh(admin_b.email)
    client = client_for(admin_a, HOST_A)
    client.cookies[_name()] = raw_b
    assert client.post(LOGOUT_ALL).status_code == 204
    assert _refresh(raw_b).status_code == 200


# =========================================== el refresh nunca va en el cuerpo


def _all_auth_responses(admin_a, client_for):
    """Respuestas de todos los caminos de los endpoints de autenticación."""
    login = _login(admin_a.email)
    raw = login.cookies[_name()].value
    rotated_resp = _refresh(raw)
    rotated = _new_refresh(rotated_resp)
    responses = {
        "login-200": login,
        "login-401": _login(admin_a.email, "mala"),
        "login-400": APIClient(HTTP_HOST=HOST_A).post(LOGIN, {}, format="json"),
        "refresh-200": rotated_resp,
        "refresh-gracia-200": _refresh(raw),
        "refresh-401": _refresh("basura"),
        "refresh-403": _refresh(rotated, headers={}),
        "refresh-405": _post(REFRESH, rotated, method="get"),
        "logout-204": _post(LOGOUT, _login_refresh(admin_a.email)),
        "logout-403": _post(LOGOUT, rotated, headers={}),
        "logout-all-204": client_for(admin_a, HOST_A).post(LOGOUT_ALL),
        "logout-all-401": _post(LOGOUT_ALL, rotated),
    }
    for _ in range(31):
        last = _refresh("basura", REMOTE_ADDR="10.7.7.7")
    responses["refresh-429"] = last
    return responses, (raw, rotated)


@pytest.mark.django_db
def test_no_auth_response_contains_a_refresh_token_in_body(admin_a, client_for):
    responses, raws = _all_auth_responses(admin_a, client_for)
    for name, response in responses.items():
        body = response.content.decode()
        assert '"refresh"' not in body, name
        for raw in raws:
            assert raw not in body, name
        if body.startswith("{") and "access" in body:
            access = response.json()["access"]
            assert token_backend.decode(access, verify=False)["token_type"] == "access", name


@pytest.mark.django_db
def test_token_bearing_auth_responses_are_not_cacheable(admin_a, client_for):
    responses, _ = _all_auth_responses(admin_a, client_for)
    for name in ("login-200", "refresh-200", "refresh-gracia-200"):
        assert "no-store" in responses[name].get("Cache-Control", ""), name


@pytest.mark.django_db
def test_every_auth_response_has_cache_control_no_store(admin_a, client_for):
    responses, _ = _all_auth_responses(admin_a, client_for)
    missing = [n for n, r in responses.items() if "no-store" not in r.get("Cache-Control", "")]
    assert missing == []


# ============================================================ CSRF del login


@pytest.mark.django_db
@pytest.mark.parametrize(
    "kind", ["multipart", "urlencoded", "text-plain"], ids=["multipart", "urlencoded", "text"]
)
@pytest.mark.parametrize(
    ("origin", "expected"),
    [({"HTTP_ORIGIN": "https://evil.example"}, 403), ({}, 415), ({"HTTP_ORIGIN": ORIGIN}, 415)],
    ids=["otro-origen", "sin-origin", "origen-propio"],
)
def test_login_only_accepts_json_so_cross_site_forms_cannot_set_cookie(
    admin_a, kind, origin, expected
):
    """Login CSRF: un <form> de otra página solo puede enviar multipart, urlencoded o
    text/plain. Desde otro origen se rechaza ya por ``Origin`` (403); y aunque no la
    enviara, el login solo admite JSON (que desde otro origen exige una petición previa
    CORS que no se autoriza): 415. En ningún caso hay cookie."""
    client = APIClient(HTTP_HOST=HOST_A)
    body = {"email": admin_a.email, "password": PASSWORD}
    if kind == "multipart":
        response = client.post(LOGIN, body, **origin)
    elif kind == "urlencoded":
        response = client.post(
            LOGIN,
            f"email={admin_a.email}&password={PASSWORD}",
            content_type="application/x-www-form-urlencoded",
            **origin,
        )
    else:
        import json

        response = client.post(LOGIN, json.dumps(body), content_type="text/plain", **origin)
    assert response.status_code == expected
    assert _name() not in response.cookies


# ======================================================= concurrencia: tres pestañas


@pytest.fixture
def unblocked(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "La prueba debe confirmar sus datos."
        yield


def test_three_concurrent_refreshes_rotate_once_and_two_get_grace(unblocked, monkeypatch):
    """Tres pestañas refrescan a la vez con el mismo token: una rota y las otras dos,
    que esperan en el FOR UPDATE, reciben solo un access (gracia). Una sola rotación y la
    sesión sigue viva."""
    monkeypatch.setattr(RefreshView, "throttle_classes", [])
    tag = uuid.uuid4().hex[:10]
    email = f"refresh3-{tag}@example.com"
    user = User.objects.create_user(email, PASSWORD)
    # Datos confirmados: empresa propia con subdominio único (D-111).
    company = Company.all_objects.create(name=f"Tres pestañas {tag}", subdomain=f"r3-{tag}")
    Membership.objects.create(user=user, company=company, role=Role.VIEWER)
    host = f"{company.subdomain}.{settings.TENANT_BASE_DOMAIN}"
    on_host = {"headers": {"HTTP_ORIGIN": f"http://{host}", **XRW}, "HTTP_HOST": host}
    login = _login(email, HTTP_HOST=host)
    assert login.status_code == 200, login.content
    raw = login.cookies[_name()].value

    reached, release = threading.Event(), threading.Event()
    holder, guard = {}, threading.Lock()
    original = RefreshSerializer._remember_rotation

    def paused(self, old_jti, new_raw):
        original(self, old_jti, new_raw)
        with guard:
            first_to_rotate = not holder
            holder["paused"] = True
        if first_to_rotate:
            reached.set()
            assert release.wait(30)

    monkeypatch.setattr(RefreshSerializer, "_remember_rotation", paused)

    first, out1 = _in_thread(lambda: _refresh(raw, **on_host))
    try:
        assert reached.wait(30)
        second, out2 = _in_thread(lambda: _refresh(raw, **on_host))
        third, out3 = _in_thread(lambda: _refresh(raw, **on_host))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 2), (
            "Las otras dos peticiones no esperaron al bloqueo."
        )
    finally:
        release.set()
    _join(first, second, third)

    outs = [out1, out2, out3]
    assert all("error" not in o for o in outs), outs
    responses = [o["value"] for o in outs]
    assert [r.status_code for r in responses] == [200, 200, 200]
    with_cookie = [r for r in responses if _name() in r.cookies]
    assert len(with_cookie) == 1
    assert OutstandingToken.objects.filter(user=user).count() == 2
    assert _refresh(with_cookie[0].cookies[_name()].value, **on_host).status_code == 200


# ================================================= cookie del refresh duplicada (B1)


def _with_cookie_header(url, header, **extra):
    return APIClient(HTTP_HOST=HOST_A).post(url, HTTP_COOKIE=header, **{**CSRF, **extra})


def _assert_deleted(response):
    morsel = response.cookies[_name()]
    assert morsel.value == "" and morsel["max-age"] == 0
    assert morsel["path"] == "/"


@pytest.mark.django_db
@pytest.mark.parametrize("planted_first", [False, True], ids=["propia-primero", "ajena-primero"])
def test_refresh_with_duplicate_cookie_is_401_deletes_and_neither_rotates_nor_revokes(
    admin_a, admin_b, planted_first
):
    """Fijación de sesión: otra cookie con el mismo nombre (Path=/ o Domain del dominio
    padre, inyectada desde un subdominio) llega junto a la propia. Django se quedaría con
    la última: podría usar la del atacante. Con dos valores, 401 y se borra la propia."""
    raw = _login_refresh(admin_a.email)
    planted = _login_refresh(admin_b.email)  # cuenta del atacante
    before_a, before_b = _outstanding(admin_a), _outstanding(admin_b)
    pair = [f"{_name()}={planted}", f"{_name()}={raw}"]
    header = "; ".join(pair if planted_first else reversed(pair))

    response = _with_cookie_header(REFRESH, header)

    assert response.status_code == 401
    assert "access" not in response.json()
    _assert_deleted(response)
    assert (_outstanding(admin_a), _outstanding(admin_b)) == (before_a, before_b)
    assert _refresh(raw).status_code == 200  # ni rotado ni revocado
    assert _refresh(planted).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "header",
    [
        "{n}={raw}; {n}={raw}",  # el mismo valor dos veces
        "{n}={raw}; {n}=",  # una vacía
        "{n}={raw};{n}=basura",  # sin espacio
        " {n} ={raw}; {n}= basura ",  # espacios alrededor (Django los recorta)
    ],
    ids=["mismo-valor", "vacia", "sin-espacio", "espacios"],
)
def test_refresh_with_any_repeated_cookie_name_is_401(admin_a, header):
    raw = _login_refresh(admin_a.email)
    response = _with_cookie_header(REFRESH, header.format(n=_name(), raw=raw))
    assert response.status_code == 401
    _assert_deleted(response)


@pytest.mark.django_db
def test_other_cookies_and_similar_names_are_not_duplicates(admin_a):
    raw = _login_refresh(admin_a.email)
    header = (
        f"sessionid=x; {_name()}2=y; x{_name()}=z; {_name()}={raw}; csrftoken=w; otra={_name()}=v"
    )
    response = _with_cookie_header(REFRESH, header)
    assert response.status_code == 200
    assert _new_refresh(response)


@pytest.mark.django_db
def test_logout_with_duplicate_cookie_revokes_every_session_and_deletes(admin_a, admin_b):
    """Logout con la cookie repetida: 204, borra la propia y revoca la sesión de cada
    valor, también la de la cookie inyectada (que si no seguiría en el navegador y el
    siguiente refresh la usaría). No toca las demás sesiones."""
    raw = _login_refresh(admin_a.email)
    other_session = _login_refresh(admin_a.email)
    planted = _login_refresh(admin_b.email)

    response = _with_cookie_header(LOGOUT, f"{_name()}={raw}; {_name()}={planted}")

    assert response.status_code == 204
    _assert_deleted(response)
    assert _refresh(raw).status_code == 401
    assert _refresh(planted).status_code == 401
    assert _refresh(other_session).status_code == 200


@pytest.mark.django_db
def test_logout_with_duplicate_garbage_cookies_is_204(admin_a):
    raw = _login_refresh(admin_a.email)
    header = "; ".join([f"{_name()}=basura{i}" for i in range(20)] + [f"{_name()}=x"])
    response = _with_cookie_header(LOGOUT, header)
    assert response.status_code == 204
    _assert_deleted(response)
    assert _refresh(raw).status_code == 200


@pytest.mark.django_db
def test_duplicate_cookie_check_runs_after_csrf_check(admin_a):
    raw = _login_refresh(admin_a.email)
    header = f"{_name()}={raw}; {_name()}={raw}"
    for url in (REFRESH, LOGOUT):
        response = APIClient(HTTP_HOST=HOST_A).post(
            url, HTTP_COOKIE=header, HTTP_ORIGIN="https://evil.example"
        )
        assert response.status_code == 403
        assert _name() not in response.cookies
    assert _refresh(raw).status_code == 200
