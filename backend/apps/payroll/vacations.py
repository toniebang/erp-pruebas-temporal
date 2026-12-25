from django.db import transaction
from django.db.models import Max, Sum
from rest_framework import serializers

from apps.core import audit
from apps.core.exceptions import ConflictError
from apps.core.fields import MAX_ID, JSONIntegerField, StrictFieldsMixin
from apps.core.models import AuditAction
from apps.core.text import no_control_chars

from .models import VacationMovement
from .services import lock_employee


class Adjustment(StrictFieldsMixin, serializers.Serializer):
    version = JSONIntegerField(min_value=0, max_value=MAX_ID)
    days = JSONIntegerField(min_value=-9999, max_value=9999)
    reason = serializers.CharField(max_length=250, validators=[no_control_chars])


class MovementOutput(serializers.ModelSerializer):
    author = serializers.CharField(source="created_by.email")

    class Meta:
        model = VacationMovement
        fields = ("id", "kind", "days", "reason", "author", "created_at", "incident_id")


def summary(employee):
    return employee.vacation_movements.aggregate(
        balance=Sum("days", default=0), version=Max("id", default=0)
    )


def record(employee, user, kind, days, reason="", incident=None):
    balance = summary(employee)["balance"]
    movement = VacationMovement.objects.create(
        employee=employee, created_by=user, kind=kind, days=days, reason=reason, incident=incident
    )
    # Días y saldo anterior y nuevo (D-249); el motivo solo se nombra.
    changes = {
        "employee_id": employee.id,
        "kind": kind,
        "code": employee.code,
        "days": days,
        "balance": [balance, balance + days],
    }
    if reason:
        changes["text_changed"] = ["reason"]
    audit.record(user=user, obj=movement, action=AuditAction.CREATE, changes=changes)


@transaction.atomic
def adjust(user, employee_id, version, days, reason):
    employee = lock_employee(user, employee_id)
    state = summary(employee)
    if state["version"] != version:
        raise ConflictError(
            "El saldo ha cambiado. Revisa los movimientos.",
            code="version_conflict",
            field="version",
            extra={"current_version": state["version"]},
        )
    if not days or state["balance"] + days < 0:
        raise serializers.ValidationError(
            {"days": "El ajuste debe modificar el saldo sin dejarlo negativo."}
        )
    record(employee, user, "adjust", days, reason)
    return summary(employee)


def apply_decision(employee, user, incident, data, status, days):
    """Dentro de la transacción y el bloqueo por empleado de la incidencia."""
    vacation = data["kind"] == "vacation"
    if vacation and status == "approved":
        if not days or days > (data["end"] - data["start"]).days + 1:
            raise serializers.ValidationError(
                {"days": "Confirma los días a descontar dentro del intervalo."}
            )
        if days > summary(employee)["balance"]:
            raise serializers.ValidationError({"days": "Saldo de vacaciones insuficiente."})
        record(employee, user, "debit", -days, incident=incident)
    elif days is not None:
        raise serializers.ValidationError(
            {"days": "Solo se descuentan días al aprobar vacaciones."}
        )
    elif vacation and status == "cancelled":
        debit = incident.vacation_movements.filter(kind="debit", employee=employee).first()
        if debit:
            record(employee, user, "refund", -debit.days, incident=incident)
