"""Configuración común a todos los entornos."""

import base64
import hashlib
import re
from datetime import timedelta
from pathlib import Path

import environ
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.http.request import validate_host

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

_PG_DURATION = re.compile(r"^[0-9]+(ms|s|min)$")


def pg_duration(name: str, value: str) -> str:
    """Valida una duración de Postgres ("500ms", "5s", "1min"). Se interpola en las
    opciones de la conexión: cualquier otra cosa (espacios, "-c ...") se rechaza al arrancar."""
    if not isinstance(value, str) or not _PG_DURATION.fullmatch(value):
        raise ImproperlyConfigured(f"{name} debe tener la forma 500ms, 5s o 1min (es {value!r}).")
    return value


SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS: list[str] = env.list("DJANGO_ALLOWED_HOSTS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "apps.core",
    "apps.parties",
    "apps.accounting",
    "apps.invoicing",
    "apps.payroll",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # /admin/ solo en ADMIN_HOST; en cualquier otro Host (empresas, dominio raíz), 404.
    "apps.core.middleware.AdminHostMiddleware",
    # Cache-Control: no-store en todas las respuestas de /api/ (también errores).
    "apps.core.middleware.ApiNoStoreMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Última actividad por membresía (D-195), tras la vista y fuera de su transacción
    # (ATOMIC_REQUESTS solo envuelve la vista); como mucho una escritura por minuto.
    "apps.core.activity.MemberActivityMiddleware",
    # Límites de lectura: cuentan también las que fallan tras consultar.
    "apps.core.throttling.FailedReadsMiddleware",
]

# Interruptor de MemberActivityMiddleware (estado «en línea» de Usuarios, D-195). Activo
# siempre fuera de las pruebas; test.py lo desactiva por defecto (ver allí).
MEMBER_ACTIVITY_TRACKING = True

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Base de datos. ATOMIC_REQUESTS es obligatorio: la empresa activa se fija con
# set_config(..., is_local => true), que solo dura lo que dura la transacción.
#
# Dos roles de Postgres (ver ARCHITECTURE.md):
# - DATABASE_URL: rol de la aplicación (erp_app). No es dueño de las tablas, no es
#   superusuario ni tiene BYPASSRLS. Es el que usa la aplicación en ejecución.
# - DATABASE_OWNER_URL: rol dueño (erp_owner). Solo para migraciones:
#   python manage.py migrate --database owner
#
# Tiempos máximos de la conexión de la aplicación (no de la del dueño: una migración
# larga no debe cortarse). Se fijan en la conexión y no con ALTER ROLE porque el dueño
# no tiene CREATEROLE (ni debe tenerlo) y así quedan versionados con el código.
# Una petición que espera un bloqueo más de DB_LOCK_TIMEOUT, o tarda más de
# DB_STATEMENT_TIMEOUT en una sentencia, falla con 503 (apps.core.exceptions).
# DB_IDLE_IN_TRANSACTION_TIMEOUT cierra la sesión que deja una transacción abierta sin
# actividad (y sus bloqueos). Con un pooler en modo transacción (PgBouncer) las
# opciones de arranque no llegan: ver README (ALTER ROLE al aprovisionar).
_THROTTLE_RATE = re.compile(r"^[0-9]+/(s|sec|m|min|h|hour|d|day)$")


def throttle_rate(name: str, value: str) -> str:
    """Valida un ritmo de DRF ("60/min", "1000/day"); si no, la aplicación no arranca."""
    if not isinstance(value, str) or not _THROTTLE_RATE.fullmatch(value):
        raise ImproperlyConfigured(f"{name} debe tener la forma 60/min o 1000/day (es {value!r}).")
    return value


