from django.db import connection, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core import audit
from apps.core.exceptions import ConflictError, DomainError, NotAuthorizedError
from apps.core.models import AuditAction, Company, Role
from apps.core.tenancy import require_current_company_id

from .models import ContractRevision, Employee, EmployeeVoid
from .permissions import require_payroll


def active_employees():
    """Empleados no anulados (D-237): los anulados no existen para el resto del módulo."""
    return Employee.objects.filter(void__isnull=True)


# Campos de la ficha con valor anterior y nuevo en la auditoría (D-249); el motivo de baja
# es texto libre y solo se nombra.
AUDITED_FIELDS = (
    "name",
    "position",
    "department",
    "schedule",
    "base_salary",
    "effective_from",
    "contract_start",
    "contract_end",
    "inactive_from",
    "exit_reason",
)


def _fields(row):
    return {k: getattr(row, k) for k in AUDITED_FIELDS}


def _append(employee, user, fields, created=False):
    previous = None if created else employee.revisions.order_by("-id").first()
    row = ContractRevision.objects.create(employee=employee, created_by=user, **fields)
    text = ("exit_reason",)
    values = (
        audit.snapshot(_fields(row), text=text)
        if previous is None
        else audit.diff(_fields(previous), _fields(row), text=text)
    )
    # ``code`` y ``created``: referencia y texto de la actividad del inicio (D-248).
    changes = {**values, "employee_id": employee.pk, "event": row.event, "code": employee.code}
    if created:
        changes["created"] = True
    audit.record(user=user, obj=row, action=AuditAction.CREATE, changes=changes)
    return row


@transaction.atomic
def create_employee(user, code, **fields):
    require_payroll(user)
    employee, created = Employee.objects.get_or_create(code=code)
    if not created:
        raise ValidationError({"code": "Código de empleado ya utilizado."})
    audit.record(user=user, obj=employee, action=AuditAction.CREATE)
    return _append(employee, user, fields, created=True)


def lock_employee(user, employee_id):
    require_payroll(user)
    employee = get_object_or_404(Employee.objects.all(), pk=employee_id)
    # La tabla es de solo inserción. Serializar por empleado sin permisos de UPDATE.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"payroll:{employee.pk}"]
        )
    # Tras el bloqueo: una anulación concurrente ya es visible y nada se le añade después.
    if EmployeeVoid.objects.filter(employee=employee).exists():
        raise Http404
    return employee


def _locked_revision(user, employee_id, version):
    latest = lock_employee(user, employee_id).revisions.latest("id")
    if latest.pk != version:
        raise ConflictError(
            "La ficha ha cambiado. Vuelve a abrirla.",
            code="version_conflict",
            field="version",
            extra={"current_version": latest.pk},
        )
    return latest


@transaction.atomic
def revise_employee(user, employee_id, version, **fields):
    latest = _locked_revision(user, employee_id, version)
    if latest.contract_status in ("expired", "terminated"):
        raise ValidationError(
            {"contract": "Registra un nuevo contrato antes de modificar la ficha."}
        )
    if fields["effective_from"] < latest.effective_from:
        raise ValidationError({"effective_from": "La fecha es anterior a la última versión."})
    return _append(
        latest.employee,
        user,
        dict(fields, contract_start=latest.contract_start, contract_end=latest.contract_end),
    )


@transaction.atomic
def change_contract(user, employee_id, version, operation, start=None, end=None, reason=""):
    latest = _locked_revision(user, employee_id, version)
    today = timezone.localdate()
    state = latest.contract_status
    fields = {
        key: getattr(latest, key)
        for key in (
            "name",
            "position",
            "department",
            "schedule",
            "base_salary",
            "contract_start",
            "contract_end",
        )
    }
    if operation == "terminate":
        if (
            state != "active"
            or not reason
            or end
            or not start
            or not latest.effective_from <= start <= today
        ):
            raise ValidationError(
                {"start": "Indica el primer día de baja y el motivo para un contrato activo."}
            )
        fields.update(effective_from=start, inactive_from=start, exit_reason=reason)
    elif operation == "renew":
        if state != "active" or not latest.contract_end or start or reason:
            raise ValidationError(
                {"contract": "Solo se puede prorrogar un contrato temporal activo."}
            )
        if end and end <= latest.contract_end:
            raise ValidationError({"end": "La nueva fecha debe prolongar el contrato."})
        fields.update(effective_from=today, contract_end=end)
    elif operation == "register":
        if state == "active" or not start or start > today or reason:
            raise ValidationError({"start": "Comprueba la fecha de inicio y el contrato actual."})
        if (latest.inactive_from and start < latest.inactive_from) or (
            state == "expired" and start <= latest.contract_end
        ):
            raise ValidationError({"start": "El nuevo contrato se solapa con el anterior."})
        effective = max(latest.effective_from, start)
        if end and end < effective:
            raise ValidationError(
                {"end": "El fin es anterior al inicio o a las últimas condiciones."}
            )
        fields.update(contract_start=start, contract_end=end, effective_from=effective)
        if state != "unregistered":
            operation = "rehire"
    else:
        raise ValidationError({"operation": "Operación de contrato desconocida."})
    return _append(latest.employee, user, dict(fields, event=operation))


def has_history(employee):
    """Lo que impide anular: ficha editada o con contrato, incidencias, anticipos o
    préstamos, nóminas (y con ellas los pagos) y movimientos de vacaciones."""
    revisions = list(employee.revisions.values_list("contract_start", flat=True)[:2])
    return (
        len(revisions) != 1
        or revisions[0] is not None
        or employee.incidents.exists()
        or employee.advances.exists()
        or employee.payslips.exists()
        or employee.vacation_movements.exists()
    )


@transaction.atomic
def void_employee(user, employee_id, version, reason):
    from . import profiles  # importa este módulo

    member = require_payroll(user)
    if member.role != Role.ADMIN:
        raise NotAuthorizedError("Solo un administrador puede anular un empleado.")
    # Primero la empresa, como el cálculo del mes y los anticipos: así no se cruza con un
    # cálculo que aún no ha confirmado la nómina de este empleado.
    Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    latest = _locked_revision(user, employee_id, version)
    employee = latest.employee
    if has_history(employee):
        raise DomainError(
            "El empleado tiene historial: dalo de baja en lugar de anularlo.",
            code="employee_has_history",
        )
    row = EmployeeVoid.objects.create(
        employee=employee, reason=reason, created_by=user, author=user.email
    )
    # Sin la ficha nadie podría retirar sus documentos: se retiran con ella.
    for item in profiles.active_documents(employee):
        profiles.mark_deleted(item, user)
    audit.record(
        user=user,
        obj=employee,
        action=AuditAction.DELETE,
        # El motivo es texto libre: queda en EmployeeVoid y aquí solo se nombra (D-249).
        changes={
            "voided": True,
            "code": employee.code,
            "name": latest.name,
            "text_changed": ["reason"],
        },
    )
    return row
