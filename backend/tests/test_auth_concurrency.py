"""Refresh concurrentes con el mismo token (dos pestañas a la vez), con transacciones
reales en hilos (mismo esquema que tests/accounting/test_concurrency.py: datos
confirmados con nombres únicos; la base de pruebas se destruye al final).

La primera petición bloquea la fila del token en OutstandingToken (FOR UPDATE), lo rota y,
antes de confirmar, se detiene. La segunda espera en ese bloqueo; cuando la primera
confirma, ve el token revocado y la entrada de gracia: recibe un access sin refresh nuevo
y no revoca las sesiones. Sin el bloqueo, las dos rotarían (dos cadenas de refresh).

Los límites de frecuencia se desactivan: su contador por IP (fila de la caché en Postgres)
también haría esperar a la segunda petición desde la misma IP y ocultaría si el bloqueo
del token funciona.
"""

import threading
import uuid

import pytest
from django.conf import settings
from django.db import connection
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.core import views as core_views
from apps.core.auth import RefreshSerializer
from apps.core.models import Company, Membership, Role, User
from apps.core.views import LogoutView, RefreshView

from .accounting.test_concurrency import _in_thread, _join, _sessions_waiting_on_lock, _wait_until

PASSWORD = "Contraseña-segura-123"
# Empresa propia, confirmada (estas pruebas confirman sus datos): las sesiones son de la
# empresa del Host (D-111). Se crea una vez por módulo, con subdominio único.
_COMPANY: dict = {}


def _host():
    return f"{_COMPANY['company'].subdomain}.{settings.TENANT_BASE_DOMAIN}"


