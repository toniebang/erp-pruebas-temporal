"""Administración de accesos a la empresa activa (D-152)."""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import generics, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from . import audit, invitations, two_factor
from .access_log import access_change
from .activity import users_with_open_session
from .api import CompanyScopedMixin
from .auth import revoke_company_tokens
from .exceptions import DomainError
from .fields import (
    MAX_ID,
    StrictCharField,
    StrictFieldsMixin,
    StrictIntegerField,
    StrictQueryParamsMixin,
)
from .models import AuditAction, Company, Membership, Role
from .permissions import require_company_role
from .tenancy import require_current_company_id
from .text import no_control_chars
from .throttling import CompanyReadThrottle

LAST_ADMIN_MESSAGE = "La empresa debe conservar al menos un administrador activo."


class MemberSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email")
    full_name = serializers.CharField(source="user.full_name")
    # Usuario desactivado globalmente: no puede entrar, pero el admin de la empresa
    # debe verlo y poder retirarle el acceso (revisión de seguridad B3).
    user_is_active = serializers.BooleanField(source="user.is_active")
    two_factor_enabled = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        # ``can_view_dashboard``: el valor guardado (D-186). Para un administrador no se
        # usa: lo tiene siempre (la pantalla de Ajustes lo muestra fijo).
        fields = (
            "id",
            "email",
            "full_name",
            "role",
            "last_login_at",
            "user_is_active",
            "can_view_dashboard",
            "two_factor_enabled",
        )

    def get_two_factor_enabled(self, member) -> bool:
        return two_factor.configured(member) is not None


class MemberListSerializer(MemberSerializer):
    """Fila de la lista de la pantalla Usuarios: añade el estado de actividad (D-195).
    SOLO en la lista (administradores); ninguna otra vista lo expone (ni el PATCH, que
    responde con ``MemberSerializer``). Ver ``apps.core.activity``.

    ``has_open_session`` sale del contexto ``open_session_user_ids`` (calculado una vez
    para toda la página)."""

    has_open_session = serializers.SerializerMethodField()

    class Meta(MemberSerializer.Meta):
        fields = (*MemberSerializer.Meta.fields, "last_seen_at", "has_open_session")

    def get_has_open_session(self, member) -> bool:
        return member.user_id in self.context["open_session_user_ids"]


class MemberQuery(StrictQueryParamsMixin, serializers.Serializer):
    search = StrictCharField(required=False, max_length=200, validators=[no_control_chars])
    page = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)


class RoleInput(StrictFieldsMixin, serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices)


def company_members():
    """Membresías activas de la empresa activa, también de usuarios desactivados."""
    return Membership.objects.filter(
        company_id=require_current_company_id(), is_active=True
    ).select_related("user", "two_factor")


def _leaves_no_admin(member: Membership, role: str | None) -> bool:
    if member.role != Role.ADMIN or role == Role.ADMIN:
        return False
    others = company_members().filter(role=Role.ADMIN, user__is_active=True).exclude(pk=member.pk)
    return not others.exists()


def _precheck(membership_id: int, role: str | None) -> Membership | None:
    """Errores habituales sin tomar el bloqueo de la empresa (revisión de seguridad M1):
    un bucle de peticiones erróneas no debe encolar asientos ni facturas, que bloquean la
    misma fila. Devuelve el miembro si no hay nada que cambiar."""
    if membership_id > MAX_ID:
        raise NotFound()
    member = company_members().filter(pk=membership_id).first()
    if member is None:
        raise NotFound()
    if role == member.role:
        return member
    if _leaves_no_admin(member, role):
        raise DomainError(LAST_ADMIN_MESSAGE, code="last_admin")
    return None


