"""Ajustes de nómina por empresa con vigencia mensual (D-232).

Solo el administrador crea una versión nueva; Recursos Humanos y quien tenga la delegación
de nóminas los consultan. Cada versión es inmutable y se aplica desde su mes. No se admite
una versión que empiece en un mes ya aprobado o anterior: esos meses no cambian.

Los valores propuestos (``SUGGESTED``) proceden de un único recibo analizado y son POR
VERIFICAR con asesora: el formulario los muestra marcados, pero el cálculo solo usa lo que
el administrador haya guardado."""

from __future__ import annotations

import datetime
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from rest_framework import serializers
from rest_framework.response import Response

from apps.accounting import services as accounting
from apps.core import audit
from apps.core.exceptions import ConflictError, DomainError
from apps.core.fields import JSONIntegerField, StrictFieldsMixin, StrictQueryParamsMixin
from apps.core.models import AuditAction, Company, Role
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id

from .models import PayrollApproval, PayrollSettings
from .monthly_views import FirstDay, body
from .permissions import PAYROLL_ROLES, require_payroll
from .rates import VALUES, applicable
from .views import PayrollViewSet

SUGGESTED = {
    "day_overtime_rate": None,
    "night_overtime_rate": None,
    "social_rate": "4.5",
    "fund_rate": "0.5",
    "employer_rate": None,
}
HISTORY_LIMIT = 50


def latest_version() -> int:
    return PayrollSettings.objects.aggregate(v=Max("id", default=0))["v"]


def last_approved_month() -> datetime.date | None:
    return PayrollApproval.objects.aggregate(m=Max("month"))["m"]


@transaction.atomic
def create_version(user, *, effective_from, expected_version, **values) -> PayrollSettings:
    # Serializa los cambios de ajustes y las aprobaciones de la empresa.
    Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    member = require_company_role(user, (Role.ADMIN,))
    if latest_version() != expected_version:
        raise ConflictError(
            "Los ajustes han cambiado. Recarga la página y revisa los valores.",
            code="version_conflict",
            field="expected_version",
            extra={"current_version": latest_version()},
        )
    approved = last_approved_month()
    if approved is not None and effective_from <= approved:
        raise DomainError(
            f"El mes {approved:%m/%Y} ya está aprobado. Los ajustes nuevos deben aplicarse "
            "desde un mes posterior.",
            code="month_approved",
            field="effective_from",
        )
    # Versión que regía ese mes antes de este cambio: valor anterior de cada tasa (D-249).
    previous = applicable(effective_from)
    row = PayrollSettings.objects.create(
        effective_from=effective_from,
        created_by=user,
        author=member.user.email,
        **values,
    )
    before = {k: getattr(previous, k) for k in VALUES} if previous else {}
    audit.record(
        user=user,
        obj=row,
        action=AuditAction.CREATE,
        changes={
            **audit.diff(before, values),
            "effective_from": str(effective_from),
            "previous_version": previous.pk if previous else None,
        },
    )
    return row


class SettingsInput(StrictFieldsMixin, serializers.Serializer):
    effective_from = FirstDay()
    expected_version = JSONIntegerField(min_value=0)
    day_overtime_rate = serializers.DecimalField(
        max_digits=14, decimal_places=0, min_value=Decimal(0), allow_null=True
    )
    night_overtime_rate = serializers.DecimalField(
        max_digits=14, decimal_places=0, min_value=Decimal(0), allow_null=True
    )
    social_rate = serializers.DecimalField(
        max_digits=6,
        decimal_places=3,
        min_value=Decimal(0),
        max_value=Decimal(100),
        allow_null=True,
    )
    fund_rate = serializers.DecimalField(
        max_digits=6,
        decimal_places=3,
        min_value=Decimal(0),
        max_value=Decimal(100),
        allow_null=True,
    )
    employer_rate = serializers.DecimalField(
        max_digits=6,
        decimal_places=3,
        min_value=Decimal(0),
        max_value=Decimal(100),
        allow_null=True,
    )


class SettingsOutput(serializers.ModelSerializer):
    class Meta:
        model = PayrollSettings
        fields = ("id", "effective_from", *VALUES, "author", "created_at")


class MonthQuery(StrictQueryParamsMixin, serializers.Serializer):
    month = FirstDay(required=False)


class PayrollSettingsViewSet(PayrollViewSet):
    action_roles = {"list": PAYROLL_ROLES, "create": (Role.ADMIN,)}
    # La delegación de nóminas da lectura, nunca la escritura de los ajustes.
    admin_actions = PayrollViewSet.admin_actions | {"create"}
    write_actions = frozenset({"create"})

    def list(self, request):
        query = MonthQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        require_payroll(request.user)
        month = query.validated_data.get("month") or accounting.today().replace(day=1)
        current = applicable(month)
        history = PayrollSettings.objects.order_by("-effective_from", "-id")[:HISTORY_LIMIT]
        approved = last_approved_month()
        return Response(
            {
                "month": str(month),
                "version": latest_version(),
                "current": SettingsOutput(current).data if current else None,
                "suggested": SUGGESTED,
                "history": SettingsOutput(history, many=True).data,
                "last_approved_month": str(approved) if approved else None,
            }
        )

    def create(self, request):
        data = body(request, SettingsInput)
        row = create_version(request.user, **data)
        return Response(SettingsOutput(row).data, status=201)