DB_LOCK_TIMEOUT = pg_duration("DB_LOCK_TIMEOUT", env("DB_LOCK_TIMEOUT", default="5s"))
DB_STATEMENT_TIMEOUT = pg_duration(
    "DB_STATEMENT_TIMEOUT", env("DB_STATEMENT_TIMEOUT", default="30s")
)
DB_IDLE_IN_TRANSACTION_TIMEOUT = pg_duration(
    "DB_IDLE_IN_TRANSACTION_TIMEOUT", env("DB_IDLE_IN_TRANSACTION_TIMEOUT", default="60s")
)
DB_APP_OPTIONS = {
    "options": (
        f"-c lock_timeout={DB_LOCK_TIMEOUT} -c statement_timeout={DB_STATEMENT_TIMEOUT} "
        f"-c idle_in_transaction_session_timeout={DB_IDLE_IN_TRANSACTION_TIMEOUT}"
    )
}
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DATABASES["default"]["OPTIONS"] = {**DATABASES["default"].get("OPTIONS", {}), **DB_APP_OPTIONS}
if env("DATABASE_OWNER_URL", default=""):
    DATABASES["owner"] = env.db("DATABASE_OWNER_URL")
# Rol al que las migraciones conceden permisos (y niegan UPDATE/DELETE en tablas inmutables).
DB_APP_ROLE = DATABASES["default"]["USER"]

# Caché en Postgres (sin servicios extra). Hoy solo la usan los límites de frecuencia.
# Crear la tabla con: python manage.py createcachetable --database owner
#
# MAX_ENTRIES muy alto: con el valor por defecto (300), al superarlo Django borra un
# tercio de las claves en orden alfabético, incluidos los contadores de los límites; un
# atacante que genere claves (logins con emails distintos) anulaba así los límites de
# fuerza bruta y de escrituras. Todos los contadores caducan en 1 minuto y las claves
# nuevas están limitadas por IP, así que las vigentes quedan muy por debajo. Las
# caducadas no se borran solas hasta llegar al máximo: programar
# "python manage.py purge_expired_cache" cada pocos minutos (cron; cola en la función 9).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
        "OPTIONS": {"MAX_ENTRIES": 1_000_000, "CULL_FREQUENCY": 10},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "core.User"

AUTH_PASSWORD_VALIDATORS = [
    # El modelo User no tiene username/first_name/last_name: se compara con el email y el
    # nombre completo (defecto del probador: una contraseña igual al nombre se aceptaba).
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ("email", "full_name")},
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es"
LANGUAGES = [("es", "Español"), ("fr", "Français"), ("en", "English")]
TIME_ZONE = "Africa/Malabo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Nunca se sirve con STATIC_URL ni MEDIA_URL. Solo se accede por la API autenticada.
PURCHASE_ATTACHMENT_ROOT = Path(
    env("PURCHASE_ATTACHMENT_ROOT", default=str(BASE_DIR / "private-purchases"))
)

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # JWT de simplejwt + el claim de empresa (cid) debe ser la empresa del Host.
        "apps.core.authentication.CompanyJWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # JSON por defecto. Solo la acción de adjuntar compras admite multipart.
    "DEFAULT_PARSER_CLASSES": ["apps.core.parsers.SizeLimitedJSONParser"],
    "DEFAULT_THROTTLE_RATES": {
        "login": "10/min",  # por IP
        "login_email": "5/min",  # por cuenta, aunque cambie la IP
        # Consulta pública del enlace de invitación (apps.core.invitations), por IP. La
        # aceptación comparte los contadores de "login" (IP) y "login_email" (cuenta).
        "invitation_lookup": "20/min",
        "refresh": "30/min",  # por IP
        "logout": "30/min",  # por IP (no exige access token)
        # Segundo paso del login, por IP; además cada cuenta se bloquea tras 5 fallos.
        "two_factor": "20/min",
        # Contraseña olvidada: peticiones por IP (una oficina entera comparte la suya) y
        # correos por cuenta; y uso del enlace, por IP.
        "password_forgot": "30/hour",
        "password_forgot_email": "5/hour",
        "password_reset": "10/min",
    },
    # Número de proxies de confianza delante de Django. Con 0 se usa REMOTE_ADDR y se
    # ignora X-Forwarded-For (que el cliente puede falsear). En producción es obligatorio
    # (prod.py, sin valor por defecto; ver README, "Proxy inverso").
    "NUM_PROXIES": env.int("DJANGO_NUM_PROXIES", default=0),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "COERCE_DECIMAL_TO_STRING": True,
    # Nunca devuelve al cliente el DETAIL de Postgres ni trazas (ver apps.core.exceptions).
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
}

