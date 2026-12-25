"""Subdominio de cada empresa y resolución de la empresa por el ``Host`` (D-111).

Cada cliente entra por ``<subdominio>.<TENANT_BASE_DOMAIN>`` y la dirección determina la
empresa. El subdominio lo asigna el proveedor al dar de alta la empresa (comando
``create_company``) y es fijo: no se cambia por la API; solo con el comando interno
``change_company_subdomain``, que deja auditoría.

Este módulo es el ÚNICO sitio con la regla de formato y la lista de nombres reservados.
El modelo (``Company.Meta.constraints``) los convierte en CHECK de la base de datos, así
que cambiar la lista obliga a crear una migración (``makemigrations --check`` lo detecta).
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http.request import split_domain_port

# 3 a 40 caracteres: letras minúsculas ASCII, dígitos y guiones, sin guion al principio
# ni al final. Además no puede contener "--" (evita los prefijos punycode "xn--").
SUBDOMAIN_CORE = r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])"
# Para Postgres (CHECK): anclada con ^ y $ (en Postgres $ es el final del texto).
SUBDOMAIN_DB_REGEX = rf"^{SUBDOMAIN_CORE}$"
SUBDOMAIN_MAX_LENGTH = 40
# Nombre de la restricción única de core_company.subdomain (core 0011).
SUBDOMAIN_UNIQUE_CONSTRAINT = "company_subdomain_unique"
_SUBDOMAIN_RE = re.compile(SUBDOMAIN_CORE, re.ASCII)

# Nombres que no puede tener ninguna empresa: servicios propios (web, correo, DNS,
# identidad, pagos), nombres que un usuario podría tomar por páginas del proveedor
# (soporte, cuenta, facturación... en español, francés e inglés) y la marca. Ordenada
# (orden estable para la migración y las pruebas). Los de menos de 3 caracteres ("id",
# "mx", "ns") ya los impide el formato; se listan para que la intención quede escrita.
# Cambiarla exige una migración (el CHECK de la base se genera de esta lista).
RESERVED_SUBDOMAINS: tuple[str, ...] = tuple(
    sorted(
        {
            # Servicios y plataforma
            "admin", "api", "app", "apps", "assets", "auth", "backend", "beta", "blog",
            "cdn", "ci", "console", "dashboard", "demo", "dev", "docs", "files", "frontend",
            "git", "grafana", "img", "images", "internal", "intranet", "localhost",
            "media", "metrics", "monitor", "panel", "preprod", "prod", "public",
            "sandbox", "staging", "static", "status", "system", "test", "uploads", "vpn",
            "www", "www1", "www2",
            # Correo y DNS
            "abuse", "autoconfig", "autodiscover", "email", "ftp", "hostmaster", "imap",
            "mail", "mx", "no-reply", "noreply", "ns", "ns1", "ns2", "ns3", "ns4", "pop",
            "pop3", "postmaster", "smtp", "webmail",
            # Identidad y sesión
            "account", "accounts", "compte", "connexion", "cuenta", "id", "inscription",
            "login", "logout", "oauth", "registro", "secure", "security", "seguridad",
            "signin", "signup", "sso",
            # Soporte, facturación y pagos
            "aide", "ayuda", "billing", "facturacion", "facturation", "help", "pay",
            "payment", "payments", "portal", "soporte", "support",
            # Marca
            "erp", "ohada", "ohadaerp",
        }
    )
)  # fmt: skip

FORMAT_MESSAGE = (
    "El subdominio debe tener de 3 a 40 caracteres: letras minúsculas sin acentos, "
    "dígitos y guiones, sin guion al principio ni al final y sin dos guiones seguidos."
)
RESERVED_MESSAGE = "Ese subdominio está reservado."


def subdomain_error(value: object) -> str | None:
    """Mensaje de error si ``value`` no es un subdominio válido; None si lo es."""
    if not isinstance(value, str) or not _SUBDOMAIN_RE.fullmatch(value) or "--" in value:
        return FORMAT_MESSAGE
    if value in RESERVED_SUBDOMAINS:
        return RESERVED_MESSAGE
    return None


def is_subdomain_taken_error(exc: BaseException) -> bool:
    """La excepción (``IntegrityError`` de Django o de psycopg) es la violación de la
    restricción única del subdominio, y no otra."""
    cause = getattr(exc, "__cause__", None) or exc
    diag = getattr(cause, "diag", None)
    return (
        getattr(cause, "sqlstate", None) == "23505"
        and getattr(diag, "constraint_name", None) == SUBDOMAIN_UNIQUE_CONSTRAINT
    )


def validate_subdomain(value: object) -> None:
    """Validador (formularios del admin y servicios): lanza ``ValidationError``."""
    message = subdomain_error(value)
    if message is not None:
        raise ValidationError(message, code="invalid_subdomain")


def subdomain_from_host(host: str, base_domain: str | None = None) -> str | None:
    """Subdominio de empresa contenido en ``host`` o None.

    ``host`` es el de ``request.get_host()`` (ya validado contra ``ALLOWED_HOSTS``). Sin
    puerto y en minúsculas, debe ser exactamente ``<subdominio>.<TENANT_BASE_DOMAIN>``
    con UNA sola etiqueta de subdominio y con formato válido. Cualquier otra forma (el
    dominio raíz, dos etiquetas, un punto final, una IP, un nombre reservado) no
    resuelve ninguna empresa.
    """
    base = (settings.TENANT_BASE_DOMAIN if base_domain is None else base_domain).lower()
    if not base or not isinstance(host, str):
        return None
    # Solo ASCII, ANTES de pasar a minúsculas: str.lower() convierte algunos caracteres
    # Unicode en ASCII (el signo Kelvin U+212A pasa a "k") y un Host no ASCII resolvería
    # la empresa de otro nombre.
    if not host.isascii():
        return None
    host = host.lower()
    domain, port = split_domain_port(host)
    # split_domain_port quita el punto final ("a.base." -> "a.base"): no se admite.
    raw_domain = host[: -(len(port) + 1)] if port else host
    if not domain or raw_domain.endswith("."):
        return None
    suffix = "." + base
    if not domain.endswith(suffix):
        return None
    label = domain[: -len(suffix)]
    if "." in label or subdomain_error(label) is not None:
        return None
    return label


_UNRESOLVED = object()


def _django_request(request):
    return getattr(request, "_request", request)


def company_for_request(request, user=None):
    """Empresa del ``Host`` de la petición (activa o no) o None. Se calcula una vez por
    petición y se guarda en la ``HttpRequest`` de Django (sirve con la ``Request`` de DRF).

    Con ``user`` (lo pasa la autenticación), busca en la misma consulta la membresía del
    usuario en esa empresa (activa o no) y la guarda para ``membership_candidate``: así
    resolver la empresa no añade consultas a la petición. Si no hay membresía, busca la
    empresa sola.

    No decide el acceso: eso lo hacen la autenticación (claim de empresa del token),
    ``resolve_membership`` y el login.
    """
    from .models import Company, Membership

    django_request = _django_request(request)
    cached = getattr(django_request, "_tenant_company", _UNRESOLVED)
    if cached is not _UNRESOLVED:
        return cached
    subdomain = subdomain_from_host(django_request.get_host())
    company = None
    if subdomain is not None:
        if user is not None and user.pk is not None:
            membership = (
                Membership.objects.select_related("company", "two_factor")
                .filter(user_id=user.pk, company__subdomain=subdomain)
                .first()
            )
            if membership is not None:
                django_request._tenant_membership = membership
                company = membership.company
        if company is None:
            # Lectura libre de core_company (RLS core 0006): aún no hay empresa activa.
            company = Company.all_objects.filter(subdomain=subdomain).first()
    django_request._tenant_company = company
    return company


def membership_candidate(request, user):
    """Membresía (activa o no) de ``user`` en la empresa del Host, si la autenticación ya
    la cargó en esta petición; si no, None (hay que consultarla)."""
    membership = getattr(_django_request(request), "_tenant_membership", None)
    if membership is None or user is None or membership.user_id != user.pk:
        return None
    return membership
