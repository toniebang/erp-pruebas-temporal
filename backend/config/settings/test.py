"""Pruebas: la base de pruebas se crea y migra con el rol dueño; después, el fixture
django_db_setup (tests/conftest.py) cambia la conexión al rol de la aplicación, de modo
que las pruebas se ejecutan con los mismos permisos que producción."""

from .base import *  # noqa: F403
from .base import AUTH_TRUSTED_ORIGINS, DB_APP_OPTIONS, env, reject_tenant_origins

_app_db = env.db("DATABASE_URL")
_owner_db = env.db("DATABASE_OWNER_URL")

DATABASES = {"default": {**_owner_db, "ATOMIC_REQUESTS": True}}
DB_APP_ROLE = _app_db["USER"]
# Las pruebas se ejecutan con el rol y las opciones de conexión (tiempos máximos) de la
# aplicación; la base se crea, migra y borra con el dueño, sin esos tiempos.
TEST_APP_DB_CREDENTIALS = {
    "USER": _app_db["USER"],
    "PASSWORD": _app_db["PASSWORD"],
    "OPTIONS": {
        **_app_db.get("OPTIONS", {}),
        # Los datos de prueba se crean sin pasar por los servicios. Sin esta marca, cada
        # membresía creada añadiría una fila a la auditoría de su empresa (D-268) y las
        # pruebas que la cuentan tendrían que descontarla. tests/test_access_log.py la quita.
        "options": DB_APP_OPTIONS["options"] + " -c app.access_audited=all",
    },
}
TEST_OWNER_DB_CREDENTIALS = {
    "USER": _owner_db["USER"],
    "PASSWORD": _owner_db["PASSWORD"],
    "OPTIONS": _owner_db.get("OPTIONS", {}),
}

# Subdominio por cliente (D-111): las pruebas usan <subdominio>.erp.test (dominio
# reservado para pruebas, RFC 2606). pytest-django añade "testserver" (dominio raíz de
# las pruebas que no fijan el Host: no resuelve ninguna empresa).
TENANT_BASE_DOMAIN = "erp.test"
# Host del admin, fuera del dominio de clientes (apps.core.middleware.AdminHostMiddleware).
ADMIN_HOST = "admin.interno.test"
ALLOWED_HOSTS = [".erp.test", ADMIN_HOST]
reject_tenant_origins("AUTH_TRUSTED_ORIGINS", AUTH_TRUSTED_ORIGINS, TENANT_BASE_DOMAIN)

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # solo pruebas: más rápido

# Correo en memoria (django.core.mail.outbox) y enlaces https sin puerto, como en producción.
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
DEFAULT_FROM_EMAIL = "no-reply@erp.test"
EMAIL_IN_BACKGROUND = False
INVITATION_LINK_SCHEME = "https"
INVITATION_LINK_PORT = ""

# Última actividad por membresía (D-195, apps.core.activity): desactivada por defecto en las
# pruebas, porque la primera petición de cada miembro añade una sentencia (UPDATE) y las
# pruebas que comparan el número de consultas de dos peticiones dejarían de ser
# deterministas. Las pruebas de la actividad la activan con el fixture ``settings``.
MEMBER_ACTIVITY_TRACKING = False