# Tamaño máximo del cuerpo de una petición a la API (bytes). Un asiento de 500 líneas
# en el peor caso (conceptos de 255 caracteres escapados) ocupa unos 0,85 MB (prueba en
# tests/test_api_hardening.py). Poner el mismo límite en el proxy inverso
# (client_max_body_size en nginx), que corta antes de llegar a Django.
API_MAX_BODY_BYTES = env.int("API_MAX_BODY_BYTES", default=1024 * 1024)
# Escrituras de contabilidad por usuario y empresa (apps.core.throttling).
ACCOUNTING_WRITE_THROTTLE_RATE = throttle_rate(
    "ACCOUNTING_WRITE_THROTTLE_RATE", env("ACCOUNTING_WRITE_THROTTLE_RATE", default="60/min")
)
# Lecturas de informes por usuario y empresa (decisión del usuario): los pesados (mayor y
# balance) 30/min; libro diario y centralización 60/min. Cuentan TODAS las peticiones
# (apps.core.throttling.CompanyReadThrottle).
ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE = throttle_rate(
    "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE",
    env("ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE", default="30/min"),
)
ACCOUNTING_REPORT_THROTTLE_RATE = throttle_rate(
    "ACCOUNTING_REPORT_THROTTLE_RATE", env("ACCOUNTING_REPORT_THROTTLE_RATE", default="60/min")
)
# Exportaciones CSV de informes (libro diario, mayor y balance) por usuario y empresa,
# con contador propio: cada una lee el periodo entero sin paginar (hasta
# EXPORT_MAX_LINES líneas, el equivalente a cientos de páginas del informe en pantalla)
# y deja auditoría. Una persona exporta unas pocas veces por sesión: 10/min sobra para el
# uso normal y limita la carga de un cliente que repita la petición en bucle.
ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE = throttle_rate(
    "ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE",
    env("ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE", default="10/min"),
)
# Lista de terceros (GET /api/parties/, con búsqueda que recorre la tabla) por usuario y
# empresa (revisión de seguridad B4). Ritmo propio, el del autocompletado de la interfaz.
# A diferencia de los informes, la lista va en la transacción de la petición: solo
# cuentan las peticiones que se confirman (un 400 no cuenta).
PAYROLL_READ_THROTTLE_RATE = throttle_rate(
    "PAYROLL_READ_THROTTLE_RATE", env("PAYROLL_READ_THROTTLE_RATE", default="120/min")
)
PARTY_LIST_THROTTLE_RATE = throttle_rate(
    "PARTY_LIST_THROTTLE_RATE", env("PARTY_LIST_THROTTLE_RATE", default="120/min")
)
# Lista y detalle de asientos, con búsqueda que recorre los de la empresa (D-271).
ENTRY_READ_THROTTLE_RATE = throttle_rate(
    "ENTRY_READ_THROTTLE_RATE", env("ENTRY_READ_THROTTLE_RATE", default="120/min")
)
# Lista y detalle de facturas (GET /api/invoicing/invoices/) por usuario y empresa
# (revisión de seguridad de la función 6a), como la lista de terceros: va en la
# transacción de la petición (solo cuentan las peticiones que se confirman).
INVOICE_READ_THROTTLE_RATE = throttle_rate(
    "INVOICE_READ_THROTTLE_RATE", env("INVOICE_READ_THROTTLE_RATE", default="120/min")
)
# Lectura de la configuración de facturación y de los datos fiscales (GET de
# /api/invoicing/settings/ y /company-profile/) por usuario y empresa (revisión de
# seguridad de la función 6a). Ritmo propio, separado del de las facturas.
INVOICING_CONFIG_READ_THROTTLE_RATE = throttle_rate(
    "INVOICING_CONFIG_READ_THROTTLE_RATE",
    env("INVOICING_CONFIG_READ_THROTTLE_RATE", default="120/min"),
)
# Gestión de accesos (D-152) por usuario y empresa: lista y cambios de rol o bajas.
MEMBERSHIP_LIST_THROTTLE_RATE = throttle_rate(
    "MEMBERSHIP_LIST_THROTTLE_RATE", env("MEMBERSHIP_LIST_THROTTLE_RATE", default="60/min")
)
# Consulta de la auditoría (D-269), por usuario y empresa.
AUDIT_LOG_THROTTLE_RATE = throttle_rate(
    "AUDIT_LOG_THROTTLE_RATE", env("AUDIT_LOG_THROTTLE_RATE", default="60/min")
)
MEMBERSHIP_WRITE_THROTTLE_RATE = throttle_rate(
    "MEMBERSHIP_WRITE_THROTTLE_RATE", env("MEMBERSHIP_WRITE_THROTTLE_RATE", default="30/min")
)
# Cambios de la propia verificación en dos pasos, por usuario y empresa. Limita también los
# intentos de contraseña al configurarla.
TWO_FACTOR_WRITE_THROTTLE_RATE = throttle_rate(
    "TWO_FACTOR_WRITE_THROTTLE_RATE", env("TWO_FACTOR_WRITE_THROTTLE_RATE", default="10/min")
)
# Cambios de la propia contraseña, por usuario y empresa: limita los intentos de adivinar la
# actual desde una sesión abierta y olvidada.
PASSWORD_CHANGE_THROTTLE_RATE = throttle_rate(
    "PASSWORD_CHANGE_THROTTLE_RATE", env("PASSWORD_CHANGE_THROTTLE_RATE", default="10/hour")
)
# Campana de avisos: la interfaz la consulta cada cinco minutos y tras algunos cambios.
NOTICES_THROTTLE_RATE = throttle_rate(
    "NOTICES_THROTTLE_RATE", env("NOTICES_THROTTLE_RATE", default="60/min")
)
# Cambios del propio nombre, por usuario y empresa (cada uno deja una fila de auditoría).
PROFILE_NAME_THROTTLE_RATE = throttle_rate(
    "PROFILE_NAME_THROTTLE_RATE", env("PROFILE_NAME_THROTTLE_RATE", default="10/hour")
)
# Tiempo máximo por sentencia en las peticiones de informes (SET LOCAL, menor que
# DB_STATEMENT_TIMEOUT): un informe demasiado grande da 503 con un mensaje propio.
REPORT_STATEMENT_TIMEOUT = pg_duration(
    "REPORT_STATEMENT_TIMEOUT", env("REPORT_STATEMENT_TIMEOUT", default="15s")
)

