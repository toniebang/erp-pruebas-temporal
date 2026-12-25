"""Ficha ampliada del empleado (D-281): datos de pago e identificación, y documentos."""

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.core import audit
from apps.core.exceptions import ConflictError
from apps.core.fields import MAX_ID, JSONIntegerField, StrictFieldsMixin
from apps.core.files import download_response, metadata, store, stored_fields, validate_file
from apps.core.models import AuditAction
from apps.core.text import no_control_chars

from .models import MAX_DOCUMENTS, EmployeeDocument, EmployeeProfile
from .permissions import require_payroll
from .services import lock_employee

FIELDS = (
    "payment_method",
    "bank",
    "account_holder",
    "account_number",
    "id_document",
    "tax_id",
    "inseso_number",
)
# Datos personales: la auditoría dice que han cambiado, no su valor (D-249). El valor
# anterior queda en EmployeeProfile.
PRIVATE_FIELDS = ("account_holder", "account_number", "id_document", "tax_id", "inseso_number")


def _text(limit):
    return serializers.CharField(max_length=limit, allow_blank=True, validators=[no_control_chars])


class ProfileInput(StrictFieldsMixin, serializers.Serializer):
    version = JSONIntegerField(min_value=0, max_value=MAX_ID)
    payment_method = serializers.ChoiceField(
        choices=EmployeeProfile.Method.choices, allow_blank=True
    )
    bank = _text(100)
    account_holder = _text(150)
    account_number = _text(50)
    id_document = _text(40)
    tax_id = _text(40)
    inseso_number = _text(40)

    def validate(self, attrs):
        if attrs["payment_method"] == EmployeeProfile.Method.TRANSFER:
            missing = [key for key in ("bank", "account_number") if not attrs[key]]
            if missing:
                raise serializers.ValidationError(
                    {key: "Obligatorio para pagar por transferencia." for key in missing}
                )
        return attrs


def current(employee):
    return employee.profiles.order_by("-id").first()


def account_changes(employee_ids):
    """``{empleado: [(id, anterior, nueva, autor, fecha), ...]}``: cada vez que cambió la
    cuenta (banco, número o titular). Al vaciarla se recuerda la anterior, para que quitarla
    y poner otra no parezca una primera cuenta."""
    changes, known, last = {}, {}, {}
    rows = EmployeeProfile.objects.filter(employee_id__in=employee_ids).order_by("id")
    for row in rows:
        key = row.employee_id
        account = " · ".join(filter(None, (row.bank, row.account_number, row.account_holder)))
        if account != last.get(key, ""):
            changes.setdefault(key, []).append(
                (row.pk, known.get(key, ""), account, row.author, row.created_at)
            )
        last[key] = account
        known[key] = account or known.get(key, "")
    return changes


def usual_methods(employee_ids):
    """``{empleado: forma de pago habitual}`` de quien tiene ficha ampliada."""
    rows = EmployeeProfile.objects.filter(employee_id__in=employee_ids)
    latest = rows.order_by("employee_id", "-id").distinct("employee_id")
    return dict(latest.values_list("employee_id", "payment_method"))


def profile_output(row):
    values = {key: getattr(row, key) if row else "" for key in FIELDS}
    return {
        "version": row.pk if row else 0,
        **values,
        "updated_by": row.author if row else None,
        "updated_at": row.created_at.isoformat() if row else None,
    }


@transaction.atomic
def save(user, employee_id, version, **fields):
    employee = lock_employee(user, employee_id)
    previous = current(employee)
    if (previous.pk if previous else 0) != version:
        raise ConflictError(
            "Los datos han cambiado. Vuelve a abrir la ficha.",
            code="version_conflict",
            field="version",
            extra={"current_version": previous.pk if previous else 0},
        )
    before = {key: getattr(previous, key) if previous else "" for key in FIELDS}
    changes = audit.diff(before, fields, text=PRIVATE_FIELDS)
    if not changes:
        return previous
    row = EmployeeProfile.objects.create(
        employee=employee, created_by=user, author=user.email, **fields
    )
    audit.record(
        user=user,
        obj=row,
        action=AuditAction.UPDATE if previous else AuditAction.CREATE,
        changes={**changes, "employee_id": employee.pk, "code": employee.code},
    )
    return row


def active_documents(employee):
    return employee.documents.filter(deleted_at=None).order_by("id")


def document_output(item):
    return {**metadata(item), "kind": item.kind}


def _record(item, user, action):
    changes = {**document_output(item), "employee_id": item.employee_id, "sha256": item.sha256}
    audit.record(action=action, obj=item, user=user, changes=changes)


@transaction.atomic
def add_document(user, employee_id, kind, upload):
    require_payroll(user)
    if kind not in EmployeeDocument.Kind.values:
        raise ValidationError({"attachment": "kind"})
    name, mime, data = validate_file(upload)
    employee = lock_employee(user, employee_id)
    used = set(active_documents(employee).values_list("slot", flat=True))
    slot = next((n for n in range(1, MAX_DOCUMENTS + 1) if n not in used), None)
    if not slot:
        raise ValidationError({"attachment": "limit"})
    item = EmployeeDocument.objects.create(
        employee=employee, kind=kind, slot=slot, created_by=user, **stored_fields(name, mime, data)
    )
    _record(item, user, AuditAction.CREATE)
    store(item, data)
    return item


def mark_deleted(item, user):
    item.deleted_at = timezone.now()
    item.deleted_by = user
    item.save(update_fields=["deleted_at", "deleted_by"])
    _record(item, user, AuditAction.DELETE)


def _document(employee, pk):
    item = active_documents(employee).filter(pk=pk).first()
    if not item:
        raise Http404
    return item


@transaction.atomic
def remove_document(user, employee_id, pk):
    mark_deleted(_document(lock_employee(user, employee_id), pk), user)


def download_document(user, employee, pk):
    require_payroll(user)
    item = _document(employee, pk)
    response = download_response(item)
    _record(item, user, AuditAction.EXPORT)
    return response
