"""API de la verificación en dos pasos: segundo paso del login y gestión propia."""

from rest_framework import serializers, status
from rest_framework.exceptions import AuthenticationFailed, Throttled
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import two_factor
from .api import CompanyScopedMixin
from .auth import (
    LoginOriginCheck,
    LoginSerializer,
    auth_exception_handler,
    lock_login_access,
    set_refresh_cookie,
)
from .fields import StrictBooleanField, StrictFieldsMixin
from .models import Role
from .subdomains import company_for_request
from .tenancy import company_context
from .text import no_control_chars
from .throttling import CompanyReadThrottle

INVALID_CODE = {"detail": "El código no es válido o ya se ha usado.", "code": "invalid_code"}


class CodeInput(StrictFieldsMixin, serializers.Serializer):
    code = serializers.CharField(max_length=40, validators=[no_control_chars])


class VerifyInput(CodeInput):
    challenge = serializers.CharField(max_length=1000)
    remember = StrictBooleanField(default=False)


class SetupInput(StrictFieldsMixin, serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False)
    code = serializers.CharField(max_length=40, required=False, validators=[no_control_chars])


class LoginVerifyView(APIView):
    """Segundo paso: ``{challenge, code, remember}`` → lo mismo que el login. Todo error de
    código es un 401 con ``code``: ``invalid_code`` (se puede reintentar) o
    ``challenge_expired`` (hay que volver a escribir la contraseña)."""

    authentication_classes: list = []
    permission_classes = [LoginOriginCheck]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "two_factor"

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'  # 401 y no 403, como el login

    def get_exception_handler(self):
        return auth_exception_handler  # confirma el contador de fallos

    def post(self, request):
        data = VerifyInput(data=request.data)
        data.is_valid(raise_exception=True)
        data = data.validated_data
        company = company_for_request(request)
        membership = two_factor.read_challenge(data["challenge"], company)
        if membership is None or not lock_login_access(membership.user_id, company, exclusive=True):
            self._expired()
        row = two_factor.locked_row(membership)
        if row is None:
            self._expired()  # reiniciada entre los dos pasos
        if wait := two_factor.lock_seconds(row, data["code"]):
            raise Throttled(wait=wait)
        with company_context(company):
            valid = two_factor.check_code(row, data["code"], user=membership.user)
        if not valid:
            raise AuthenticationFailed(INVALID_CODE)
        session = LoginSerializer.open_session(membership.user, company)
        response = Response({"access": session["access"]})
        set_refresh_cookie(response, session["refresh"])
        if data["remember"]:
            two_factor.trust_device(response, row, membership)
        return response

    @staticmethod
    def _expired():
        raise AuthenticationFailed(
            {"detail": "Vuelve a escribir tu contraseña.", "code": "challenge_expired"}
        )


class TwoFactorBaseView(CompanyScopedMixin, APIView):
    """La 2FA de quien hace la petición, en la empresa del Host. Accesible aunque el plazo
    para configurarla haya vencido."""

    allow_without_two_factor = True
    action_roles = dict.fromkeys(("get", "post"), Role.values)

    def get_throttles(self):
        if self.request.method == "GET":
            return []
        return [CompanyReadThrottle("two_factor", "TWO_FACTOR_WRITE_THROTTLE_RATE")]

    def require_code(self, code) -> tuple:
        """``(fila bloqueada, None)`` o ``(None, respuesta de error)``. El error se devuelve,
        no se lanza: así se confirma el contador de fallos."""
        row = two_factor.locked_row(self.request.membership)
        if row is None:
            return None, Response(
                {
                    "detail": "No tienes activada la verificación en dos pasos.",
                    "code": "two_factor_not_enabled",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if wait := two_factor.lock_seconds(row, code):
            raise Throttled(wait=wait)
        if not two_factor.check_code(row, code, user=self.request.user):
            return None, Response(INVALID_CODE, status=status.HTTP_400_BAD_REQUEST)
        return row, None

    def code_input(self, request) -> str:
        data = CodeInput(data=request.data)
        data.is_valid(raise_exception=True)
        return data.validated_data["code"]


class TwoFactorView(TwoFactorBaseView):
    action_roles = {"get": Role.values}

    def get(self, request):
        return Response(two_factor.details(request.membership))


class TwoFactorSetupView(TwoFactorBaseView):
    """Pide la contraseña (una sesión abierta y olvidada no basta) y, para cambiar de
    móvil, también un código vigente."""

    action_roles = {"post": Role.values}

    def post(self, request):
        data = SetupInput(data=request.data)
        data.is_valid(raise_exception=True)
        data = data.validated_data
        if not request.user.check_password(data["password"]):
            return Response(
                {"detail": "La contraseña no es correcta.", "code": "invalid_password"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        verified = two_factor.configured(request.membership) is not None
        if verified:
            _, error = self.require_code(data.get("code", ""))
            if error is not None:
                return error
        return Response(two_factor.begin_setup(request.membership, verified=verified))


class TwoFactorConfirmView(TwoFactorBaseView):
    action_roles = {"post": Role.values}

    def post(self, request):
        codes = two_factor.confirm_setup(request.membership, self.code_input(request))
        if codes is None:
            return Response(INVALID_CODE, status=status.HTTP_400_BAD_REQUEST)
        return Response({"recovery_codes": codes})


class TwoFactorRecoveryCodesView(TwoFactorBaseView):
    action_roles = {"post": Role.values}

    def post(self, request):
        row, error = self.require_code(self.code_input(request))
        if error is not None:
            return error
        return Response(
            {"recovery_codes": two_factor.renew_recovery_codes(row, request.membership)}
        )


class TwoFactorDisableView(TwoFactorBaseView):
    action_roles = {"post": Role.values}

    def post(self, request):
        row, error = self.require_code(self.code_input(request))
        if error is not None:
            return error
        two_factor.disable(row, request.membership)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TwoFactorForgetDevicesView(TwoFactorBaseView):
    action_roles = {"post": Role.values}

    def post(self, request):
        two_factor.forget_devices(request.membership)
        return Response(status=status.HTTP_204_NO_CONTENT)