# Correo saliente (invitaciones, D-152): SMTP genérico de Django configurado por
# variables de entorno; el proveedor se elige en P2. dev.py usa la consola y las pruebas
# locmem; prod.py exige servidor, remitente y cifrado (email_settings_problems).
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
# Segundos: el envío va en la petición (tras confirmar) hasta la cola de tareas (función 9).
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=10)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="")
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("EMAIL_USE_TLS y EMAIL_USE_SSL no pueden estar activos a la vez.")


def email_settings_problems(
    backend: str, host: str, port: int, from_email: str, use_tls: bool, use_ssl: bool
) -> list[str]:
    """Problemas de la configuración del correo en producción (vacío si está bien)."""
    problems = []
    if backend != "django.core.mail.backends.smtp.EmailBackend":
        problems.append("EMAIL_BACKEND debe ser el SMTP de Django en producción.")
    if not host:
        problems.append("EMAIL_HOST es obligatorio en producción.")
    if not 1 <= port <= 65535:
        problems.append("EMAIL_PORT no es un puerto válido.")
    if not from_email or "@" not in from_email or "\n" in from_email or "\r" in from_email:
        problems.append("DEFAULT_FROM_EMAIL es obligatorio en producción (p. ej. no-reply@...).")
    if not (use_tls or use_ssl):
        problems.append("El correo debe ir cifrado: EMAIL_USE_TLS o EMAIL_USE_SSL.")
    return problems


