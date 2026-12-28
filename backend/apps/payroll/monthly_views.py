from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import audit
from apps.core.access_log import access_change
from apps.core.fields import (
    JSONIntegerField,
    NoQueryParamsSerializer,
    StrictBooleanField,
    StrictCharField,
    StrictFieldsMixin,
    StrictQueryParamsMixin,
)
from apps.core.member_names import member_names
from apps.core.memberships import company_members
from apps.core.models import AuditAction, Company, Role
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id
from apps.core.text import no_control_chars

from . import monthly, payments, review_notices
from .models import PayrollApproval, Payslip, SalaryPayment
from .payslip_pdf import render
from .permissions import PAYROLL_ROLES
from .serializers import HistoryFilter
from .views import PayrollViewSet


class Output(serializers.ModelSerializer):
    paid = serializers.DecimalField(max_digits=20, decimal_places=0, read_only=True, default=0)
    payment_version = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Payslip
        fields = (
            "paid",
            "payment_version",
            "id",
            "month",
            "source",
            "inputs",
            "gross",
            "deductions",
            "net",
            "reviewed",
        )


class ListOutput(Output):
    # Avisos para quien revisa (D-252). En un mes aprobado, solo si cambió la cuenta de un
    # recibo por pagar (D-281).
    changes = serializers.SerializerMethodField()
    manual_by = serializers.SerializerMethodField()
    # Forma de pago de la ficha: se propone al revisar un recibo que aún no la tiene.
    usual_method = serializers.SerializerMethodField()
    # Quién revisó el recibo (D-292): cada revisión es una fila nueva con su autor.
    reviewed_by = serializers.SerializerMethodField()

    class Meta(Output.Meta):
        fields = (*Output.Meta.fields, "changes", "manual_by", "usual_method", "reviewed_by")

    def get_changes(self, row):
        return getattr(row, "changes", [])

    def get_manual_by(self, row):
        return getattr(row, "manual_by", None)

    def get_usual_method(self, row):
        return getattr(row, "usual_method", "")

    def get_reviewed_by(self, row):
        if not row.reviewed:
            return None
        author = row.created_by
        known = member_names(self.context, row.company_id)
        # Dos personas pueden llamarse igual: el nombre lo elige cada una (D-293). El correo,
        # solo mientras quien revisó siga en la empresa.
        email = known.email(author)
        return {
            "author": known.of(author) or email or "—",
            "email": email,
            "at": row.created_at,
            "own": author.pk == self.context["request"].user.pk,
        }


class FirstDay(serializers.DateField):
    def to_internal_value(self, value):
        day = super().to_internal_value(value)
        if day.day != 1:
            raise serializers.ValidationError("Indica el primer día del mes.")
        if not 2000 <= day.year <= 2100:
            raise serializers.ValidationError("Indica un año entre 2000 y 2100.")
        return day


class Month(StrictFieldsMixin, serializers.Serializer):
    month = FirstDay()


class Approval(Month):
    version = JSONIntegerField(min_value=1)
    code = serializers.CharField(max_length=40, validators=[no_control_chars])


class Listing(HistoryFilter):
    month = FirstDay()
    search = StrictCharField(max_length=100, required=False, validators=[no_control_chars])


class Review(StrictFieldsMixin, serializers.Serializer):
    loan_ids = serializers.ListField(child=JSONIntegerField(min_value=1), required=False)
    excluded_overtime = serializers.ListField(
        child=JSONIntegerField(min_value=1), required=False, max_length=500
    )
    method = serializers.ChoiceField(choices=("cash", "transfer"))
    # Solo si se corrige a mano: sin él, lo calcula el servidor con la tabla (D-311).
    tax = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=0, required=False)

    def get_fields(self):
        # Solo los importes manuales; los calculados (D-234) no se aceptan.
        return {
            **super().get_fields(),
            **{
                k: serializers.DecimalField(max_digits=14, decimal_places=0, min_value=0)
                for k in monthly.MANUAL
            },
        }


class Language(StrictQueryParamsMixin, serializers.Serializer):
    lang = serializers.ChoiceField(choices=("es", "fr", "en"))


class PendingFilter(StrictQueryParamsMixin, serializers.Serializer):
    month = FirstDay()


class Delegation(StrictFieldsMixin, serializers.Serializer):
    enabled = StrictBooleanField()


