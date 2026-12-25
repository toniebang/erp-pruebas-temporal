from django.db import connection, transaction
from rest_framework import generics, status
from rest_framework.exceptions import AuthenticationFailed, NotAuthenticated
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from . import audit_log, two_factor
from .api import CompanyScopedMixin
from .auth import (
    MAX_DUPLICATE_COOKIES_REVOKED,
    LoginEmailThrottle,
    LoginOriginCheck,
    LoginSerializer,
    RefreshCookieCsrfCheck,
    RefreshSerializer,
    auth_exception_handler,
    delete_refresh_cookie,
    read_refresh_cookie,
    refresh_cookie_values,
    revoke_all_tokens,
    revoke_session,
    set_refresh_cookie,
)
from .fields import NoQueryParamsSerializer
from .models import Role
from .serializers import MeSerializer
from .tenancy import require_current_company_id
from .throttling import CompanyReadThrottle, FirstRejectionThrottleMixin


class HealthView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return Response({"status": "ok"})


class LoginView(FirstRejectionThrottleMixin, TokenObtainPairView):
    """``{"email", "password"}`` → ``{"access"}`` y la cookie del refresh (httpOnly).
    El refresh no va en el cuerpo. Con la verificación en dos pasos activa y un navegador
    no recordado, ``{"two_factor": {"challenge"}}`` y ninguna cookie.

    Si llega ``Origin``, debe ser un origen permitido
    (``LoginOriginCheck``); si no, 403. La sesión es de la empresa del Host (D-111): en
    un Host sin empresa o de una empresa en la que el usuario no tiene membresía activa,
    la misma respuesta que una contraseña errónea (``LoginSerializer``).

    ``Cache-Control: no-store`` en todas las respuestas de /api/ lo pone
    ``apps.core.middleware.ApiNoStoreMiddleware``."""

    serializer_class = LoginSerializer
    permission_classes = [LoginOriginCheck]
    # Orden: primero por IP; el de cuenta solo si pasa el de IP (FirstRejectionThrottleMixin).
    throttle_classes = [ScopedRateThrottle, LoginEmailThrottle]
    throttle_scope = "login"

    def get_exception_handler(self):
        return auth_exception_handler

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if "refresh" in response.data:  # sin él, falta el segundo paso (2FA)
            set_refresh_cookie(response, response.data.pop("refresh"))
        return response


class RefreshView(FirstRejectionThrottleMixin, TokenRefreshView):
    """Sin cuerpo: lee el refresh de la cookie, lo rota y devuelve ``{"access"}`` con la
    cookie nueva. En el periodo de gracia (refresh concurrente de otra pestaña) devuelve
    solo ``{"access"}`` y no toca la cookie. Si el refresh no vale (401), borra la cookie.
    Si la cabecera Cookie trae la cookie del refresh más de una vez (posible cookie
    inyectada con otra ruta o dominio), 401 y la borra, sin rotar ni revocar nada."""

    serializer_class = RefreshSerializer
    permission_classes = [RefreshCookieCsrfCheck]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "refresh"

    def get_exception_handler(self):
        return auth_exception_handler

    def post(self, request, *args, **kwargs):
        if len(refresh_cookie_values(request)) > 1:
            raise InvalidToken("Sesión no válida. Vuelve a iniciar sesión.")
        raw = read_refresh_cookie(request)
        if raw is None:
            raise InvalidToken("No hay ninguna sesión iniciada.")
        serializer = self.get_serializer(data={"refresh": raw})
        try:
            serializer.is_valid(raise_exception=True)
        except TokenError as e:
            raise InvalidToken(e.args[0]) from None
        data = serializer.validated_data
        response = Response({"access": data["access"]}, status=status.HTTP_200_OK)
        if "refresh" in data:
            set_refresh_cookie(response, data["refresh"])
        return response

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if isinstance(exc, (InvalidToken, AuthenticationFailed, NotAuthenticated)):
            delete_refresh_cookie(response)
        return response