def _csrf():
    return {"HTTP_ORIGIN": f"http://{_host()}", "HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def _member(user):
    Membership.objects.create(user=user, company=_COMPANY["company"], role=Role.VIEWER)
    return user


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def unblocked(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "La prueba debe confirmar sus datos."
        if "company" not in _COMPANY:
            tag = uuid.uuid4().hex[:10]
            _COMPANY["company"] = Company.all_objects.create(
                name=f"Sesiones {tag}", subdomain=f"sesiones-{tag}"
            )
        yield


def _refresh(raw, ip="127.0.0.1"):
    client = APIClient(HTTP_HOST=_host())
    client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = raw
    return client.post("/api/auth/refresh/", format="json", REMOTE_ADDR=ip, **_csrf())


def _race(monkeypatch, second_ip):
    """Dos refresh con el mismo token; la segunda llega mientras la primera, ya rotado el
    token, no ha confirmado. Devuelve (usuario, respuesta 1, respuesta 2)."""
    monkeypatch.setattr(RefreshView, "throttle_classes", [])
    email = f"refresh-{uuid.uuid4().hex[:10]}@example.com"
    user = _member(User.objects.create_user(email, PASSWORD))
    login = APIClient(HTTP_HOST=_host()).post(
        "/api/auth/login/", {"email": email, "password": PASSWORD}, format="json"
    )
    raw = login.cookies[settings.JWT_REFRESH_COOKIE_NAME].value

    reached, release = threading.Event(), threading.Event()
    holder, guard = {}, threading.Lock()
    original = RefreshSerializer._remember_rotation

    def paused(self, old_jti, new_raw):
        original(self, old_jti, new_raw)
        with guard:
            first_to_rotate = not holder
            holder["paused"] = True
        if first_to_rotate:  # solo se detiene la primera petición que rota
            reached.set()
            assert release.wait(30)

    monkeypatch.setattr(RefreshSerializer, "_remember_rotation", paused)

    first, first_out = _in_thread(lambda: _refresh(raw))
    try:
        assert reached.wait(30), "La primera petición no llegó a rotar."
        second, second_out = _in_thread(lambda: _refresh(raw, second_ip))
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), (
            "La segunda petición no esperó al bloqueo de la primera."
        )
    finally:
        release.set()
    _join(first, second)

    assert "error" not in first_out and "error" not in second_out
    return user, first_out["value"], second_out["value"]


def test_concurrent_refresh_from_same_browser_gets_grace_access(unblocked, monkeypatch):
    user, one, two = _race(monkeypatch, second_ip="127.0.0.1")

    assert one.status_code == 200 and two.status_code == 200
    cookie = settings.JWT_REFRESH_COOKIE_NAME
    assert cookie in one.cookies  # la primera rota
    assert cookie not in two.cookies  # la segunda, en la gracia: solo access
    assert set(two.json()) == {"access"}
    # Un solo refresh nuevo (login + una rotación) y la sesión sigue viva.
    assert OutstandingToken.objects.filter(user=user).count() == 2
    assert _refresh(one.cookies[cookie].value).status_code == 200


def test_concurrent_refresh_from_another_client_is_reuse_not_a_fork(unblocked, monkeypatch):
    """Desde otro cliente la segunda no tiene gracia: es reutilización y revoca todo. Lo
    importante es que no obtiene una segunda cadena de refresh (sin el bloqueo la
    obtendría, porque aún no vería el token revocado)."""
    user, one, two = _race(monkeypatch, second_ip="10.20.30.40")

    cookie = settings.JWT_REFRESH_COOKIE_NAME
    assert one.status_code == 200
    assert two.status_code == 401
    assert OutstandingToken.objects.filter(user=user).count() == 2
    assert _refresh(one.cookies[cookie].value).status_code == 401  # revocado todo


# ------------------------------------------------------------ logout + refresh a la vez


def _logout(raw, ip="127.0.0.1"):
    client = APIClient(HTTP_HOST=_host())
    client.cookies[settings.JWT_REFRESH_COOKIE_NAME] = raw
    return client.post("/api/auth/logout/", format="json", REMOTE_ADDR=ip, **_csrf())


def _user_with_two_sessions():
    email = f"logout-{uuid.uuid4().hex[:10]}@example.com"
    _member(User.objects.create_user(email, PASSWORD))

    def login():
        response = APIClient(HTTP_HOST=_host()).post(
            "/api/auth/login/", {"email": email, "password": PASSWORD}, format="json"
        )
        return response.cookies[settings.JWT_REFRESH_COOKIE_NAME].value

    return login(), login()


def _race_logout_refresh(monkeypatch, first_is):
    """Una pestaña cierra sesión y otra refresca a la vez con el mismo token. La que va
    primero (``first_is``) se detiene con el token bloqueado y su trabajo hecho, antes de
    confirmar; la otra espera en el bloqueo. Devuelve (token, otra sesión, respuesta del
    logout, respuesta del refresh)."""
    monkeypatch.setattr(RefreshView, "throttle_classes", [])
    monkeypatch.setattr(LogoutView, "throttle_classes", [])
    raw, other_session = _user_with_two_sessions()

    reached, release = threading.Event(), threading.Event()

    def pause():
        reached.set()
        assert release.wait(30)

    if first_is == "refresh":
        original = RefreshSerializer._remember_rotation

        def paused(self, old_jti, new_raw):
            original(self, old_jti, new_raw)
            pause()

        monkeypatch.setattr(RefreshSerializer, "_remember_rotation", paused)
        first_call, second_call = (lambda: _refresh(raw)), (lambda: _logout(raw))
    else:
        original = core_views.revoke_session

        def paused(raw_token, request):
            original(raw_token, request)
            pause()

        monkeypatch.setattr(core_views, "revoke_session", paused)
        first_call, second_call = (lambda: _logout(raw)), (lambda: _refresh(raw))

    first, first_out = _in_thread(first_call)
    try:
        assert reached.wait(30), "La primera petición no llegó al punto de pausa."
        second, second_out = _in_thread(second_call)
        assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1), (
            "La segunda petición no esperó al bloqueo de la primera."
        )
    finally:
        release.set()
    _join(first, second)

    assert "error" not in first_out and "error" not in second_out
    if first_is == "refresh":
        refresh, logout = first_out["value"], second_out["value"]
    else:
        logout, refresh = first_out["value"], second_out["value"]
    return raw, other_session, logout, refresh


def test_logout_waiting_on_concurrent_refresh_also_revokes_the_rotated_token(
    unblocked, monkeypatch
):
    """El refresh rota primero y el logout espera: al confirmar el refresh, el logout ve
    el sucesor y lo revoca. Ningún refresh de la cadena sirve y la otra sesión sigue."""
    raw, other_session, logout, refresh = _race_logout_refresh(monkeypatch, "refresh")
    cookie = settings.JWT_REFRESH_COOKIE_NAME

    assert refresh.status_code == 200 and logout.status_code == 204
    rotated = refresh.cookies[cookie].value  # la cookie que pudo quedar en el navegador
    assert _refresh(rotated).status_code == 401
    assert _refresh(raw).status_code == 401
    assert _refresh(other_session).status_code == 200


def test_refresh_waiting_on_concurrent_logout_fails_without_revoking_other_sessions(
    unblocked, monkeypatch
):
    """El logout revoca primero y el refresh espera: al confirmar el logout, el refresh
    ve el token revocado. No rota (no hay cadena nueva) y, como es el mismo cliente
    dentro de la gracia, no lo toma por un robo: no revoca la otra sesión."""
    raw, other_session, logout, refresh = _race_logout_refresh(monkeypatch, "logout")
    cookie = settings.JWT_REFRESH_COOKIE_NAME

    assert logout.status_code == 204
    assert refresh.status_code == 401
    assert refresh.cookies[cookie].value == ""  # el refresh también borra la cookie
    assert _refresh(raw).status_code == 401
    assert _refresh(other_session).status_code == 200
