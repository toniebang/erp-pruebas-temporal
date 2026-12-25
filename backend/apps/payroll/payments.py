from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers

from apps.core import audit
from apps.core.exceptions import ConflictError
from apps.core.fields import MAX_ID, JSONIntegerField, StrictFieldsMixin
from apps.core.models import AuditAction, Company, Role
from apps.core.permissions import require_company_role
from apps.core.text import no_control_chars

from . import monthly
from .models import PayrollApproval, SalaryPayment, SalaryPaymentReversal


class Line(StrictFieldsMixin, serializers.Serializer):
    id = JSONIntegerField(min_value=1, max_value=MAX_ID)
    version = JSONIntegerField(min_value=0, max_value=MAX_ID)
    amount = serializers.DecimalField(max_digits=20, decimal_places=0, min_value=1)


class PaymentInput(StrictFieldsMixin, serializers.Serializer):
    month = serializers.DateField()
    date = serializers.DateField()
    method = serializers.ChoiceField(choices=("cash", "transfer"))
    reference = serializers.CharField(max_length=80, validators=[no_control_chars])
    request_key = serializers.RegexField(r"^[0-9a-f]{32}$")
    lines = Line(many=True, allow_empty=False, max_length=100)

    def validate(self, data):
        if data["month"].day != 1 or not data["month"] <= data["date"] <= timezone.localdate():
            raise serializers.ValidationError("Comprueba el período y la fecha de pago.")
        if len({line["id"] for line in data["lines"]}) != len(data["lines"]):
            raise serializers.ValidationError("Hay nóminas repetidas.")
        return data


class ReverseInput(StrictFieldsMixin, serializers.Serializer):
    reason = serializers.CharField(max_length=250, validators=[no_control_chars])


class ReversalOutput(serializers.ModelSerializer):
    class Meta:
        model = SalaryPaymentReversal
        fields = ("id", "reason", "author", "created_at")


class PaymentOutput(serializers.ModelSerializer):
    reversal = ReversalOutput(read_only=True, allow_null=True)
    month = serializers.DateField(source="payslip.month")
    method = serializers.CharField(source="payslip.inputs.method")

    class Meta:
        model = SalaryPayment
        fields = (
            "id",
            "month",
            "date",
            "method",
            "reference",
            "amount",
            "author",
            "created_at",
            "reversal",
        )


def balances(month):
    active = Q(payments__reversal__isnull=True)
    return monthly.latest(month).annotate(
        paid=Sum("payments__amount", filter=active, default=0),
        # Conserva las versiones previas y avanza incluso al revertir un pago antiguo.
        payment_version=Max("payments__id", default=0) + Count("payments__reversal"),
        last_payment=Max("payments__date", filter=active),
    )


def lock_company(user):
    member = require_company_role(user, (Role.ADMIN,))
    # Mismo bloqueo que la aprobación. Los recibos y aprobaciones son inmutables.
    Company.objects.select_for_update(no_key=True).get(pk=member.company_id)
    require_company_role(user, (Role.ADMIN,))


@transaction.atomic
def reverse_payment(user, pk, reason):
    lock_company(user)
    payment = get_object_or_404(SalaryPayment.objects.select_related("reversal"), pk=pk)
    if hasattr(payment, "reversal"):
        raise ConflictError("Este pago ya se ha revertido.", code="payment_reversed")
    reversal = SalaryPaymentReversal.objects.create(
        payment=payment, reason=reason, created_by=user, author=user.email
    )
    audit.record(
        user=user,
        obj=reversal,
        action=AuditAction.CREATE,
        changes={
            "salary_payment": payment.pk,
            "code": payment.payslip.source.get("code"),
            "month": str(payment.payslip.month),
        },
    )
    return reversal


@transaction.atomic
def register(user, month, date, method, reference, request_key, lines):
    lock_company(user)
    approval = get_object_or_404(PayrollApproval.objects.all(), month=month)
    expected = {item["id"]: item for item in lines}
    previous = list(SalaryPayment.objects.filter(request_key=request_key).select_related("payslip"))
    if previous:
        if len(previous) == len(lines) and all(
            p.created_by_id == user.pk
            and p.date == date
            and p.reference == reference
            and p.payslip.month == month
            and p.payslip.inputs["method"] == method
            and p.payslip_id in expected
            and p.amount == expected[p.payslip_id]["amount"]
            for p in previous
        ):
            return len(previous)
        raise serializers.ValidationError("Esta operación ya se ha registrado.")
    rows = list(balances(month).filter(pk__in=expected, reviewed=True, pk__lte=approval.version))
    if len(rows) != len(lines):
        raise serializers.ValidationError("Selecciona recibos vigentes del mes aprobado.")
    if SalaryPayment.objects.filter(payslip_id__in=expected, reference__iexact=reference).exists():
        raise serializers.ValidationError("Ya existe esa referencia para una nómina seleccionada.")
    records = []
    for row in rows:
        line = expected[row.pk]
        if line["version"] != row.payment_version:
            monthly.conflict(row.payment_version)
        if row.inputs["method"] != method or (row.last_payment and row.last_payment > date):
            raise serializers.ValidationError("Comprueba la forma y la fecha del pago.")
        if line["amount"] > row.net - row.paid:
            raise serializers.ValidationError("El importe supera el saldo pendiente.")
        records.append(
            SalaryPayment(
                company_id=approval.company_id,
                payslip=row,
                date=date,
                amount=line["amount"],
                reference=reference,
                request_key=request_key,
                created_by=user,
                author=user.email,
            )
        )
    SalaryPayment.objects.bulk_create(records)
    audit.record(
        user=user,
        obj=approval,
        action=AuditAction.UPDATE,
        changes={"salary_payments": [p.pk for p in records], "month": str(month)},
    )
    return len(records)
