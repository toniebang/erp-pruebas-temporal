"""Middleware propio de la API."""

from django.conf import settings
from django.http import Http404
from django.http.request import split_domain_port
from django.utils.cache import add_never_cache_headers

API_PREFIX = "/api/"
ADMIN_URL = "admin/"  # config.urls
ADMIN_PREFIX = f"/{ADMIN_URL}"


class ApiNoStoreMiddleware:
    """``Cache-Control: no-store`` (y ``private``, ``max-age=0``) en TODAS las respuestas
    de /api/: datos contables, tokens, errores y las respuestas con ``Set-Cookie`` del
    refresh (también 401, 403, 404, 429 y las que no pasan por DRF). Ni el navegador ni
    un proxy intermedio deben guardar copia de ninguna."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path_info.startswith(API_PREFIX):
            add_never_cache_headers(response)
        return response


class AdminHostMiddleware:
    """El admin de Django solo responde en ``settings.ADMIN_HOST`` (host dedicado, fuera
    del dominio de clientes y restringido por red). En cualquier otro Host (subdominios de
    empresa, dominio raíz) ``/admin`` y todo lo que cuelga de ``/admin/`` dan 404, igual
    que una ruta inexistente. Sin ADMIN_HOST, en ninguno. Va antes que CommonMiddleware:
    ni siquiera la redirección de ``/admin`` a ``/admin/`` delata que existe."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if path == ADMIN_PREFIX.rstrip("/") or path.startswith(ADMIN_PREFIX):
            # get_host() valida contra ALLOWED_HOSTS (si no, 400); split_domain_port pasa
            # a minúsculas y quita el puerto y el punto final.
            host, _port = split_domain_port(request.get_host())
            if not settings.ADMIN_HOST or host != settings.ADMIN_HOST:
                raise Http404
        return self.get_response(request)