# Contraseña olvidada (D-266): vida del enlace (decisión del usuario) y envío en un hilo
# aparte, para que el tiempo de respuesta no revele si la cuenta existe.
PASSWORD_RESET_TTL = timedelta(hours=1)
EMAIL_IN_BACKGROUND = True

# Invitaciones (D-152). Caducidad fija de 72 horas (decisión del usuario, 2026-12-16) y
# tope de invitaciones abiertas y vigentes por empresa contra el abuso del envío.
INVITATION_TTL = timedelta(hours=72)
INVITATION_MAX_PENDING = 50
# Escrituras de invitaciones (alta, reenvío, revocación) por usuario y empresa.
INVITATION_WRITE_THROTTLE_RATE = throttle_rate(
    "INVITATION_WRITE_THROTTLE_RATE", env("INVITATION_WRITE_THROTTLE_RATE", default="30/min")
)
# Topes de envío de correos de invitación (revisión de seguridad M1), contados en la
# base con la empresa bloqueada (apps.core.invitations), no en la caché: intentos por
# empresa en las últimas 24 horas (altas y reenvíos, también de invitaciones revocadas o
# sustituidas) e intervalo mínimo entre envíos de la misma invitación. El máximo de
# intentos por invitación (5) es fijo: CHECK en la base (core 0015).
INVITATION_DAILY_SEND_LIMIT = env.int("INVITATION_DAILY_SEND_LIMIT", default=100)
if INVITATION_DAILY_SEND_LIMIT < 1:
    raise ImproperlyConfigured("INVITATION_DAILY_SEND_LIMIT debe ser al menos 1.")
INVITATION_RESEND_INTERVAL = timedelta(minutes=1)


def invitation_link_scheme(value: str, require_https: bool = False) -> str:
    if value not in ("http", "https") or (require_https and value != "https"):
        raise ImproperlyConfigured(f"INVITATION_LINK_SCHEME no es válido: {value!r}.")
    return value


def invitation_link_port(value: str) -> str:
    """Puerto del enlace (vacío: el del esquema). En desarrollo, el de Vite (5173)."""
    if value and not (value.isascii() and value.isdigit() and 1 <= int(value) <= 65535):
        raise ImproperlyConfigured(f"INVITATION_LINK_PORT no es válido: {value!r}.")
    return value


# Enlace: <esquema>://<subdominio>.<TENANT_BASE_DOMAIN>[:<puerto>]/invitacion#token=...
INVITATION_LINK_SCHEME = invitation_link_scheme(env("INVITATION_LINK_SCHEME", default="https"))
INVITATION_LINK_PORT = invitation_link_port(env("INVITATION_LINK_PORT", default=""))

# JWT: acceso corto y refresh rotativo con lista negra, para poder revocar.
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    # Los tokens llevan un hash de la contraseña: cambiarla invalida los ya emitidos.
    "CHECK_REVOKE_TOKEN": True,
}
# Duración máxima absoluta de una sesión desde el login, aunque se renueve el refresh.
JWT_SESSION_MAX_AGE = timedelta(hours=env.int("JWT_SESSION_MAX_AGE_HOURS", default=24))

