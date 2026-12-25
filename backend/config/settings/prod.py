from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import (
    ADMIN_ENABLED,
    BACKUP_DATABASE,
    DATABASES,
    DEFAULT_FROM_EMAIL,
    EMAIL_BACKEND,
    EMAIL_HOST,
    EMAIL_PORT,
    EMAIL_USE_SSL,
    EMAIL_USE_TLS,
    REST_FRAMEWORK,
    admin_host,
    email_settings_problems,
    env,
    invitation_link_scheme,
    refresh_cookie_name,
    reject_tenant_origins,
    tenant_base_domain,
    trusted_origins,
    two_factor_keys,
)

DEBUG = False
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

# Subdominio por cliente (D-111): obligatorio. ALLOWED_HOSTS debe admitir todos los
# subdominios del dominio base con ".<base>" (ver README, "Proxy inverso").
TENANT_BASE_DOMAIN = tenant_base_domain(env("TENANT_BASE_DOMAIN", default=""), required=True)
if f".{TENANT_BASE_DOMAIN}" not in ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        f"DJANGO_ALLOWED_HOSTS debe incluir .{TENANT_BASE_DOMAIN} (subdominios de empresa)."
    )

# Admin de Django (si está activo): solo en su host dedicado, fuera del dominio de
# clientes y restringido por red; en cualquier otro Host, /admin/ da 404.
ADMIN_HOST = admin_host(
    env("DJANGO_ADMIN_HOST", default=""), TENANT_BASE_DOMAIN, ALLOWED_HOSTS, required=ADMIN_ENABLED
)

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Proxies de confianza delante de Django (nginx: 1). Obligatorio y sin valor por defecto:
# si falta, la aplicación no arranca. 0 explícito = sin proxy (REMOTE_ADDR). De él
# dependen la IP de los límites de frecuencia y la huella del periodo de gracia del
# refresh. Ver README, "Proxy inverso".
_num_proxies = env.int("DJANGO_NUM_PROXIES")
if not 0 <= _num_proxies <= 5:
    raise ImproperlyConfigured("DJANGO_NUM_PROXIES debe estar entre 0 y 5.")
REST_FRAMEWORK = {**REST_FRAMEWORK, "NUM_PROXIES": _num_proxies}
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
# Sin preload por defecto: inscribir el dominio en la lista de precarga de los
# navegadores es difícil de deshacer y exige includeSubDomains en el dominio raíz, aún
# sin decidir (ver frontend/deploy/subdominios.md). Solo con DJANGO_SECURE_HSTS_PRELOAD.
SECURE_HSTS_PRELOAD = env.bool("DJANGO_SECURE_HSTS_PRELOAD", default=False)
# `check --deploy` avisa (security.W021) si el preload está desactivado. Es deliberado
# (ver arriba): se silencia solo ese aviso, y solo mientras el preload esté desactivado.
if not SECURE_HSTS_PRELOAD:
    SILENCED_SYSTEM_CHECKS = [*globals().get("SILENCED_SYSTEM_CHECKS", []), "security.W021"]
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
# La cookie del refresh siempre Secure en producción (no configurable) y con el prefijo
# __Host- (Path=/, sin Domain): ningún otro subdominio puede plantarla.
JWT_REFRESH_COOKIE_SECURE = True
JWT_REFRESH_COOKIE_NAME = refresh_cookie_name(
    env("JWT_REFRESH_COOKIE_NAME", default="__Host-erp_refresh"),
    {"sessionid", "csrftoken", "django_language", "__Host-sessionid", "__Host-csrftoken"},
    require_host_prefix=True,
)
# Claves de los secretos de la verificación en dos pasos (ver README). Perderlas obliga a
# reiniciar la 2FA de todos los usuarios: incluirlas en la custodia de secretos.
TWO_FACTOR_ENCRYPTION_KEYS = two_factor_keys(
    env.list("TWO_FACTOR_ENCRYPTION_KEYS", default=[]), required=True
)
# Orígenes extra para refresh y logout. En producción, normalmente VACÍO: el origen
# permitido es el del propio host (cada empresa el suyo). Nunca un subdominio del dominio
# base: ese origen podría usar la cookie de OTRA empresa (SameSite=Strict no separa
# subdominios del mismo sitio; la barrera entre clientes es la comprobación de Origin).
AUTH_TRUSTED_ORIGINS = trusted_origins(
    "AUTH_TRUSTED_ORIGINS", env.list("AUTH_TRUSTED_ORIGINS", default=[]), require_https=True
)
reject_tenant_origins("AUTH_TRUSTED_ORIGINS", AUTH_TRUSTED_ORIGINS, TENANT_BASE_DOMAIN)
# CSRF de Django (solo el admin, que no usa la API): la misma prohibición.
reject_tenant_origins("DJANGO_CSRF_TRUSTED_ORIGINS", CSRF_TRUSTED_ORIGINS, TENANT_BASE_DOMAIN)

# Cookies de Django (sesión y CSRF del admin) con el prefijo __Host-: el navegador solo
# las acepta con Secure (SESSION_COOKIE_SECURE y CSRF_COOKIE_SECURE, arriba), Path=/ y sin
# Domain (los valores por defecto de Django: SESSION_COOKIE_PATH/CSRF_COOKIE_PATH "/" y
# SESSION_COOKIE_DOMAIN/CSRF_COOKIE_DOMAIN None, que no se cambian), así que ningún
# subdominio de cliente puede plantarlas. El admin debe servirse solo en un host
# dedicado restringido por red (README, "Proxy inverso").
SESSION_COOKIE_NAME = "__Host-sessionid"
CSRF_COOKIE_NAME = "__Host-csrftoken"
SESSION_COOKIE_PATH = "/"
CSRF_COOKIE_PATH = "/"
SESSION_COOKIE_DOMAIN = None
CSRF_COOKIE_DOMAIN = None

# Conexión cifrada y verificada con la base de datos.
for _db in [*DATABASES.values(), *([BACKUP_DATABASE] if BACKUP_DATABASE else [])]:
    _db.setdefault("OPTIONS", {})["sslmode"] = env("DATABASE_SSLMODE", default="verify-full")

# Correo (invitaciones, D-152): sin servidor, remitente o cifrado la aplicación no arranca
# (tampoco check --deploy). El proveedor SMTP se elige en P2 (ver README, «Correo»).
_email_problems = email_settings_problems(
    EMAIL_BACKEND, EMAIL_HOST, EMAIL_PORT, DEFAULT_FROM_EMAIL, EMAIL_USE_TLS, EMAIL_USE_SSL
)
if _email_problems:
    raise ImproperlyConfigured(" ".join(_email_problems))
# Enlaces de invitación siempre https en producción.
INVITATION_LINK_SCHEME = invitation_link_scheme(
    env("INVITATION_LINK_SCHEME", default="https"), require_https=True
)