@transaction.atomic
def change_access(*, actor, membership_id: int, role: str | None):
    """Cambia el rol, o retira el acceso si ``role`` es None.

    Tras la comprobación previa sin bloqueo, bloquea la empresa para serializar los
    cambios y repite las comprobaciones: el actor puede haber perdido sus permisos y otro
    admin puede haberse ido mientras esperaba."""
    require_company_role(actor, (Role.ADMIN,))
    unchanged = _precheck(membership_id, role)
    if unchanged is not None:
        return unchanged
    Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    require_company_role(actor, (Role.ADMIN,))
    target = company_members().filter(pk=membership_id).values("user_id", "user__email").first()
    if target is None:
        raise NotFound()
    # Invitaciones que podría haber que revocar (revisión M2), bloqueadas ANTES que la
    # membresía: la aceptación bloquea invitación y después membresía (mismo orden).
    open_invitations = invitations.lock_invitations_of(target["user_id"], target["user__email"])
    member = company_members().select_for_update(of=("self",)).filter(pk=membership_id).first()
    if member is None:
        raise NotFound()
    if role == member.role:
        return member
    if _leaves_no_admin(member, role):
        raise DomainError(LAST_ADMIN_MESSAGE, code="last_admin")
    if role is None:
        # El rol no cambia: se anota para saber qué acceso se retiró (revisión B4).
        changes = {"is_active": [True, False], "role": [member.role, member.role]}
        member.is_active = False
        # La última actividad se borra (D-195): si se reactivara, no reaparece un dato
        # antiguo. No va en ``changes``: la actividad no entra en la auditoría.
        member.last_seen_at = None
        # Al dejar de ser miembro pierde el acceso al dashboard (docs/dashboard.md §6): si
        # se reactivara (invitación), empieza sin él.
        if member.can_view_dashboard:
            changes["can_view_dashboard"] = [True, False]
        member.can_view_dashboard = False
        if member.can_manage_payroll:
            changes["can_manage_payroll"] = [True, False]
        member.can_manage_payroll = False
        with access_change("app", actor=actor, audited=True):
            member.save(
                update_fields=[
                    "is_active",
                    "last_seen_at",
                    "can_view_dashboard",
                    "can_manage_payroll",
                ]
            )
        # Una reactivación posterior no debe resucitar sesiones antiguas (revisión M2).
        revoke_company_tokens(member.user_id, member.company_id)
        two_factor.forget_devices(member)  # ni el navegador recordado
    else:
        changes = {"role": [member.role, role]}
        fields = ["role"]
        if member.can_manage_payroll:
            changes["can_manage_payroll"] = [True, False]
            member.can_manage_payroll = False
            fields.append("can_manage_payroll")
        # El permiso del dashboard se revisa al cambiar el rol (docs/dashboard.md §6): un
        # administrador lo tiene siempre, así que al pasar a administrador o dejar de serlo
        # vuelve a False; quien deja de ser administrador empieza sin acceso. Entre
        # contador y consulta se conserva (es un permiso de la persona).
        if (role == Role.HR or Role.ADMIN in (member.role, role)) and member.can_view_dashboard:
            changes["can_view_dashboard"] = [True, False]
            member.can_view_dashboard = False
            fields.append("can_view_dashboard")
        member.role = role
        with access_change("app", actor=actor, audited=True):
            member.save(update_fields=fields)
    audit.record(action=AuditAction.UPDATE, obj=member, user=actor, changes=changes)
    # Deja de ser administrador (cambio de rol o baja): sus invitaciones abiertas dejan de
    # valer; con la baja, también las dirigidas a su email (revisión M2).
    if changes["role"][0] == Role.ADMIN or role is None:
        invitations.revoke_for_access_change(
            actor=actor, member=member, invitations=open_invitations, removed=role is None
        )
    return member


class MemberList(CompanyScopedMixin, generics.ListAPIView):
    action_roles = {"get": (Role.ADMIN,)}
    serializer_class = MemberListSerializer

    def get_throttles(self):
        return [CompanyReadThrottle("membership_list", "MEMBERSHIP_LIST_THROTTLE_RATE")]

    def get_queryset(self):
        query = MemberQuery(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        rows = company_members()
        if term := query.validated_data.get("search"):
            rows = rows.filter(Q(user__full_name__icontains=term) | Q(user__email__icontains=term))
        return rows.order_by("user__email", "pk")

    def list(self, request, *args, **kwargs):
        """Lista paginada más ``server_time`` (hora del servidor): el frontend calcula
        «en línea» comparándola con ``last_seen_at``, sin depender del reloj del
        navegador. Las sesiones abiertas de la página salen de UNA consulta."""
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)
        members = list(queryset) if page is None else page
        context = {
            **self.get_serializer_context(),
            "open_session_user_ids": users_with_open_session(require_current_company_id(), members),
        }
        data = MemberListSerializer(members, many=True, context=context).data
        if page is None:
            response = Response({"results": data})
        else:
            response = self.get_paginated_response(data)
        response.data["server_time"] = serializers.DateTimeField().to_representation(timezone.now())
        return response


class MemberDetail(CompanyScopedMixin, APIView):
    action_roles = {"patch": (Role.ADMIN,), "delete": (Role.ADMIN,)}

    def get_throttles(self):
        # Por (usuario, empresa), como las demás escrituras.
        return [CompanyReadThrottle("membership_write", "MEMBERSHIP_WRITE_THROTTLE_RATE")]

    def patch(self, request, pk):
        data = RoleInput(data=request.data)
        data.is_valid(raise_exception=True)
        member = change_access(actor=request.user, membership_id=pk, **data.validated_data)
        return Response(MemberSerializer(member).data)

    def delete(self, request, pk):
        change_access(actor=request.user, membership_id=pk, role=None)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MemberResetTwoFactor(CompanyScopedMixin, APIView):
    """Reinicia la verificación en dos pasos de OTRO miembro (móvil perdido). La propia se
    cambia con un código; el administrador único acude al soporte (``reset_two_factor``)."""

    action_roles = {"post": (Role.ADMIN,)}

    def get_throttles(self):
        return [CompanyReadThrottle("membership_write", "MEMBERSHIP_WRITE_THROTTLE_RATE")]

    def post(self, request, pk):
        member = company_members().filter(pk=pk).first() if pk <= MAX_ID else None
        if member is None:
            raise NotFound()
        if member.user_id == request.user.pk:
            raise DomainError(
                "No puedes reiniciar tu propia verificación en dos pasos.",
                code="own_two_factor",
            )
        # Como ``change_access``: con la empresa bloqueada se repite la comprobación del rol,
        # que otro administrador puede estar retirando. Sin nada que reiniciar, no se bloquea.
        if two_factor.configured(member) is not None:
            Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
            require_company_role(request.user, (Role.ADMIN,))
        two_factor.reset(member, actor=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
