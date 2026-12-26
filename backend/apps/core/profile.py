"""Perfil propio: cada usuario cambia su nombre, y solo el suyo (D-293).

El nombre es solo para mostrar: no sirve para entrar ni da permisos. Es de la cuenta, no de
la empresa, así que cambia en todas; en la auditoría de cada una queda el anterior y el
nuevo (en la de esta empresa, con la persona; en las demás lo anota el trigger de D-268).
"""

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from . import audit
from .access_log import access_change
from .api import NO_ACCESS_MESSAGE, CompanyScopedMixin
from .auth import lock_login_access
from .fields import StrictFieldsMixin
from .models import AuditAction, Role, User
from .text import no_control_chars
from .throttling import CompanyReadThrottle


class NameInput(StrictFieldsMixin, serializers.Serializer):
    full_name = serializers.CharField(max_length=200, validators=[no_control_chars])


class ProfileNameView(CompanyScopedMixin, APIView):
    """PATCH ``{full_name}`` → ``{full_name}``, siempre del usuario de la sesión."""

    action_roles = {"patch": Role.values}

    def patch(self, request):
        data = NameInput(data=request.data)
        data.is_valid(raise_exception=True)
        name = data.validated_data["full_name"]
        membership = request.membership
        # Una baja simultánea puede haber retirado el acceso mientras se esperaba el bloqueo.
        if not lock_login_access(request.user.pk, membership.company, exclusive=True):
            raise PermissionDenied(NO_ACCESS_MESSAGE)
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if not user.is_active:
            raise PermissionDenied(NO_ACCESS_MESSAGE)
        previous = user.full_name
        if name != previous:
            throttle = CompanyReadThrottle("profile_name", "PROFILE_NAME_THROTTLE_RATE")
            if not throttle.allow_request(request, self):
                self.throttled(request, throttle.wait())
            user.full_name = name
            with access_change("app", actor=user, audited=membership.company):
                user.save(update_fields=["full_name"])
            audit.record(
                user=user,
                obj=membership,
                action=AuditAction.UPDATE,
                changes={"full_name": [previous, name], "user": user.pk},
            )
        return Response({"full_name": name})
