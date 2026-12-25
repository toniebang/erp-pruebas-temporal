from .base import *  # noqa: F403
from .base import (
    admin_host,
    env,
    invitation_link_port,
    invitation_link_scheme,
    refresh_cookie_name,
    reject_tenant_origins,
    tenant_base_domain,
    trusted_origins,
)

DEBUG = True
# Subdominio por cliente (D-111): empresa-a.localhost, empresa-b.localhost... Los
# navegadores resuelven *.localhost a la propia máquina sin tocar el archivo hosts.
TENANT_BASE_DOMAIN = tenant_base_domain(env("TENANT_BASE_DOMAIN", default="localhost"))
ALLOWED_HOSTS = ["localhost", "127.0.0.1", f".{TENANT_BASE_DOMAIN}"]
ADMIN_ENABLED = env.bool("DJANGO_ADMIN_ENABLED", default=True)
# El admin solo responde en su host: en desarrollo, http://127.0.0.1:8000/admin/ (Django
# directo, sin Vite). localhost es el dominio base de las empresas y no puede serlo.
ADMIN_HOST = admin_host(
    env("DJANGO_ADMIN_HOST", default="127.0.0.1"),
    TENANT_BASE_DOMAIN,
    ALLOWED_HOSTS,
    required=ADMIN_ENABLED,
)

# Desarrollo por HTTP: la cookie del refresh no puede ser Secure, y el navegador descarta
# una cookie __Host- o __Secure- sin Secure (el login "funcionaría" sin sesión).
JWT_REFRESH_COOKIE_SECURE = False
TWO_FACTOR_DEVICE_COOKIE_NAME = "erp_device"
JWT_REFRESH_COOKIE_NAME = refresh_cookie_name(
    env("JWT_REFRESH_COOKIE_NAME", default="erp_refresh"), forbid_prefixes=True
)
# Por defecto vacío: el frontend se abre en <subdominio>.localhost:5173 y, con el proxy de
# Vite, el Origin ya es el del propio Host. localhost:5173 es el dominio raíz (página
# «Tu empresa») y, como cualquier origen del dominio base, no se admite.
AUTH_TRUSTED_ORIGINS = trusted_origins(
    "AUTH_TRUSTED_ORIGINS", env.list("AUTH_TRUSTED_ORIGINS", default=[])
)
reject_tenant_origins("AUTH_TRUSTED_ORIGINS", AUTH_TRUSTED_ORIGINS, TENANT_BASE_DOMAIN)

# Correo en la consola (el enlace de invitación sale en la terminal de runserver) y enlace
# al servidor de Vite: http://<subdominio>.localhost:5173/invitacion#token=...
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@localhost")
INVITATION_LINK_SCHEME = invitation_link_scheme(env("INVITATION_LINK_SCHEME", default="http"))
INVITATION_LINK_PORT = invitation_link_port(env("INVITATION_LINK_PORT", default="5173"))