def body(request, cls):
    NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
    data = cls(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


def candidates():
    return company_members().filter(user__is_active=True).exclude(role__in=PAYROLL_ROLES)


class MonthlyViewSet(PayrollViewSet):
    action_roles = dict.fromkeys(
        (
            "list",
            "generate",
            "review",
            "approve",
            "receipt",
            "access",
            "delegate",
            "payments",
            "voucher",
            "pay",
            "pay_all",
            "pending",
        ),
        PAYROLL_ROLES,
    )
    action_roles.update(dict.fromkeys(PayrollViewSet.admin_actions, (Role.ADMIN,)))
    write_actions = frozenset(
        {"generate", "review", "approve", "delegate", "pay", "pay_all", "reverse_payment"}
    )
    serializer_class = Output

    def list(self, request):
        params = Listing(data=request.query_params)
        params.is_valid(raise_exception=True)
        month = params.validated_data["month"]
        version = monthly.version(month)
        rows = payments.balances(month)
        shown = rows
        if term := params.validated_data.get("search"):
            shown = rows.filter(Q(source__name__icontains=term) | Q(employee__code__icontains=term))
        page = self.paginate_queryset(
            shown.select_related("created_by").order_by("source__name", "id")
        )
        approved = PayrollApproval.objects.filter(month=month).exists()
        if approved:
            review_notices.attach_approved(page)
        else:
            review_notices.attach(month, page)
        response = self.get_paginated_response(
            ListOutput(page, many=True, context={"request": request}).data
        )
        response.data.update(
            version=version,
            approved=approved,
            # Todos los recibos del mes: ``count`` es lo que se enseña, con la búsqueda.
            employees=rows.count(),
            totals=monthly.summary(monthly.latest(month)),
            paid=str(
                SalaryPayment.objects.filter(payslip__month=month, reversal__isnull=True).aggregate(
                    total=Sum("amount", default=0)
                )["total"]
            ),
            reviewed=rows.filter(reviewed=True).count(),
            # Revisadas por quien consulta: con alguna, no puede aprobar el mes (D-252).
            own_reviews=rows.filter(reviewed=True, created_by=request.user).count(),
        )
        return response

    @action(detail=False, methods=["post"])
    def generate(self, request):
        return Response({"changed": monthly.generate(request.user, body(request, Month)["month"])})

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        lists = ("loan_ids", "excluded_overtime")
        inputs = {k: v if k in lists else str(v) for k, v in body(request, Review).items()}
        return Response(Output(monthly.review(request.user, pk, inputs)).data)

    @action(detail=False, methods=["post"])
    def approve(self, request):
        data = body(request, Approval)
        error = monthly.approve(request.user, data["month"], data["version"], data["code"])
        if error is not None:
            return Response(error, status=400)
        return Response(status=204)

    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        params = Language(data=request.query_params)
        params.is_valid(raise_exception=True)
        lang = params.validated_data["lang"]
        month = get_object_or_404(Payslip.objects.only("month"), pk=pk).month
        row = get_object_or_404(monthly.latest(month), pk=pk, reviewed=True)
        approved = PayrollApproval.objects.filter(month=month).exists()
        response = HttpResponse(render(row, lang, approved), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="pay-{month}-{row.pk}.pdf"'
        audit.record(
            user=request.user, obj=row, action=AuditAction.EXPORT, changes={"language": lang}
        )
        return response

    @action(detail=False, methods=["get"])
    def access(self, request):
        HistoryFilter(data=request.query_params).is_valid(raise_exception=True)
        page = self.paginate_queryset(candidates().order_by("user__email", "pk"))
        return self.get_paginated_response(
            [
                dict(
                    id=m.pk,
                    name=m.user.full_name or m.user.email,
                    email=m.user.email,
                    enabled=m.can_manage_payroll,
                )
                for m in page
            ]
        )

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def delegate(self, request, pk=None):
        enabled = body(request, Delegation)["enabled"]
        Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
        require_company_role(request.user, (Role.ADMIN,))
        member = get_object_or_404(candidates().select_for_update(of=("self",)), pk=pk)
        if member.can_manage_payroll != enabled:
            member.can_manage_payroll = enabled
            with access_change("app", actor=request.user, audited=True):
                member.save(update_fields=["can_manage_payroll"])
            audit.record(
                user=request.user,
                obj=member,
                action=AuditAction.UPDATE,
                changes={"can_manage_payroll": [not enabled, enabled]},
            )
        return Response(status=204)

    @action(detail=False, methods=["post"])
    def pay(self, request):
        data = body(request, payments.PaymentInput)
        return Response({"count": payments.register(request.user, **data)})

    @action(detail=False, methods=["get"])
    def pending(self, request):
        """Quién queda por cobrar en un mes aprobado, sin paginar: es lo que se va a pagar."""
        params = PendingFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        return Response(payments.pending_output(params.validated_data["month"]))

    @action(detail=False, methods=["post"], url_path="pay-all")
    def pay_all(self, request):
        data = body(request, payments.PayAllInput)
        return Response({"count": payments.pay_all(request.user, **data)})

    @action(detail=True, methods=["get"])
    def payments(self, request, pk=None):
        HistoryFilter(data=request.query_params).is_valid(raise_exception=True)
        slip = get_object_or_404(Payslip.objects.all(), pk=pk)
        rows = (
            SalaryPayment.objects.filter(payslip__employee_id=slip.employee_id)
            .select_related("payslip", "reversal")
            .order_by("-date", "-id")
        )
        return self.get_paginated_response(
            payments.PaymentOutput(self.paginate_queryset(rows), many=True).data
        )

    @action(detail=True, methods=["get"])
    def voucher(self, request, pk=None):
        from .payslip_pdf import voucher

        params = Language(data=request.query_params)
        params.is_valid(raise_exception=True)
        lang = params.validated_data["lang"]
        payment = get_object_or_404(
            SalaryPayment.objects.select_related("payslip", "reversal"), pk=pk
        )
        response = HttpResponse(voucher(payment, lang), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="payment-{payment.pk}.pdf"'
        audit.record(
            user=request.user, obj=payment, action=AuditAction.EXPORT, changes={"language": lang}
        )
        return response

    @action(detail=True, methods=["post"], url_path="reverse")
    def reverse_payment(self, request, pk=None):
        data = body(request, payments.ReverseInput)
        reversal = payments.reverse_payment(request.user, pk, data["reason"])
        return Response(payments.ReversalOutput(reversal).data, status=201)
