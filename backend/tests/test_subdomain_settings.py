"""Ajustes del subdominio por cliente (D-111) validados al arrancar: TENANT_BASE_DOMAIN,
ALLOWED_HOSTS, cookie __Host- en producción, sin prefijo en desarrollo y
AUTH_TRUSTED_ORIGINS y CSRF_TRUSTED_ORIGINS sin el dominio base ni sus subdominios."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from config.settings.base import (
    admin_host,
    refresh_cookie_name,
    reject_tenant_origins,
    tenant_base_domain,
    trusted_origins,
)

PROD_OK = {
    "DJANGO_ALLOWED_HOSTS": ".ohadaerp.com",
    "TENANT_BASE_DOMAIN": "ohadaerp.com",
    "DJANGO_NUM_PROXIES": "1",
    # Correo obligatorio en producción (invitaciones, D-152).
    "EMAIL_HOST": "smtp.ohadaerp.com",
    "DEFAULT_FROM_EMAIL": "no-reply@ohadaerp.com",
    # Clave Fernet solo de pruebas (32 bytes a cero).
    "TWO_FACTOR_ENCRYPTION_KEYS": "A" * 43 + "=",
}


def _import_settings(module, code, **env):
    environ = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "DJANGO_NUM_PROXIES",
            "TENANT_BASE_DOMAIN",
            "DJANGO_ALLOWED_HOSTS",
            "JWT_REFRESH_COOKIE_NAME",
            "AUTH_TRUSTED_ORIGINS",
            "DJANGO_CSRF_TRUSTED_ORIGINS",
            "DJANGO_ADMIN_ENABLED",
            "DJANGO_ADMIN_HOST",
            "DJANGO_SECURE_HSTS_PRELOAD",
        }
    }
    environ.update(env)
    return subprocess.run(  # noqa: S603 (intérprete y código fijos)
        [sys.executable, "-c", f"from config.settings import {module} as s; {code}"],
        cwd=Path(settings.BASE_DIR),
        env=environ,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _prod(code="print(s.JWT_REFRESH_COOKIE_NAME, s.TENANT_BASE_DOMAIN)", **env):
    return _import_settings("prod", code, **{**PROD_OK, **env})


@pytest.mark.parametrize("value", ["", "corta"])
def test_production_requires_two_factor_encryption_keys(value):
    result = _prod(TWO_FACTOR_ENCRYPTION_KEYS=value)
    assert result.returncode != 0
    assert "TWO_FACTOR_ENCRYPTION_KEYS" in result.stderr


def test_production_defaults_use_host_cookie_and_base_domain():
    result = _prod()
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["__Host-erp_refresh", "ohadaerp.com"]


@pytest.mark.parametrize("value", ["", "OhadaERP.com", "ohadaerp.com.", ".ohadaerp.com", "a b"])
def test_production_requires_a_valid_base_domain(value):
    result = _prod(TENANT_BASE_DOMAIN=value)
    assert result.returncode != 0
    assert "TENANT_BASE_DOMAIN" in result.stderr


def test_production_allowed_hosts_must_include_the_subdomains():
    result = _prod(DJANGO_ALLOWED_HOSTS="ohadaerp.com")
    assert result.returncode != 0
    assert ".ohadaerp.com" in result.stderr


@pytest.mark.parametrize(
    "name", ["erp_refresh", "__Secure-erp_refresh", "__host-erp_refresh", "__Host-"]
)
def test_production_requires_the_host_cookie_prefix(name):
    result = _prod(JWT_REFRESH_COOKIE_NAME=name)
    assert result.returncode != 0
    assert "JWT_REFRESH_COOKIE_NAME" in result.stderr


def test_production_accepts_a_custom_host_cookie_name():
    result = _prod(JWT_REFRESH_COOKIE_NAME="__Host-sesion")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == "__Host-sesion"


@pytest.mark.parametrize(
    "origin",
    ["https://ohadaerp.com", "https://empresa-a.ohadaerp.com", "https://x.y.ohadaerp.com:8443"],
)
def test_production_rejects_trusted_origins_on_the_base_domain(origin):
    result = _prod(AUTH_TRUSTED_ORIGINS=origin)
    assert result.returncode != 0
    assert "AUTH_TRUSTED_ORIGINS" in result.stderr


@pytest.mark.parametrize("origin", ["https://otro.example.", "https://.otro.example"])
def test_production_rejects_trusted_origins_with_a_stray_dot(origin):
    result = _prod(AUTH_TRUSTED_ORIGINS=origin)
    assert result.returncode != 0
    assert "AUTH_TRUSTED_ORIGINS" in result.stderr


@pytest.mark.parametrize(
    "origin",
    [
        "https://ohadaerp.com",
        "https://empresa-a.ohadaerp.com",
        "https://*.ohadaerp.com",
        "https://admin.ohadaerp.com:8443",
        "*",
    ],
)
def test_production_rejects_csrf_trusted_origins_on_the_base_domain(origin):
    result = _prod(DJANGO_CSRF_TRUSTED_ORIGINS=origin)
    assert result.returncode != 0
    assert "DJANGO_CSRF_TRUSTED_ORIGINS" in result.stderr


def test_production_accepts_an_unrelated_csrf_trusted_origin():
    code = "print(s.CSRF_TRUSTED_ORIGINS)"
    result = _prod(code, DJANGO_CSRF_TRUSTED_ORIGINS="https://admin-interno.example")
    assert result.returncode == 0, result.stderr
    assert "https://admin-interno.example" in result.stdout


def test_production_session_and_csrf_cookies_use_the_host_prefix():
    """__Host- exige Secure, Path=/ y sin Domain; se comprueba que se cumplen."""
    code = (
        "print(s.SESSION_COOKIE_NAME, s.CSRF_COOKIE_NAME, s.SESSION_COOKIE_SECURE, "
        "s.CSRF_COOKIE_SECURE, s.SESSION_COOKIE_PATH, s.CSRF_COOKIE_PATH, "
        "s.SESSION_COOKIE_DOMAIN, s.CSRF_COOKIE_DOMAIN)"
    )
    result = _prod(code)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [
        "__Host-sessionid", "__Host-csrftoken", "True", "True", "/", "/", "None", "None",
    ]  # fmt: skip


@pytest.mark.parametrize("name", ["__Host-sessionid", "__Host-csrftoken"])
def test_production_refresh_cookie_cannot_reuse_the_django_cookie_names(name):
    result = _prod(JWT_REFRESH_COOKIE_NAME=name)
    assert result.returncode != 0
    assert "JWT_REFRESH_COOKIE_NAME" in result.stderr


@pytest.mark.parametrize(
    "origin",
    ["https://a.example.", "https://.a.example", "https://a..example", "https://-a.example"],
)
def test_trusted_origins_reject_malformed_hosts(origin):
    with pytest.raises(ImproperlyConfigured):
        trusted_origins("X", [origin])


def test_reject_tenant_origins_rules():
    ok = ["https://otro.example", "https://ohadaerp.com.otro.example", "https://xohadaerp.com"]
    assert reject_tenant_origins("X", ok, "ohadaerp.com") == ok
    for bad in ["*", "https://ohadaerp.com", "https://a.b.ohadaerp.com", "https://*.ohadaerp.com"]:
        with pytest.raises(ImproperlyConfigured):
            reject_tenant_origins("X", [bad], "ohadaerp.com")


def test_production_accepts_an_unrelated_https_trusted_origin():
    assert _prod(AUTH_TRUSTED_ORIGINS="https://otro.example").returncode == 0


ADMIN_OK = {
    "DJANGO_ADMIN_ENABLED": "true",
    "DJANGO_ADMIN_HOST": "admin.interno.example",
    "DJANGO_ALLOWED_HOSTS": ".ohadaerp.com,admin.interno.example",
}


def test_production_admin_on_its_dedicated_host():
    result = _prod("print(s.ADMIN_ENABLED, s.ADMIN_HOST)", **ADMIN_OK)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["True", "admin.interno.example"]


def test_production_admin_disabled_needs_no_host():
    result = _prod("print(s.ADMIN_ENABLED, repr(s.ADMIN_HOST))")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "''"]


@pytest.mark.parametrize(
    "env",
    [
        {"DJANGO_ADMIN_HOST": ""},
        {"DJANGO_ADMIN_HOST": "ohadaerp.com"},
        {"DJANGO_ADMIN_HOST": "admin.ohadaerp.com"},
        {"DJANGO_ADMIN_HOST": "x.y.ohadaerp.com"},
        {"DJANGO_ADMIN_HOST": "admin.interno.example."},
        {"DJANGO_ADMIN_HOST": "Admin.interno.example"},
        {"DJANGO_ADMIN_HOST": "admin.interno.example:8443"},
        {"DJANGO_ADMIN_HOST": "*.interno.example"},
        {"DJANGO_ADMIN_HOST": "otro.example"},  # no está en ALLOWED_HOSTS
    ],
)
def test_production_rejects_a_bad_admin_host(env):
    result = _prod(**{**ADMIN_OK, **env})
    assert result.returncode != 0
    assert "DJANGO_ADMIN_HOST" in result.stderr


def test_production_hsts_preload_is_off_by_default():
    code = "print(s.SECURE_HSTS_PRELOAD, s.SECURE_HSTS_INCLUDE_SUBDOMAINS)"
    result = _prod(code)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "True"]
    result = _prod(code, DJANGO_SECURE_HSTS_PRELOAD="true")
    assert result.stdout.split() == ["True", "True"]


def test_development_admin_host_is_127_0_0_1():
    result = _import_settings("dev", "print(s.ADMIN_ENABLED, s.ADMIN_HOST)")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["True", "127.0.0.1"]


@pytest.mark.parametrize("value", ["localhost", "admin.localhost"])
def test_development_admin_host_cannot_be_on_the_base_domain(value):
    result = _import_settings("dev", "print(1)", DJANGO_ADMIN_HOST=value)
    assert result.returncode != 0
    assert "DJANGO_ADMIN_HOST" in result.stderr


def test_development_trusted_origins_default_to_empty():
    result = _import_settings("dev", "print(len(s.AUTH_TRUSTED_ORIGINS))")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["0"]


@pytest.mark.parametrize(
    "origin", ["http://localhost:5173", "http://empresa-a.localhost:5173", "*"]
)
def test_development_rejects_trusted_origins_on_the_base_domain(origin):
    result = _import_settings("dev", "print(1)", AUTH_TRUSTED_ORIGINS=origin)
    assert result.returncode != 0
    assert "AUTH_TRUSTED_ORIGINS" in result.stderr


def test_development_accepts_an_unrelated_trusted_origin():
    result = _import_settings("dev", "print(1)", AUTH_TRUSTED_ORIGINS="http://127.0.0.1:5173")
    assert result.returncode == 0, result.stderr


def test_test_settings_reject_trusted_origins_on_the_base_domain():
    result = _import_settings("test", "print(1)", AUTH_TRUSTED_ORIGINS="https://a.erp.test")
    assert result.returncode != 0
    assert "AUTH_TRUSTED_ORIGINS" in result.stderr


def test_admin_host_rules():
    hosts = [".ohadaerp.com", "admin.interno.example", "127.0.0.1"]
    assert admin_host("admin.interno.example", "ohadaerp.com", hosts) == "admin.interno.example"
    assert admin_host("127.0.0.1", "ohadaerp.com", hosts) == "127.0.0.1"
    assert admin_host("", "ohadaerp.com", hosts) == ""
    assert admin_host("xohadaerp.com", "ohadaerp.com", ["xohadaerp.com"]) == "xohadaerp.com"
    for value, required in [
        ("", True),
        ("ohadaerp.com", False),
        ("a.ohadaerp.com", False),
        ("admin.interno.example.", False),
        ("no-permitido.example", False),
        (None, False),
    ]:
        with pytest.raises(ImproperlyConfigured):
            admin_host(value, "ohadaerp.com", hosts, required=required)


def test_development_uses_localhost_and_a_cookie_without_prefix():
    code = "print(s.TENANT_BASE_DOMAIN, s.JWT_REFRESH_COOKIE_NAME, '.localhost' in s.ALLOWED_HOSTS)"
    result = _import_settings("dev", code)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["localhost", "erp_refresh", "True"]


@pytest.mark.parametrize("name", ["__Host-erp_refresh", "__Secure-erp_refresh"])
def test_development_rejects_prefixed_cookie_names(name):
    result = _import_settings("dev", "print(1)", JWT_REFRESH_COOKIE_NAME=name)
    assert result.returncode != 0
    assert "JWT_REFRESH_COOKIE_NAME" in result.stderr


@pytest.mark.parametrize("value", ["localhost", "erp.test", "ohadaerp.com", "a-b.c1.gq"])
def test_valid_base_domains(value):
    assert tenant_base_domain(value, required=True) == value


@pytest.mark.parametrize("value", ["", "-a.com", "a_b.com", "*.a.com", "a.com:80", "ñ.com", 3])
def test_invalid_base_domains(value):
    with pytest.raises(ImproperlyConfigured):
        tenant_base_domain(value, required=True)


def test_cookie_name_rules():
    assert refresh_cookie_name("__Host-x", require_host_prefix=True) == "__Host-x"
    assert refresh_cookie_name("erp_refresh", forbid_prefixes=True) == "erp_refresh"
    for bad, kwargs in [
        ("erp_refresh", {"require_host_prefix": True}),
        ("__Host-x", {"forbid_prefixes": True}),
        ("__Secure-x", {}),
    ]:
        with pytest.raises(ImproperlyConfigured):
            refresh_cookie_name(bad, **kwargs)
