from django.db import transaction
from django.db.models import Case, Count, F, Max, OuterRef, Q, Sum, Value, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import audit
from apps.core.exceptions import ConflictError
from apps.core.fields import MAX_ID, JSONIntegerField, NoQueryParamsSerializer, StrictFieldsMixin
from apps.core.models import AuditAction, Company
from apps.core.tenancy import require_current_company_id
from apps.core.text import no_control_chars

from .models import Advance, AdvanceMovement, ContractRevision
from .permissions import PAYROLL_ROLES, require_payroll
from .serializers import EmployeeLookupFilter, HistoryFilter
from .services import lock_employee
from .views import PayrollViewSet


class Filters(EmployeeLookupFilter):
    status = serializers.ChoiceField(choices=["open", "paid", "cancelled"], required=False)
    since = serializers.DateField(required=False)
    until = serializers.DateField(required=False)

    def validate(self, data):
        if data.get("since") and data.get("until") and data["since"] > data["until"]:
            raise serializers.ValidationError({"until": "Intervalo invertido."})
        return data


class DatedInput(StrictFieldsMixin, serializers.Serializer):
    date = serializers.DateField()
    note = serializers.CharField(
        max_length=250, allow_blank=True, default="", validators=[no_control_chars]
    )

    def validate_date(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("No se admiten fechas futuras.")
        return value


class Grant(DatedInput):
    employee_id = JSONIntegerField(min_value=1, max_value=MAX_ID)
    request_key = serializers.RegexField(r"^[0-9a-f]{32}$")
    amount = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=1)


class LoanGrant(Grant):
    first_month = serializers.DateField()
    installment = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=1)

    def validate(self, data):
        month = data["first_month"]
        if month.day != 1 or month < data["date"].replace(day=1):
            raise serializers.ValidationError(
                {"first_month": "Comprueba el primer mes de descuento."}
            )
        if data["installment"] > data["amount"]:
            raise serializers.ValidationError({"installment": "La cuota supera el capital."})
        return data


class Change(DatedInput):
    kind = serializers.ChoiceField(choices=["repay", "correct", "cancel"])
    version = JSONIntegerField(min_value=0, max_value=MAX_ID)
    amount = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=1, required=False)

    def validate(self, data):
        if ("amount" in data) != (data["kind"] != "cancel"):
            raise serializers.ValidationError({"amount": "Comprueba el importe del movimiento."})
        if data["kind"] != "repay" and not data["note"]:
            raise serializers.ValidationError({"note": "Indica el motivo."})
        return data


class Output(serializers.ModelSerializer):
    name = serializers.CharField()
    code = serializers.CharField(source="employee.code")
    author = serializers.CharField(source="created_by.email")
    version = serializers.IntegerField()
    manual = serializers.DecimalField(max_digits=14, decimal_places=0)
    paid = serializers.DecimalField(max_digits=14, decimal_places=0)
    status = serializers.CharField()
    remaining = serializers.SerializerMethodField()
    last_date = serializers.DateField()

    def get_remaining(self, row):
        return "0" if row.status == "cancelled" else str(row.amount - row.paid)

    class Meta:
        model = Advance
        fields = (
            "id",
            "employee_id",
            "name",
            "code",
            "date",
            "amount",
            "note",
            "author",
            "created_at",
            "version",
            "paid",
            "remaining",
            "status",
            "last_date",
            "manual",
            "first_month",
            "installment",
        )


class MovementOutput(serializers.ModelSerializer):
    month = serializers.DateField(source="payslip.month", allow_null=True, read_only=True)
    author = serializers.CharField(source="created_by.email")

    class Meta:
        model = AdvanceMovement
        fields = ("id", "month", "kind", "date", "amount", "note", "author", "created_at")


def advances():
    names = ContractRevision.objects.filter(employee_id=OuterRef("employee_id")).order_by("-id")
    return (
        Advance.objects.select_related("employee", "created_by")
        .annotate(
            name=names.values("name")[:1],
            paid=Sum("movements__amount", default=0),
            manual=Sum(
                "movements__amount", filter=Q(movements__kind__in=["repay", "correct"]), default=0
            ),
            cancellations=Count("movements", filter=Q(movements__kind="cancel")),
            version=Max("movements__id", default=0),
            last_date=Max("movements__date", default=F("date")),
        )
        .annotate(
            status=Case(
                When(cancellations__gt=0, then=Value("cancelled")),
                When(paid=F("amount"), then=Value("paid")),
                default=Value("open"),
            )
        )
    )


def lock_loans(user):
    require_payroll(user)
    company = Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    if company.base_currency != "XAF":
        raise serializers.ValidationError("Los préstamos solo admiten XAF.")


