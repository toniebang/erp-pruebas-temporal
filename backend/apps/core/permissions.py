"""Permisos por rol en la empresa activa: en la API (clase DRF) y en los servicios.

Dos barreras con la misma tabla de roles:
1. API: ``CompanyRolePermission`` deniega antes de llegar al servicio (403).
2. Servicios: ``require_company_role`` vuelve a comprobar membresía y rol en la empresa
   activa, para que ningún otro llamante (comando, tarea, admin, una vista futura con
   el mapa mal puesto) pueda saltarse la regla.
"""

from __future__ import annotations

from collections.abc import Iterable

from rest_framework.permissions import BasePermission

from .exceptions import NotAuthorizedError
from .models import Membership, Role, User
from .tenancy import require_current_company_id

NO_ROLE_MESSAGE = "Tu rol no permite esta acción."

# Ven los emails de los usuarios internos (quién creó un asiento, un ejercicio o un
# tercero, quién cambió el estado de un periodo, quién emitió una factura...) en TODOS
# los módulos (decisión del usuario): administrador y contador. El lector no.
VIEW_INTERNAL_USER_EMAIL_ROLES = (Role.ADMIN, Role.ACCOUNTANT)


def can_see_internal_user_emails(role: str | None) -> bool:
    return role in VIEW_INTERNAL_USER_EMAIL_ROLES


class InternalUserEmailsMixin:
    """Serializer que quita los campos ``internal_user_email_fields`` (emails de usuarios
    internos) si el rol de la petición no puede verlos. Lee el rol de
    ``context["request"].membership`` (también en los serializers anidados, que comparten
    el contexto de la raíz). Sin petición o sin membresía, los quita: falla cerrado."""

    internal_user_email_fields: tuple[str, ...] = ()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        membership = getattr(request, "membership", None)
        if not can_see_internal_user_emails(getattr(membership, "role", None)):
            for name in self.internal_user_email_fields:
                data.pop(name, None)
        return data


def require_company_role(user: User | None, roles: Iterable[str]) -> Membership:
    """Exige que ``user`` tenga membresía activa, con uno de ``roles``, en la empresa
    activa (y que la empresa esté activa). Lanza ``NotAuthorizedError`` si no."""
    company_id = require_current_company_id()
    if user is None or not getattr(user, "is_active", False) or user.pk is None:
        raise NotAuthorizedError("Operación sin usuario autorizado.")
    membership = (
        Membership.objects.filter(
            user_id=user.pk, company_id=company_id, is_active=True, company__is_active=True
        )
        .only("id", "role")
        .first()
    )
    if membership is None:
        raise NotAuthorizedError("No tienes acceso a esta empresa.")
    if membership.role not in tuple(roles):
        raise NotAuthorizedError(NO_ROLE_MESSAGE)
    return membership


class CompanyRolePermission(BasePermission):
    """Permiso DRF por acción. La vista declara ``action_roles``: acción -> roles.

    La acción es ``view.action`` en los ViewSets y el método HTTP en minúsculas en las
    demás vistas. DENIEGA POR DEFECTO: toda acción que no esté en el mapa (incluidas
    OPTIONS u otras que DRF añada) da 403.

    Resuelve antes la membresía en la empresa del Host (subdominio, D-111): Host sin
    empresa, empresa inactiva o sin membresía activa, 403 con el mismo mensaje exista o
    no la empresa.
    """

    message = NO_ROLE_MESSAGE

    def has_permission(self, request, view):
        membership = view.get_membership(request)
        roles = view.get_action_roles(request)
        return roles is not None and membership.role in roles