# Cookie del refresh token (apps.core.auth): httpOnly, SameSite=Strict, Path=/, sin
# Domain. Secure siempre en producción (prod.py lo fuerza); solo desarrollo lo desactiva
# (HTTP). Con un subdominio por cliente (D-111), en producción el nombre DEBE llevar el
# prefijo __Host- (prod.py lo exige): el navegador solo la acepta con Secure, Path=/ y sin
# Domain, así que otro subdominio (otro cliente) no puede plantar una cookie con ese
# nombre para este host (cookie tossing). En desarrollo (HTTP, sin Secure) el navegador
# descartaría una cookie __Host- o __Secure-: dev.py usa un nombre sin prefijo.
# El nombre se valida al arrancar (refresh_cookie_name).
_COOKIE_TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")  # token de RFC 6265 / 7230
_RESERVED_COOKIE_NAMES = {"sessionid", "csrftoken", "django_language"}
HOST_COOKIE_PREFIX = "__Host-"
_COOKIE_PREFIXES = ("__host-", "__secure-")


def refresh_cookie_name(
    value: str,
    reserved: set[str] = _RESERVED_COOKIE_NAMES,
    *,
    require_host_prefix: bool = False,
    forbid_prefixes: bool = False,
) -> str:
    """Nombre de la cookie del refresh: un token de RFC 6265 (sin espacios, ``=``, ``;``,
    comillas ni otros separadores) y distinto de las cookies de Django (sesión, CSRF,
    idioma). ``require_host_prefix`` (producción): debe empezar exactamente por
    ``__Host-``. ``forbid_prefixes`` (desarrollo por HTTP): sin ``__Host-`` ni
    ``__Secure-``, que el navegador descarta sin ``Secure``. ``__Secure-`` no se admite
    nunca: permitiría a la cookie un atributo ``Domain`` y no protege del cookie tossing
    entre subdominios. Si no se cumple, la aplicación no arranca."""
    if not isinstance(value, str) or not _COOKIE_TOKEN.fullmatch(value):
        raise ImproperlyConfigured(f"JWT_REFRESH_COOKIE_NAME no es un nombre válido: {value!r}.")
    if value.lower() in {name.lower() for name in reserved}:
        raise ImproperlyConfigured(
            f"JWT_REFRESH_COOKIE_NAME coincide con una cookie de Django: {value!r}."
        )
    lower = value.lower()
    if lower.startswith("__secure-"):
        raise ImproperlyConfigured(
            "JWT_REFRESH_COOKIE_NAME no puede usar el prefijo __Secure- (usa __Host-)."
        )
    if lower.startswith("__host-") and not value.startswith(HOST_COOKIE_PREFIX):
        raise ImproperlyConfigured("El prefijo de JWT_REFRESH_COOKIE_NAME debe escribirse __Host-.")
    if require_host_prefix and (
        not value.startswith(HOST_COOKIE_PREFIX) or len(value) == len(HOST_COOKIE_PREFIX)
    ):
        raise ImproperlyConfigured(
            "En producción JWT_REFRESH_COOKIE_NAME debe empezar por __Host-."
        )
    if forbid_prefixes and lower.startswith(_COOKIE_PREFIXES):
        raise ImproperlyConfigured(
            "En desarrollo (HTTP) JWT_REFRESH_COOKIE_NAME no puede usar __Host- ni __Secure-."
        )
    return value


JWT_REFRESH_COOKIE_NAME = refresh_cookie_name(
    env("JWT_REFRESH_COOKIE_NAME", default="__Host-erp_refresh")
)
JWT_REFRESH_COOKIE_SECURE = True


def two_factor_keys(values: list[str], *, required: bool = False) -> list[str]:
    """Claves Fernet que cifran los secretos de la verificación en dos pasos. La primera
    cifra y todas descifran: para rotar, se añade la nueva delante. Obligatorias en
    producción; en desarrollo y pruebas, sin valor, se deriva una de ``SECRET_KEY``."""
    if not values:
        if required:
            raise ImproperlyConfigured("TWO_FACTOR_ENCRYPTION_KEYS es obligatorio en producción.")
        digest = hashlib.sha256(f"two-factor:{SECRET_KEY}".encode()).digest()
        return [base64.urlsafe_b64encode(digest).decode()]
    for key in values:
        try:
            Fernet(key)
        except ValueError:
            raise ImproperlyConfigured(
                "TWO_FACTOR_ENCRYPTION_KEYS contiene una clave Fernet no válida."
            ) from None
    return values


