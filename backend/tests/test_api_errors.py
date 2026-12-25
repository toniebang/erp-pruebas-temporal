"""Manejador global de errores de la API y tiempos máximos de la conexión.

El cliente nunca recibe el mensaje ni el DETAIL de Postgres ni trazas: solo un mensaje
genérico; el detalle va al log.
"""

import logging

import pytest
from django.db import connection, connections

from apps.accounting import services
from apps.core.models import Membership, Role
from apps.core.tenancy import get_current_company_id
from tests.conftest import HOST_A, company_host

pytestmark = pytest.mark.django_db

URL = "/api/accounting/accounts/"
BUSY = {"detail": "El servidor está ocupado. Inténtalo de nuevo en unos segundos."}


@pytest.fixture
def api(admin_a, company_a, client_for):
    client = client_for(admin_a, HOST_A)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    return client


def _sql(statement, params=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


def _insert_account(code):
    _sql(
        "INSERT INTO accounting_account (company_id, code, name, is_active, created_at) "
        "VALUES (current_setting('app.company_id')::bigint, %s, 'SQL', true, now())",
        [code],
    )


def _post_with_service(api, monkeypatch, fake):
    """Sustituye el servicio de crear cuenta por ``fake`` y llama al endpoint."""
    monkeypatch.setattr(services, "create_account", lambda **kwargs: fake())
    return api.post(URL, {"code": "9", "name": "X"}, format="json")


def _assert_no_leak(response, *secrets):
    text = response.content.decode()
    for secret in ("Key (", "llave", "DETAIL", "Traceback", "company_id", *secrets):
        assert secret not in text, text


def test_unique_violation_gives_generic_409_and_logs_only_diagnostics(api, monkeypatch, caplog):
    def duplicate():
        _insert_account("777")
        _insert_account("777")

    with caplog.at_level(logging.WARNING, logger="apps.api"):
        response = _post_with_service(api, monkeypatch, duplicate)
    assert response.status_code == 409
    assert response.json() == {
        "detail": "La operación entra en conflicto con un registro existente. "
        "Vuelve a cargar los datos e inténtalo de nuevo."
    }
    _assert_no_leak(response, "777", "account_unique_code")
    # En 4xx el log solo lleva el diagnóstico, sin el DETAIL (que contiene el valor).
    assert "SQLSTATE=23505" in caplog.text
    assert "constraint=account_unique_code" in caplog.text
    assert "table=accounting_account" in caplog.text
    assert "777" not in caplog.text


def test_server_error_logs_the_full_detail(api, monkeypatch, caplog):
    """En 5xx el log sí lleva el mensaje completo de Postgres, para investigar."""
    with caplog.at_level(logging.ERROR, logger="apps.api"):
        response = _post_with_service(
            api, monkeypatch, lambda: _sql("SELECT * FROM tabla_secreta_inexistente")
        )
    assert response.status_code == 500
    assert "tabla_secreta_inexistente" in caplog.text


def test_check_violation_gives_generic_400(api, monkeypatch):
    response = _post_with_service(api, monkeypatch, lambda: _insert_account("12AB"))
    assert response.status_code == 400
    assert response.json() == {
        "detail": "La operación incumple una regla contable y no se ha guardado."
    }
    _assert_no_leak(response, "12AB", "account_code_digits")


def test_other_integrity_error_gives_generic_400(api, monkeypatch):
    # 23502: NOT NULL.
    response = _post_with_service(
        api,
        monkeypatch,
        lambda: _sql(
            "INSERT INTO accounting_account (company_id, code, name, is_active, created_at) "
            "VALUES (current_setting('app.company_id')::bigint, '5', NULL, true, now())"
        ),
    )
    assert response.status_code == 400
    assert response.json() == {
        "detail": "Los datos no cumplen las restricciones de la base de datos."
    }


def test_unexpected_database_error_gives_generic_500(api, monkeypatch):
    response = _post_with_service(
        api, monkeypatch, lambda: _sql("SELECT * FROM tabla_secreta_inexistente")
    )
    assert response.status_code == 500
    assert response.json() == {"detail": "Error interno del servidor."}
    _assert_no_leak(response, "tabla_secreta_inexistente")


def test_unexpected_exception_gives_generic_500(api, monkeypatch):
    def boom():
        raise RuntimeError("secreto interno")

    response = _post_with_service(api, monkeypatch, boom)
    assert response.status_code == 500
    assert response.json() == {"detail": "Error interno del servidor."}
    _assert_no_leak(response, "secreto interno", "RuntimeError")


def test_database_error_rolls_back_the_request(api, monkeypatch, company_a):
    def partial_then_fail():
        _insert_account("88")  # se escribe...
        _insert_account("8X")  # ...y luego falla: no debe quedar nada

    _post_with_service(api, monkeypatch, partial_then_fail)
    assert get_current_company_id() is None
    listed = api.get(URL).json()["results"]
    assert [a["code"] for a in listed] == []


# --------------------------------------------------------------------------- timeouts


def test_app_connection_has_lock_and_statement_timeouts():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_user, current_setting('lock_timeout'), "
            "current_setting('statement_timeout')"
        )
        user, lock, statement = cursor.fetchone()
    assert user != "erp_owner"
    assert (lock, statement) == ("5s", "30s")


def test_statement_timeout_gives_503(api, monkeypatch):
    def slow():
        _sql("SET LOCAL statement_timeout = '50ms'")
        _sql("SELECT pg_sleep(2)")

    response = _post_with_service(api, monkeypatch, slow)
    assert response.status_code == 503
    assert response.json() == BUSY
    assert response["Retry-After"] == "5"


def test_lock_timeout_gives_503(api, monkeypatch):
    """Otra conexión retiene un bloqueo: la petición deja de esperar y responde 503."""
    other = connections.create_connection("default")
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(424242)")

        def wait_for_lock():
            _sql("SET LOCAL lock_timeout = '100ms'")
            _sql("SELECT pg_advisory_xact_lock(424242)")

        response = _post_with_service(api, monkeypatch, wait_for_lock)
    finally:
        other.close()  # libera el bloqueo de sesión
    assert response.status_code == 503
    assert response.json() == BUSY


def test_auth_endpoints_use_the_same_handler(company_a, make_user, monkeypatch):
    """Login: un error de base de datos tampoco expone el detalle."""
    from rest_framework.test import APIClient

    from apps.core import auth

    user = make_user("login@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)

    def broken(self, attrs):
        _sql("SELECT * FROM tabla_secreta_inexistente")

    monkeypatch.setattr(auth.LoginSerializer, "validate", broken)
    response = APIClient(HTTP_HOST=HOST_A).post(
        "/api/auth/login/", {"email": user.email, "password": "x"}, format="json"
    )
    assert response.status_code == 500
    _assert_no_leak(response, "tabla_secreta_inexistente")
