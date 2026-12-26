import hashlib
import json
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers

from apps.core import audit
from apps.core.exceptions import ConflictError
from apps.core.fields import MAX_ID, JSONIntegerField, StrictFieldsMixin
from apps.core.models import AuditAction, Company, Role
from apps.core.permissions import require_company_role
from apps.core.text import no_control_chars

from . import monthly, review_notices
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


class References(StrictFieldsMixin, serializers.Serializer):
    cash = serializers.CharField(max_length=80, validators=[no_control_chars], required=False)
    transfer = serializers.CharField(max_length=80, validators=[no_control_chars], required=False)


class PayAllInput(StrictFieldsMixin, serializers.Serializer):
    """``fingerprint``, ``count`` y ``total``: lo visto en ``pending``. Si ya no es igual, 409."""

    month = serializers.DateField()
    date = serializers.DateField()
    references = References()
    request_key = serializers.RegexField(r"^[0-9a-f]{32}$")
    count = JSONIntegerField(min_value=1, max_value=MAX_ID)
    total = serializers.DecimalField(max_digits=20, decimal_places=0, min_value=1)
    fingerprint = serializers.RegexField(r"^[0-9a-f]{64}$")

    def validate(self, data):
        if data["month"].day != 1 or not data["month"] <= data["date"] <= timezone.localdate():
            raise serializers.ValidationError("Comprueba el período y la fecha de pago.")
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
    amounts = []
    for row in rows:
        line = expected[row.pk]
        if line["version"] != row.payment_version:
            monthly.conflict(row.payment_version)
        if row.inputs["method"] != method:
            raise serializers.ValidationError("Comprueba la forma y la fecha del pago.")
        if line["amount"] > row.net - row.paid:
            raise serializers.ValidationError("El importe supera el saldo pendiente.")
        amounts.append((row, line["amount"]))
    return _record(user, approval, date, {method: reference}, request_key, amounts)


def _record(user, approval, date, references, request_key, amounts):
    """Guarda un pago por recibo, con la referencia de su forma de pago, y lo audita."""
    if any(row.last_payment and row.last_payment > date for row, _ in amounts):
        raise serializers.ValidationError("Comprueba la forma y la fecha del pago.")
    records = [
        SalaryPayment(
            company_id=approval.company_id,
            payslip=row,
            date=date,
            amount=amount,
            reference=references[row.inputs["method"]],
            request_key=request_key,
            created_by=user,
            author=user.email,
        )
        for row, amount in amounts
    ]
    SalaryPayment.objects.bulk_create(records, batch_size=250)
    audit.record(
        user=user,
        obj=approval,
        action=AuditAction.UPDATE,
        changes={"salary_payments": [p.pk for p in records], "month": str(approval.month)},
    )
    return len(records)


def pending(month):
    """Recibos del mes aprobado con saldo por pagar, enteros o a medias, por nombre."""
    approval = get_object_or_404(PayrollApproval.objects.all(), month=month)
    rows = balances(month).filter(reviewed=True, pk__lte=approval.version, net__gt=F("paid"))
    rows = review_notices.attach_approved(list(rows.order_by("source__name", "id")))
    for row in rows:
        # Solo importa a quien cobra por transferencia.
        if row.inputs["method"] != "transfer":
            row.changes = []
    return approval, rows


def fingerprint(rows):
    """Huella de lo que se revisa: quién, cuánto, sus pagos y los avisos de su cuenta."""
    seen = [
        [row.pk, row.payment_version, str(row.net - row.paid), row.inputs["method"], row.changes]
        for row in rows
    ]
    return hashlib.sha256(json.dumps(seen, default=str, sort_keys=True).encode()).hexdigest()


def pending_output(month):
    """Lo que se revisa antes de «Pagar a todos», con las cuentas cambiadas (D-281)."""
    rows = pending(month)[1]
    return {
        "count": len(rows),
        "total": str(sum((row.net - row.paid for row in rows), Decimal(0))),
        "fingerprint": fingerprint(rows),
        "results": [
            {
                "id": row.pk,
                "name": row.source.get("name", ""),
                "code": row.source.get("code", ""),
                "method": row.inputs["method"],
                "due": str(row.net - row.paid),
                "changes": row.changes,
            }
            for row in rows
        ],
    }


@transaction.atomic
def pay_all(user, month, date, references, request_key, count, total, **seen):
    """Paga el saldo de todas las nóminas pendientes del mes en una sola operación."""
    lock_company(user)
    previous = list(SalaryPayment.objects.filter(request_key=request_key).select_related("payslip"))
    if previous:
        if (
            len(previous) == count
            and sum(p.amount for p in previous) == total
            and all(
                p.created_by_id == user.pk
                and p.date == date
                and p.payslip.month == month
                and p.reference == references.get(p.payslip.inputs["method"])
                for p in previous
            )
        ):
            return count
        raise serializers.ValidationError("Esta operación ya se ha registrado.")
    approval, rows = pending(month)
    amounts = [(row, row.net - row.paid) for row in rows]
    # El número y el total no bastan: podrían coincidir con otras personas.
    same = len(rows) == count and sum(amount for _, amount in amounts) == total
    if not same or fingerprint(rows) != seen["fingerprint"]:
        monthly.conflict(approval.version)
    if set(references) != {row.inputs["method"] for row in rows}:
        raise serializers.ValidationError("Indica una referencia por cada forma de pago.")
    used = Q()
    for method, reference in references.items():
        ids = [row.pk for row in rows if row.inputs["method"] == method]
        used |= Q(payslip_id__in=ids, reference__iexact=reference)
    if SalaryPayment.objects.filter(used).exists():
        raise serializers.ValidationError("Ya existe esa referencia para una nómina seleccionada.")
    return _record(user, approval, date, references, request_key, amounts)