TWO_FACTOR_ENCRYPTION_KEYS = two_factor_keys(env.list("TWO_FACTOR_ENCRYPTION_KEYS", default=[]))
# Copias de seguridad (apps.core.backups, docs/copias-de-seguridad.md). Rol de solo lectura con
# BYPASSRLS: fuera de DATABASES a propósito, para que la aplicación no pueda usarlo.
BACKUP_DATABASE = env.db("BACKUP_DATABASE_URL") if env("BACKUP_DATABASE_URL", default="") else None
BACKUP_DIR = env("BACKUP_DIR", default="")
# La primera clave cifra; las demás solo descifran copias anteriores.
BACKUP_ENCRYPTION_KEYS = env.list("BACKUP_ENCRYPTION_KEYS", default=[])
# Carpeta de pg_dump y pg_restore; vacía, se buscan en el PATH.
BACKUP_PG_BIN = env("BACKUP_PG_BIN", default="")
# Cookie «recordar este dispositivo»; mismo prefijo y atributos que la del refresh.
TWO_FACTOR_DEVICE_COOKIE_NAME = "__Host-erp_device"
# Periodo de gracia para refresh concurrentes entre pestañas (apps.core.auth,
# RefreshSerializer._grace_access). 0 lo desactiva. Máximo 60 s.
_grace = env.int("JWT_REFRESH_REUSE_GRACE_SECONDS", default=5)
if not 0 <= _grace <= 60:
    raise ImproperlyConfigured("JWT_REFRESH_REUSE_GRACE_SECONDS debe estar entre 0 y 60.")
JWT_REFRESH_REUSE_GRACE = timedelta(seconds=_grace)

# Origen: esquema + host en minúsculas (etiquetas no vacías, sin guion al principio ni
# al final, SIN punto final: "https://a.com." es otro origen para el navegador y se
# saltaría la comparación con el dominio base) + puerto opcional.
_ORIGIN_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_ORIGIN = re.compile(rf"^https?://{_ORIGIN_LABEL}(?:\.{_ORIGIN_LABEL})*(:[0-9]{{1,5}})?$")


def trusted_origins(name: str, values: list[str], require_https: bool = False) -> list[str]:
    """Orígenes (esquema://host[:puerto], sin ruta) que pueden usar refresh y logout
    además del propio backend."""
    for value in values:
        if not _ORIGIN.fullmatch(value) or (require_https and not value.startswith("https://")):
            raise ImproperlyConfigured(f"{name}: origen no válido {value!r}.")
    return values


AUTH_TRUSTED_ORIGINS = trusted_origins(
    "AUTH_TRUSTED_ORIGINS", env.list("AUTH_TRUSTED_ORIGINS", default=[])
)

# Dominio base de los subdominios de empresa (D-111): cada cliente entra por
# <subdominio>.<TENANT_BASE_DOMAIN> y la empresa activa sale del Host
# (apps.core.subdomains). Obligatorio en producción (prod.py); en desarrollo "localhost"
# (empresa-a.localhost). Vacío: ningún host resuelve empresa.
_DOMAIN_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_BASE_DOMAIN = re.compile(rf"{_DOMAIN_LABEL}(?:\.{_DOMAIN_LABEL})*", re.ASCII)


def tenant_base_domain(value: str, required: bool = False) -> str:
    """Valida ``TENANT_BASE_DOMAIN``: nombre de dominio en minúsculas ASCII, sin puerto,
    sin punto inicial ni final y sin comodines. Si no, la aplicación no arranca."""
    if not isinstance(value, str):
        raise ImproperlyConfigured("TENANT_BASE_DOMAIN no es válido.")
    if not value:
        if required:
            raise ImproperlyConfigured("TENANT_BASE_DOMAIN es obligatorio en producción.")
        return value
    if len(value) > 200 or not _BASE_DOMAIN.fullmatch(value):
        raise ImproperlyConfigured(f"TENANT_BASE_DOMAIN no es un dominio válido: {value!r}.")
    return value


