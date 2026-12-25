"""Límites de frecuencia: escrituras y lecturas de informes por usuario y empresa, y corte
en el primer rechazo."""

from contextlib import suppress

from django.conf import settings
from django.db import DatabaseError
from rest_framework.throttling import SimpleRateThrottle

# Atributo de la HttpRequest de Django con los límites de lectura que la han contado.
_COUNTED_READS = "_counted_reads"


class CompanyWriteThrottle(SimpleRateThrottle):
    """Escrituras por (usuario, empresa): ``ACCOUNTING_WRITE_THROTTLE_RATE`` (60/min).

    Se aplica después de los permisos (DRF comprueba los límites al final de
    ``initial``), así que la membresía ya está resuelta. La caché es la de Postgres y va
    en la transacción de la petición: solo cuentan las peticiones que se confirman.
    """

    scope = "company_write"

    def get_rate(self):
        return settings.ACCOUNTING_WRITE_THROTTLE_RATE

    def get_cache_key(self, request, view):
        membership = getattr(request, "membership", None)
        if membership is None or not request.user.is_authenticated:
            return None
        ident = f"{request.user.pk}:{membership.company_id}"
        return self.cache_format % {"scope": self.scope, "ident": ident}


class CompanyReadThrottle(CompanyWriteThrottle):
    """Lecturas por (usuario, empresa) y ámbito (el ámbito y el nombre del ajuste con el
    ritmo se pasan al crearlo; contadores separados por ámbito).

    QUÉ CUENTA depende de la transacción de la vista (la caché es la de Postgres):
    - Vistas fuera de la transacción de la petición (``non_atomic_requests``: los
      informes de ``apps.accounting.report_views`` y el libro de facturas): el contador
      se guarda en autocommit antes de la consulta y cuentan TODAS las peticiones que
      pasan los permisos, también las que acaban en error (400, 404, 503).
    - Vistas en la transacción de la petición (``ATOMIC_REQUESTS``: listas de terceros,
      asientos, facturas, usuarios y nómina, configuración y datos fiscales): un error
      deshace también el contador. ``FailedReadsMiddleware`` lo vuelve a guardar en un
      5xx y en el 404 de una lista: una página que no existe hace antes el recuento, que
      con una búsqueda es caro. No cuentan el 400 (falla antes de consultar) ni el 404 de
      un documento (una lectura por su id: no cuesta nada). Esas vistas
      comparten la función de vista con escrituras (GET y POST en la misma URL), que sí
      necesitan la transacción, así que no se pueden sacar de ella solo para el GET.
    """

    def __init__(self, scope: str, rate_setting: str):
        self.scope = scope
        self.rate_setting = rate_setting
        super().__init__()

    def get_rate(self):
        return getattr(settings, self.rate_setting)

    def throttle_success(self):
        allowed = super().throttle_success()
        self.request.__dict__.setdefault(_COUNTED_READS, []).append(self)
        return allowed

    def allow_request(self, request, view):
        self.request = getattr(request, "_request", request)
        return super().allow_request(request, view)


class FailedReadsMiddleware:
    """Conserva el contador de las lecturas que fallan después de consultar. Corre fuera de
    la transacción de la petición, cuando ya se ha deshecho."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        match = request.resolver_match
        missing_page = response.status_code == 404 and match and not match.kwargs
        if missing_page or response.status_code >= 500:
            for throttle in getattr(request, _COUNTED_READS, ()):
                # ``history`` ya incluye esta petición: repetirlo no la cuenta dos veces.
                # Si la base falla, la respuesta ya está hecha y no cambia.
                with suppress(DatabaseError):
                    throttle.cache.set(throttle.key, throttle.history, throttle.duration)
        return response


class FirstRejectionThrottleMixin:
    """Evalúa los límites en orden y se detiene en el primero que rechaza.

    DRF evalúa siempre todos (para calcular la espera máxima) y cada uno que pasa
    registra el intento. En login eso hacía que, con la IP ya bloqueada, el límite por
    email siguiera creando una clave por cada email nuevo. Con este orden (IP primero),
    una petición bloqueada por IP no toca los demás contadores.
    """

    def check_throttles(self, request):
        for throttle in self.get_throttles():
            if not throttle.allow_request(request, self):
                self.throttled(request, throttle.wait())


class WriteThrottleMixin:
    """ViewSets: aplica ``CompanyWriteThrottle`` a las acciones de ``write_actions``."""

    write_actions: frozenset[str] = frozenset()

    def get_throttles(self):
        throttles = list(super().get_throttles())
        if self.action in self.write_actions:
            throttles.append(CompanyWriteThrottle())
        return throttles