class LogoutView(APIView):
    """Revoca la sesión del refresh de la cookie (ese token y todos los de su sesión,
    también un sucesor recién rotado por otra pestaña: ``revoke_session``) y borra la
    cookie. No exige access token: tener la cookie basta para revocarla (con la
    protección CSRF de ``RefreshCookieCsrfCheck``). Siempre 204, aunque no haya cookie o
    ya no valga. Si la cookie viene repetida, revoca la sesión de cada valor (hasta
    ``MAX_DUPLICATE_COOKIES_REVOKED``): así tampoco sobrevive una cookie inyectada. El
    access caduca solo en 15 minutos."""

    authentication_classes: list = []
    permission_classes = [RefreshCookieCsrfCheck]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "logout"

    def post(self, request):
        values = refresh_cookie_values(request)
        if len(values) > 1:
            raws = list(dict.fromkeys(v for v in values if v))[:MAX_DUPLICATE_COOKIES_REVOKED]
        else:
            raws = [raw] if (raw := read_refresh_cookie(request)) else []
        for raw in raws:
            revoke_session(raw, request)  # caducado o falso: no hace nada
        response = Response(status=status.HTTP_204_NO_CONTENT)
        delete_refresh_cookie(response)
        return response


class LogoutAllView(APIView):
    """Cierra todas las sesiones del usuario (revoca todos sus refresh tokens, de TODAS
    sus empresas: la identidad y la contraseña son globales) y borra la cookie de este
    navegador. Exige access token de la empresa del Host (no lee la cookie). También deja
    de recordar sus dispositivos en la verificación en dos pasos."""

    def post(self, request):
        revoke_all_tokens(request.user.pk)
        two_factor.forget_all_devices(request.user.pk)
        response = Response(status=status.HTTP_204_NO_CONTENT)
        delete_refresh_cookie(response)
        return response


class MeView(CompanyScopedMixin, APIView):
    """Usuario, empresa del Host y rol (D-111). Exige membresía activa en la empresa del
    Host, como cualquier endpoint de empresa: si no, 403 "No tienes acceso a esta
    empresa.".

    ``today``: fecha de hoy del servidor (AAAA-MM-DD) en la zona de la aplicación
    (Africa/Malabo), la misma que usan los servicios y los triggers contables."""

    action_roles = {"get": (Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER, Role.HR)}
    allow_without_two_factor = True  # dice a la interfaz que falta configurarla

    def get(self, request):
        # Import tardío: accounting depende de core.
        from apps.accounting.services import today

        return Response({**MeSerializer(request.membership).data, "today": today().isoformat()})


class AuditLogBase(CompanyScopedMixin, generics.GenericAPIView):
    """Consulta de la auditoría (``audit_log``, D-269): solo administradores.

    Fuera de ATOMIC_REQUESTS, como los informes (``report_views``): el contador del límite
    se guarda antes de consultar, así que también cuentan las peticiones que acaban en
    error (una página que no existe o una consulta cancelada), que cuestan lo mismo."""

    action_roles = {"get": (Role.ADMIN,)}

    @classmethod
    def as_view(cls, **initkwargs):
        return transaction.non_atomic_requests(super().as_view(**initkwargs))

    def get_throttles(self):
        return [CompanyReadThrottle("audit_log", "AUDIT_LOG_THROTTLE_RATE")]

    def handle_exception(self, exc):
        # Como ``ReportView``: la transacción de la empresa se deshace antes de abrir otra.
        self._company_stack.__exit__(type(exc), exc, exc.__traceback__)
        with transaction.atomic():
            return super().handle_exception(exc)


class AuditLogListView(AuditLogBase):
    """Registros de la empresa del Host, con filtros."""

    action_roles = {"get": (Role.ADMIN,)}

    def get(self, request):
        query = audit_log.AuditLogQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        audit_log.limit_query_time()
        rows = self.paginate_queryset(audit_log.filtered(**query.validated_data))
        return self.get_paginated_response(audit_log.serialize(rows, require_current_company_id()))


class AuditLogPeopleView(AuditLogBase):
    """Personas con algún registro en la auditoría, para el filtro."""

    def get(self, request):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        audit_log.limit_query_time()
        return Response({"results": audit_log.people(require_current_company_id())})