TENANT_BASE_DOMAIN = tenant_base_domain(env("TENANT_BASE_DOMAIN", default=""))


def origin_host(origin: str) -> str:
    """Host de un origen ``esquema://host[:puerto]`` (sin puerto, en minúsculas, sin
    punto final)."""
    rest = origin.split("://", 1)[-1]
    host = rest.rsplit(":", 1)[0] if rest.count(":") == 1 else rest
    return host.lower().rstrip(".")


def reject_tenant_origins(name: str, values: list[str], base_domain: str) -> list[str]:
    """Prohíbe en una lista de orígenes de confianza el dominio base, sus subdominios y
    los comodines (D-111): un origen así podría actuar sobre la sesión de OTRA empresa
    (``SameSite`` no separa subdominios del mismo sitio; la barrera entre clientes es la
    comprobación del origen propio). Si no, la aplicación no arranca."""
    base = base_domain.lower()
    for value in values:
        host = origin_host(value)
        if "*" in value or host == base or host.endswith(f".{base}"):
            raise ImproperlyConfigured(
                f"{name} no puede incluir el dominio base, sus subdominios ni comodines: {value!r}."
            )
    return values


# AUTH_TRUSTED_ORIGINS nunca admite el dominio base ni sus subdominios, en ningún
# entorno (dev.py, test.py y prod.py lo vuelven a aplicar con su propio dominio base).
reject_tenant_origins("AUTH_TRUSTED_ORIGINS", AUTH_TRUSTED_ORIGINS, TENANT_BASE_DOMAIN)


def admin_host(
    value: str, base_domain: str, allowed_hosts: list[str], required: bool = False
) -> str:
    """Valida ``DJANGO_ADMIN_HOST``: el único Host en el que responde ``/admin/``
    (apps.core.middleware.AdminHostMiddleware; en cualquier otro, 404). Nombre de dominio
    (o IP) en minúsculas, sin puerto ni punto final, que NO sea el dominio base ni uno de
    sus subdominios (el admin no debe compartir sitio con los clientes) y que esté en
    ALLOWED_HOSTS. Vacío: el admin no responde en ningún host; ``required`` (admin activo
    en producción) lo prohíbe. Si no se cumple, la aplicación no arranca."""
    if not isinstance(value, str):
        raise ImproperlyConfigured("DJANGO_ADMIN_HOST no es válido.")
    if not value:
        if required:
            raise ImproperlyConfigured(
                "DJANGO_ADMIN_HOST es obligatorio con DJANGO_ADMIN_ENABLED activo."
            )
        return value
    if len(value) > 200 or not _BASE_DOMAIN.fullmatch(value):
        raise ImproperlyConfigured(f"DJANGO_ADMIN_HOST no es un nombre de host válido: {value!r}.")
    base = base_domain.lower()
    if base and (value == base or value.endswith(f".{base}")):
        raise ImproperlyConfigured(
            f"DJANGO_ADMIN_HOST no puede ser el dominio base ni un subdominio suyo: {value!r}."
        )
    if not validate_host(value, allowed_hosts):
        raise ImproperlyConfigured(f"DJANGO_ADMIN_HOST debe estar en ALLOWED_HOSTS: {value!r}.")
    return value


# El admin de Django solo se activa explícitamente (en producción, restringido por red) y
# solo responde en su host dedicado, DJANGO_ADMIN_HOST.
ADMIN_ENABLED = env.bool("DJANGO_ADMIN_ENABLED", default=False)
# Cada entorno (dev.py, test.py, prod.py) lo fija con su dominio base y su ALLOWED_HOSTS.
ADMIN_HOST = ""