@transaction.atomic
def grant(user, employee_id, request_key, **fields):
    if fields.get("installment") is not None:
        lock_loans(user)
    else:
        fields.update(installment=None, first_month=None)
    employee = lock_employee(user, employee_id)
    row, created = Advance.objects.get_or_create(
        request_key=request_key, defaults=dict(employee=employee, created_by=user, **fields)
    )
    if created:
        audit.record(
            user=user,
            obj=row,
            action=AuditAction.CREATE,
            changes={
                **audit.snapshot(
                    {k: getattr(row, k) for k in ("date", "amount", "installment", "first_month")}
                ),
                "employee_id": employee_id,
                "code": employee.code,
                "loan": row.installment is not None,
            },
        )
    elif (
        row.employee_id != employee_id
        or row.created_by_id != user.pk
        or any(getattr(row, key) != v for key, v in fields.items())
    ):
        raise serializers.ValidationError("La solicitud ya fue registrada con otros datos.")
    return advances().get(pk=row.pk), created


@transaction.atomic
def change(user, pk, version, kind, date, note, amount=None, loan=False):
    if loan:
        lock_loans(user)
    advance = get_object_or_404(Advance.objects.filter(installment__isnull=not loan), pk=pk)
    lock_employee(user, advance.employee_id)
    row = advances().get(pk=pk)
    if row.version != version:
        raise ConflictError(
            "El registro ha cambiado. Vuelve a abrirlo.",
            code="version_conflict",
            field="version",
            extra={"current_version": row.version},
        )
    if row.status == "cancelled" or (kind == "cancel" and row.paid):
        raise serializers.ValidationError(
            "No se puede anular con devoluciones vigentes ni modificar un registro anulado."
        )
    if date < row.last_date:
        raise serializers.ValidationError({"date": "La fecha es anterior al último movimiento."})
    delta = 0 if kind == "cancel" else -amount if kind == "correct" else amount
    if row.manual + delta < 0 or not 0 <= row.paid + delta <= row.amount:
        raise serializers.ValidationError(
            {"amount": "El importe excede el saldo disponible para esta operación."}
        )
    movement = AdvanceMovement.objects.create(
        advance=advance, kind=kind, date=date, amount=delta, note=note, created_by=user
    )
    # Importe y lo devuelto antes y después (D-249); la nota solo se nombra.
    changes = {
        "advance_id": advance.pk,
        "kind": kind,
        "code": advance.employee.code,
        "date": date.isoformat(),
        "amount": audit.value(delta),
        "paid": [audit.value(row.paid), audit.value(row.paid + delta)],
    }
    if note:
        changes["text_changed"] = ["note"]
    audit.record(user=user, obj=movement, action=AuditAction.CREATE, changes=changes)
    return advances().get(pk=pk)


class AdvanceViewSet(PayrollViewSet):
    action_roles = dict.fromkeys(("list", "history", "create", "move"), PAYROLL_ROLES)
    write_actions = frozenset({"create", "move"})
    serializer_class = Output
    loan = False
    grant_class = Grant

    def list(self, request):
        query = Filters(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        rows = advances().filter(installment__isnull=not self.loan)
        if term := data.get("search"):
            rows = rows.filter(Q(name__icontains=term) | Q(employee__code__icontains=term))
        if since := data.get("since"):
            rows = rows.filter(date__gte=since)
        if until := data.get("until"):
            rows = rows.filter(date__lte=until)
        if status := data.get("status"):
            rows = rows.filter(status=status)
        page = self.paginate_queryset(rows.order_by("-date", "-id"))
        return self.get_paginated_response(Output(page, many=True).data)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        HistoryFilter(data=request.query_params).is_valid(raise_exception=True)
        row = get_object_or_404(advances().filter(installment__isnull=not self.loan), pk=pk)
        rows = (
            row.movements.filter(id__lte=row.version)
            .select_related("created_by", "payslip")
            .order_by("-id")
        )
        response = self.get_paginated_response(
            MovementOutput(self.paginate_queryset(rows), many=True).data
        )
        response.data["advance"] = Output(row).data
        return response

    def create(self, request):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = self.grant_class(data=request.data)
        body.is_valid(raise_exception=True)
        row, created = grant(request.user, **body.validated_data)
        return Response(Output(row).data, status=201 if created else 200)

    @action(detail=True, methods=["post"])
    def move(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = Change(data=request.data)
        body.is_valid(raise_exception=True)
        return Response(
            Output(change(request.user, pk, loan=self.loan, **body.validated_data)).data
        )


class LoanViewSet(AdvanceViewSet):
    loan = True
    grant_class = LoanGrant
