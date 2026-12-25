"""Autenticación de la API: JWT ligado a la empresa del Host (D-111).

Módulo aparte de ``apps.core.auth`` porque DRF lo importa al cargar sus ajustes
(``DEFAULT_AUTHENTICATION_CLASSES``): no debe importar vistas ni el manejador de errores.
"""

from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken

from .subdomains import company_for_request

# Empresa del Host en el que se inició la sesión. Va en el refresh y en el access.
COMPANY_CLAIM = "cid"
INVALID_TOKEN_MESSAGE = "Token no válido o caducado."  # noqa: S105 (mensaje, no clave)


def token_matches_host(payload, request) -> bool:
    """El claim ``cid`` del token es el id de la empresa del Host de la petición.

    Falla cerrado: sin empresa en el Host (dominio raíz, host desconocido o mal formado)
    o sin claim (tokens anteriores a D-111) devuelve False. No mira si la empresa está
    activa ni la membresía (de eso se ocupan ``resolve_membership`` y el login).
    """
    company = company_for_request(request)
    claim = payload.get(COMPANY_CLAIM)
    if company is None or isinstance(claim, bool) or not isinstance(claim, int):
        return False
    return claim == company.pk


class CompanyJWTAuthentication(JWTAuthentication):
    """``JWTAuthentication`` de simplejwt más la empresa: el access solo vale en el Host
    de la empresa con la que se inició la sesión (claim ``cid``). Si no, 401 (token no
    válido), con el mismo mensaje en todos los casos. Es la ÚNICA autenticación de la
    API: la cookie del refresh no autentica ninguna petición (solo la leen refresh y
    logout)."""

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, validated = result
        company_for_request(request, user)  # empresa y membresía en una sola consulta
        if not token_matches_host(validated, request):
            raise InvalidToken(INVALID_TOKEN_MESSAGE)
        return user, validated
