"""Acceso al dashboard de Inicio (D-186, función C; docs/dashboard.md §2, §6 y §7).

- Administrador: acceso SIEMPRE (no se mira ``Membership.can_view_dashboard``).
- Contador y consulta: solo si un administrador se lo concede (``can_view_dashboard``).
- Columna de actividad (``GET /api/dashboard/activity/``): solo administradores (P-C1).

``set_dashboard_access`` es el único que cambia el permiso: solo un administrador, con
auditoría (quién, a quién y cuándo; regla 6). ``change_access`` lo devuelve a False al
retirar el acceso a la empresa y al pasar a administrador o dejar de serlo.
"""

from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from . import audit
from .access_log import access_change
from .api import CompanyScopedMixin
from .exceptions import DomainError, NotAuthorizedError
from .fields import MAX_ID, StrictBooleanField, StrictFieldsMixin
from .memberships import MemberSerializer, company_members
from .models import AuditAction, Company, Membership, Role
from .permissions import require_company_role
from .tenancy import require_current_company_id
from .throttling import CompanyReadThrottle

NO_DASHBOARD_MESSAGE = "No tienes acceso al dashboard de Inicio."
ADMIN_ALWAYS_MESSAGE = "Los administradores tienen siempre acceso al dashboard."


def has_dashboard_access(membership: Membership | None) -> bool:
    """Acceso efectivo al dashboard (``Membership.has_dashboard_access``)."""
    return membership is not None and membership.has_dashboard_access


def require_dashboard_access(user) -> Membership:
    """Servicios: exige membresía activa en la empresa activa (de cualquier rol) y acceso
    al dashboard. Relee la membresía en la base (defensa en profundidad tras la vista)."""
    require_company_role(user, (Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER))
    membership = (
        Membership.objects.filter(
            user_id=user.pk, company_id=require_current_company_id(), is_active=True
        )
        .only("id", "role", "is_active", "can_view_dashboard")
        .first()
    )
    if not has_dashboard_access(membership):
        raise NotAuthorizedError(NO_DASHBOARD_MESSAGE)
    return membership


class DashboardAccessInput(StrictFieldsMixin, serializers.Serializer):
    can_view_dashboard = StrictBooleanField()


def _precheck(membership_id: int, value: bool) -> Membership | None:
    """Errores habituales sin bloquear la empresa (como ``memberships._precheck``).
    Devuelve el miembro si no hay nada que cambiar."""
    if membership_id > MAX_ID:
        raise NotFound()
    member = company_members().exclude(role=Role.HR).filter(pk=membership_id).first()
    if member is None:
        raise NotFound()
    if member.role == Role.ADMIN:
        raise DomainError(ADMIN_ALWAYS_MESSAGE, code="admin_always_has_dashboard")
    if member.can_view_dashboard == value:
        return member
    return None


@transaction.atomic
def set_dashboard_access(*, actor, membership_id: int, can_view_dashboard: bool) -> Membership:
    """Concede o retira el acceso al dashboard a un miembro activo no administrador.

    Mismo orden de bloqueos que ``change_access`` (empresa y después la membresía), para
    serializarse con los cambios de rol y las bajas: el actor puede haber dejado de ser
    administrador y el miembro puede haber cambiado de rol o haberse ido mientras
    esperaba. Se repiten las comprobaciones con los bloqueos tomados."""
    require_company_role(actor, (Role.ADMIN,))
    unchanged = _precheck(membership_id, can_view_dashboard)
    if unchanged is not None:
        return unchanged
    Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    require_company_role(actor, (Role.ADMIN,))
    member = (
        company_members()
        .exclude(role=Role.HR)
        .select_for_update(of=("self",))
        .filter(pk=membership_id)
        .first()
    )
    if member is None:
        raise NotFound()
    if member.role == Role.ADMIN:
        raise DomainError(ADMIN_ALWAYS_MESSAGE, code="admin_always_has_dashboard")
    if member.can_view_dashboard == can_view_dashboard:
        return member
    old = member.can_view_dashboard
    member.can_view_dashboard = can_view_dashboard
    with access_change("app", actor=actor, audited=True):
        member.save(update_fields=["can_view_dashboard"])
    # Quién (``user`` del registro), a quién (la membresía y su usuario) y cuándo
    # (``created_at``). Sin email: el id basta y no copia datos personales.
    audit.record(
        action=AuditAction.UPDATE,
        obj=member,
        user=actor,
        changes={"can_view_dashboard": [old, can_view_dashboard], "user": member.user_id},
    )
    return member


class DashboardAccessView(CompanyScopedMixin, APIView):
    """``PATCH /api/memberships/<id>/dashboard-access/`` con ``{"can_view_dashboard":
    true|false}``. Solo administradores. Responde la fila del miembro (como el PATCH de
    rol)."""

    action_roles = {"patch": (Role.ADMIN,)}

    def get_throttles(self):
        # Mismo contador que los demás cambios de membresías.
        return [CompanyReadThrottle("membership_write", "MEMBERSHIP_WRITE_THROTTLE_RATE")]

    def patch(self, request, pk):
        data = DashboardAccessInput(data=request.data)
        data.is_valid(raise_exception=True)
        member = set_dashboard_access(actor=request.user, membership_id=pk, **data.validated_data)
        return Response(MemberSerializer(member).data)
