"""Los contadores de los límites de frecuencia no se pueden expulsar de la caché.

Con la configuración por defecto de DatabaseCache (MAX_ENTRIES=300), al superar 300
claves Django borra un tercio en orden alfabético: un atacante que inserta claves (p. ej.
logins con emails aleatorios) borraba los contadores por IP, por cuenta y de escrituras.
"""

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.utils.crypto import salted_hmac
from rest_framework.test import APIClient

from tests.conftest import HOST_A, company_host

pytestmark = pytest.mark.django_db

LOGIN = "/api/auth/login/"


def _login(email, ip):
    return APIClient(HTTP_HOST=HOST_A).post(
        LOGIN, {"email": email, "password": "mala"}, format="json", REMOTE_ADDR=ip
    )


def _keys(pattern):
    with connection.cursor() as cursor:
        cursor.execute("SELECT cache_key FROM django_cache WHERE cache_key LIKE %s", [pattern])
        return {row[0] for row in cursor.fetchall()}


def _email_key_exists(email):
    # Misma derivación que apps.core.auth.LoginEmailThrottle (HMAC con la SECRET_KEY).
    digest = salted_hmac("apps.core.auth.LoginEmailThrottle", email, algorithm="sha256").hexdigest()
    return bool(_keys(f"%throttle_login_email_{digest}"))


def test_throttle_counters_survive_many_other_keys(admin_a, company_a, client_for):
    cache.clear()
    assert _login(admin_a.email, "10.1.1.1").status_code == 401
    client = client_for(admin_a, HOST_A)
    response = client.post(
        "/api/accounting/accounts/",
        {"code": "9", "name": "X"},
        format="json",
        HTTP_HOST=company_host(company_a),
    )
    assert response.status_code == 201
    counters = _keys("%throttle_%")
    assert len(counters) == 3  # login por IP, login por email, escrituras

    # Muchas otras claves (más de las 300 que admitía la configuración por defecto),
    # con nombres que ordenan DESPUÉS de los contadores (la purga borraba los primeros).
    for i in range(400):
        cache.set(f"zzz_relleno_{i}", i, 600)

    assert _keys("%throttle_%") == counters
    # Y siguen contando: 4 intentos más desde otras IP agotan los 5 de la cuenta.
    statuses = [_login(admin_a.email, f"10.1.2.{i}").status_code for i in range(5)]
    assert statuses == [401] * 4 + [429]


def test_login_blocked_by_ip_does_not_create_email_keys(db):
    cache.clear()
    for i in range(10):
        assert _login(f"u{i}@example.com", "10.2.2.2").status_code == 401
    assert _login("nuevo@example.com", "10.2.2.2").status_code == 429
    assert not _email_key_exists("nuevo@example.com")
    assert _email_key_exists("u0@example.com")


def test_ip_limit_still_applies_after_email_limit(admin_a):
    """El orden no cambia los límites: el de IP se sigue contando primero."""
    cache.clear()
    statuses = [_login(admin_a.email, "10.3.3.3").status_code for _ in range(6)]
    assert statuses == [401] * 5 + [429]  # 5/min por cuenta
    statuses = [_login(f"x{i}@example.com", "10.3.3.3").status_code for i in range(5)]
    assert statuses == [401] * 4 + [429]  # 10/min por IP (6 + 4)


def test_purge_expired_cache_removes_only_expired_rows(db, monkeypatch):
    monkeypatch.setattr("apps.core.management.commands.purge_expired_cache.CACHE_BATCH_SIZE", 2)
    cache.clear()
    cache.set("vigente", 1, 600)
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO django_cache (cache_key, value, expires) "
            "SELECT ':1:' || i || 'caducada', 'x', now() - interval '1 minute' "
            "FROM generate_series(1, 5) AS i"
        )
    call_command("purge_expired_cache", "--dry-run")
    assert len(_keys("%caducada")) == 5
    assert cache.get("vigente") == 1
    # Medir cada borrado al ejecutarse, sin depender del historial limitado de consultas.
    batches = []

    def record_batch(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if 'DELETE FROM "django_cache"' in sql:
            batches.append(context["cursor"].rowcount)
        return result

    with connection.execute_wrapper(record_batch):
        call_command("purge_expired_cache")
    assert batches == [2, 2, 1]
    assert _keys("%caducada") == set()
    assert cache.get("vigente") == 1
