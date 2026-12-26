from django.db.models import (
    BooleanField,
    Case,
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Lower, Upper
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.cache import patch_cache_control
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.api import CompanyScopedMixin
from apps.core.fields import EmptyBodySerializer, NoQueryParamsSerializer
from apps.core.files import uploaded_file
from apps.core.models import Role
from apps.core.throttling import CompanyReadThrottle, WriteThrottleMixin

from . import profiles
from .models import Advance, ContractRevision, Incident, Payslip, VacationMovement
from .permissions import PAYROLL_ROLES
from .positions import POSITIONS, matching_titles
from .serializers import (
    ContractChangeInput,
    EmployeeFilter,
    EmployeeInput,
    EmployeeLookupFilter,
    EmployeeOutput,
    HistoryFilter,
    RevisionInput,
    VoidInput,
)
from .services import (
    active_employees,
    change_contract,
    create_employee,
    revise_employee,
    void_employee,
)
from .vacations import Adjustment, MovementOutput, adjust, summary


def voidable():
    """Misma regla que ``services.has_history`` (D-237), para la fila más reciente."""

    def of(model):
        return Exists(model.objects.filter(employee_id=OuterRef("employee_id")))

    edited = Exists(
        ContractRevision.objects.filter(employee_id=OuterRef("employee_id")).exclude(
            pk=OuterRef("pk")
        )
    )
    blocked = edited | of(Incident) | of(Advance) | of(Payslip) | of(VacationMovement)
    return ExpressionWrapper(Q(contract_start=None) & ~blocked, output_field=BooleanField())


def ordered_directory(rows, ordering, language, states):
    key = ordering.removeprefix("-")
    if key == "position":
        rows = rows.alias(title_upper=Upper("position"))
        field = Lower(
            Case(
                *(
                    When(
                        title_upper__in=[s.upper() for s in labels.values()],
                        then=Value(labels[language]),
                    )
                    for labels in POSITIONS
                ),
                default=F("position"),
            )
        )
    elif key == "schedule":
        # Orden alfabético de las etiquetas visibles en cada idioma.
        shifts = {
            "es": ("offshore", "day", "mixed", "night"),
            "fr": ("offshore", "day", "mixed", "night"),
            "en": ("day", "mixed", "night", "offshore"),
        }[language]
        field = Case(*(When(schedule=s, then=Value(i)) for i, s in enumerate(shifts)))
    elif key == "contract":
        order = (
            ("active", "terminated", "unregistered", "expired")
            if language == "es"
            else ("active", "expired", "unregistered", "terminated")
        )
        field = Case(*(When(states[s], then=Value(i)) for i, s in enumerate(order)))
    else:
        field = {
            "name": Lower("name"),
            "department": Lower("department"),
            "code": F("employee__code"),
            "salary": F("base_salary"),
        }[key]
    primary = field.desc() if ordering.startswith("-") else field.asc()
    return rows.order_by(primary, Lower("name"), "employee_id")


class PayrollViewSet(CompanyScopedMixin, WriteThrottleMixin, viewsets.GenericViewSet):
    lookup_value_regex = "[1-9][0-9]{0,17}"

    admin_actions = frozenset(
        {"approve", "access", "delegate", "pay", "pay_all", "pending", "reverse_payment"}
    )

    def get_action_roles(self, request):
        roles = super().get_action_roles(request)
        if roles and self.action not in self.admin_actions:
            member = self.get_membership(request)
            if member.can_manage_payroll:
                return (*roles, member.role)
        return roles

    def finalize_response(self, *args, **kwargs):
        response = super().finalize_response(*args, **kwargs)
        patch_cache_control(response, private=True, no_store=True)
        return response

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.action in (
            "list",
            "history",
            "lookup",
            "vacations",
            "receipt",
            "access",
            "payments",
            "pending",
            "voucher",
            "retrieve",
            "download_document",
        ):
            throttles.append(CompanyReadThrottle("payroll_read", "PAYROLL_READ_THROTTLE_RATE"))
        return throttles


class EmployeeViewSet(PayrollViewSet):
    action_roles = dict.fromkeys(
        (
            "list",
            "create",
            "history",
            "revise",
            "contract",
            "lookup",
            "vacations",
            "adjust_vacations",
            "retrieve",
            "profile",
            "documents",
            "download_document",
            "remove_document",
        ),
        PAYROLL_ROLES,
    ) | {"void": (Role.ADMIN,)}
    admin_actions = PayrollViewSet.admin_actions | {"void"}
    write_actions = frozenset(
        {
            "create",
            "revise",
            "contract",
            "adjust_vacations",
            "void",
            "profile",
            "documents",
            "remove_document",
        }
    )
    serializer_class = EmployeeOutput

    @action(detail=True, methods=["get"])
    def vacations(self, request, pk=None):
        HistoryFilter(data=request.query_params).is_valid(raise_exception=True)
        employee = get_object_or_404(active_employees(), pk=pk)
        state = summary(employee)
        rows = (
            employee.vacation_movements.filter(id__lte=state["version"])
            .select_related("created_by")
            .order_by("-id")
        )
        response = self.get_paginated_response(
            MovementOutput(self.paginate_queryset(rows), many=True).data
        )
        response.data.update(state)
        return response

    @action(detail=True, methods=["post"], url_path="vacations/adjust")
    def adjust_vacations(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = Adjustment(data=request.data)
        body.is_valid(raise_exception=True)
        return Response(adjust(request.user, pk, **body.validated_data))

    def directory(self):
        # Seleccionar una versión por empleado ANTES de filtrar por puesto o jornada.
        last = ContractRevision.objects.filter(employee_id=OuterRef("pk")).order_by("-id")
        ids = active_employees().annotate(last_id=last.values("pk")[:1]).values("last_id")
        return ContractRevision.objects.filter(pk__in=ids).select_related("employee")

    def retrieve(self, request, pk=None):
        """Todo lo que enseña la página del empleado, salvo historial y vacaciones."""
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        row = get_object_or_404(self.directory().annotate(voidable=voidable()), employee_id=pk)
        return Response(
            {
                **self.get_serializer(row).data,
                "profile": profiles.profile_output(profiles.current(row.employee)),
                "documents": [
                    profiles.document_output(item)
                    for item in profiles.active_documents(row.employee)
                ],
            }
        )

    @action(detail=True, methods=["post"])
    def profile(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = profiles.ProfileInput(data=request.data)
        body.is_valid(raise_exception=True)
        row = profiles.save(request.user, pk, **body.validated_data)
        return Response(profiles.profile_output(row))

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def documents(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        upload = uploaded_file(request, extra=("kind",))
        item = profiles.add_document(request.user, pk, request.data["kind"], upload)
        return Response(profiles.document_output(item), status=201)

    @action(detail=True, methods=["get"], url_path="documents/(?P<document_id>[1-9][0-9]{0,17})")
    def download_document(self, request, pk=None, document_id=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        employee = get_object_or_404(active_employees(), pk=pk)
        return profiles.download_document(request.user, employee, document_id)

    @download_document.mapping.delete
    def remove_document(self, request, pk=None, document_id=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        EmptyBodySerializer(data=request.data).is_valid(raise_exception=True)
        profiles.remove_document(request.user, pk, document_id)
        return Response(status=204)

    @action(detail=False, methods=["get"])
    def lookup(self, request):
        query = EmployeeLookupFilter(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = self.directory()
        if search := query.validated_data.get("search"):
            rows = rows.filter(Q(name__icontains=search) | Q(employee__code__icontains=search))
        choices = rows.order_by(Lower("name"), "employee_id").values(
            "employee_id", "name", code=F("employee__code")
        )
        return self.get_paginated_response(list(self.paginate_queryset(choices)))

    def list(self, request):
        query = EmployeeFilter(data=request.query_params)
        query.is_valid(raise_exception=True)
        filters = query.validated_data
        rows = self.directory()
        departments = rows.order_by("department").values_list("department", flat=True).distinct()
        if department := filters.get("department"):
            rows = rows.filter(department=department)
        if term := filters.get("search"):
            rows = rows.alias(title_upper=Upper("position")).filter(
                Q(name__icontains=term)
                | Q(employee__code__icontains=term)
                | Q(position__icontains=term)
                | Q(title_upper__in=matching_titles(term))
                | Q(department__icontains=term)
            )
        if schedule := filters.get("schedule"):
            rows = rows.filter(schedule=schedule)
        today = timezone.localdate()
        included = Q(inactive_from=None) & (Q(contract_end=None) | Q(contract_end__gte=today))
        states = {
            "active": included & Q(contract_start__isnull=False),
            "unregistered": Q(contract_start=None),
            "terminated": Q(inactive_from__isnull=False),
            "expired": Q(inactive_from=None, contract_end__lt=today),
        }
        if status := filters.get("status"):
            rows = rows.filter(states[status])
        ordered = ordered_directory(
            rows.annotate(voidable=voidable()), filters["ordering"], filters["language"], states
        )
        page = self.paginate_queryset(ordered)
        response = self.get_paginated_response(self.get_serializer(page, many=True).data)
        total = rows.filter(included).aggregate(total=Sum("base_salary", default=0))["total"]
        response.data["total_base_salary"] = str(total)
        response.data["departments"] = list(departments)
        return response

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        HistoryFilter(data=request.query_params).is_valid(raise_exception=True)
        employee = get_object_or_404(active_employees(), pk=pk)
        rows = employee.revisions.select_related("employee").order_by("-id")
        return self.get_paginated_response(
            self.get_serializer(self.paginate_queryset(rows), many=True).data
        )

    @action(detail=True, methods=["post"])
    def contract(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = ContractChangeInput(data=request.data)
        body.is_valid(raise_exception=True)
        row = change_contract(request.user, pk, **body.validated_data)
        return Response(self.get_serializer(row).data)

    def create(self, request):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = EmployeeInput(data=request.data)
        body.is_valid(raise_exception=True)
        row = create_employee(request.user, **body.validated_data)
        return Response(self.get_serializer(row).data, status=201)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = VoidInput(data=request.data)
        body.is_valid(raise_exception=True)
        void_employee(request.user, pk, **body.validated_data)
        return Response(status=204)

    @action(detail=True, methods=["post"])
    def revise(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = RevisionInput(data=request.data)
        body.is_valid(raise_exception=True)
        row = revise_employee(request.user, pk, **body.validated_data)
        return Response(self.get_serializer(row).data)
