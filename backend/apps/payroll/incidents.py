from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import audit
from apps.core.exceptions import ConflictError, DomainError
from apps.core.fields import MAX_ID, JSONIntegerField, NoQueryParamsSerializer, StrictFieldsMixin
from apps.core.models import AuditAction
from apps.core.text import no_control_chars

from .models import HOURS, KINDS, LEAVE, MONEY, STATES, ContractRevision, Incident, IncidentRevision
from .permissions import PAYROLL_ROLES
from .serializers import HistoryFilter
from .services import lock_employee
from .vacations import apply_decision
from .views import PayrollViewSet


class Filters(HistoryFilter):
    search = serializers.CharField(max_length=100, required=False, validators=[no_control_chars])
    status = serializers.ChoiceField(choices=STATES, required=False)
    kind = serializers.ChoiceField(choices=KINDS, required=False)
    since = serializers.DateField(required=False)
    until = serializers.DateField(required=False)

    def validate(self, data):
        if data.get("since") and data.get("until") and data["since"] > data["until"]:
            raise serializers.ValidationError({"until": "El periodo está invertido."})
        return data


class Details(StrictFieldsMixin, serializers.Serializer):
    kind = serializers.ChoiceField(choices=KINDS)
    start = serializers.DateField()
    end = serializers.DateField(required=False)
    hours = serializers.DecimalField(
        max_digits=4,
        decimal_places=2,
        min_value=Decimal("0.01"),
        max_value=Decimal("24"),
        required=False,
    )
    amount = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=1, required=False)
    note = serializers.CharField(
        max_length=250, allow_blank=True, default="", validators=[no_control_chars]
    )

    def validate(self, data):
        kind = data["kind"]
        if ("hours" in data) != (kind in HOURS) or ("amount" in data) != (kind in MONEY):
            raise serializers.ValidationError(
                "Indica solo la cantidad correspondiente al tipo de incidencia."
            )
        end = data.setdefault("end", data["start"])
        if end < data["start"] or (kind not in LEAVE and end != data["start"]):
            raise serializers.ValidationError({"end": "Intervalo inválido para esta incidencia."})
        return data


class Create(Details):
    employee_id = JSONIntegerField(min_value=1, max_value=MAX_ID)


class Edit(Details):
    version = JSONIntegerField(min_value=1, max_value=MAX_ID)


class Decision(StrictFieldsMixin, serializers.Serializer):
    days = JSONIntegerField(min_value=1, max_value=9999, required=False)
    version = JSONIntegerField(min_value=1, max_value=MAX_ID)
    status = serializers.ChoiceField(choices=("approved", "rejected", "cancelled"))
    reason = serializers.CharField(
        max_length=250, allow_blank=True, default="", validators=[no_control_chars]
    )

    def validate(self, data):
        if data["status"] != "approved" and not data["reason"]:
            raise serializers.ValidationError({"reason": "Indica el motivo."})
        return data


class Output(serializers.ModelSerializer):
    version = serializers.IntegerField(source="id")
    employee_id = serializers.IntegerField(source="incident.employee_id")
    code = serializers.CharField(source="incident.employee.code")
    name = serializers.CharField()
    author = serializers.CharField(source="created_by.email")
    # Quien consulta registró o editó la incidencia: no puede aprobarla.
    own = serializers.BooleanField(read_only=True)

    class Meta:
        model = IncidentRevision
        fields = (
            "incident_id",
            "version",
            "employee_id",
            "code",
            "name",
            "kind",
            "start",
            "end",
            "hours",
            "amount",
            "note",
            "status",
            "reason",
            "author",
            "own",
            "created_at",
        )


def prepared_by(user):
    """Versiones pendientes (alta o edición) guardadas por el usuario."""
    return IncidentRevision.objects.filter(status="pending", created_by=user)


def rows(user=None):
    name = ContractRevision.objects.filter(employee_id=OuterRef("incident__employee_id")).order_by(
        "-id"
    )
    qs = IncidentRevision.objects.select_related("incident__employee", "created_by").annotate(
        name=Subquery(name.values("name")[:1])
    )
    if user is not None:
        qs = qs.annotate(own=Exists(prepared_by(user).filter(incident_id=OuterRef("incident_id"))))
    return qs


def current(user=None):
    last = IncidentRevision.objects.filter(incident_id=OuterRef("pk")).order_by("-id")
    ids = Incident.objects.annotate(latest=last.values("id")[:1]).values("latest")
    return rows(user).filter(pk__in=ids)


def validate_dates(employee, data, incident):
    contracts = employee.revisions.filter(contract_start__isnull=False)
    contract = contracts.filter(contract_start__lte=data["start"]).order_by("-id").first()
    if (not contract and contracts.exists()) or (
        contract
        and (
            (contract.inactive_from and data["end"] >= contract.inactive_from)
            or (contract.contract_end and data["end"] > contract.contract_end)
        )
    ):
        raise serializers.ValidationError({"start": "El intervalo queda fuera del contrato."})
    existing = current().filter(incident__employee=employee, status__in=["pending", "approved"])
    if incident:
        existing = existing.exclude(incident=incident)
    if data["kind"] in LEAVE:
        existing = existing.filter(kind__in=LEAVE, start__lte=data["end"], end__gte=data["start"])
    else:
        existing = existing.filter(**data)
    if existing.exists():
        raise serializers.ValidationError(
            "Ya existe una incidencia igual o un permiso que se solapa."
        )


AUDITED_FIELDS = ("kind", "start", "end", "hours", "amount", "status", "note", "reason")


def _audited(revision):
    return {k: getattr(revision, k) for k in AUDITED_FIELDS}


@transaction.atomic
def save(user, data, pk=None):
    incident = get_object_or_404(Incident.objects.all(), pk=pk) if pk else None
    employee = lock_employee(user, incident.employee_id if incident else data.pop("employee_id"))
    days = data.pop("days", None)
    status = data.pop("status", "pending")
    reason = data.pop("reason", "")
    if incident:
        last = incident.revisions.latest("id")
        if last.pk != data.pop("version"):
            raise ConflictError(
                "Incidencia modificada. Vuelve a abrirla.",
                code="version_conflict",
                field="version",
                extra={"current_version": last.pk},
            )
        if last.status != "pending" and not (last.status == "approved" and status == "cancelled"):
            raise serializers.ValidationError("La incidencia ya está resuelta.")
        if status == "approved" and prepared_by(user).filter(incident=incident).exists():
            # Quien prepara no aprueba, sin excepciones (D-252).
            raise DomainError(
                "Registraste o editaste esta incidencia. Debe aprobarla otra persona.",
                code="self_approval",
            )
        if status != "pending":
            data = {
                key: getattr(last, key)
                for key in ("kind", "start", "end", "hours", "amount", "note")
            }
    if status in ("pending", "approved"):
        validate_dates(employee, data, incident)
    if incident and status != "pending":
        apply_decision(employee, user, incident, data, status, days)
    creating = incident is None
    previous = None if creating else incident.revisions.latest("id")
    if creating:
        incident = Incident.objects.create(employee=employee)
    revision = IncidentRevision.objects.create(
        incident=incident, status=status, reason=reason, created_by=user, **data
    )
    # Valor anterior y nuevo (D-249); la nota y el motivo solo se nombran.
    text = ("note", "reason")
    values = (
        audit.snapshot(_audited(revision), text=text)
        if previous is None
        else audit.diff(_audited(previous), _audited(revision), text=text)
    )
    if previous is not None:
        # El estado va siempre, aunque no cambie: la actividad del inicio lo necesita.
        values.setdefault("status", [previous.status, revision.status])
    audit.record(
        user=user,
        obj=incident,
        action=AuditAction.CREATE if creating else AuditAction.UPDATE,
        changes={**values, "version": revision.pk, "code": employee.code},
    )
    return rows(user).get(pk=revision.pk)


class IncidentViewSet(PayrollViewSet):
    action_roles = dict.fromkeys(("list", "create", "history", "revise", "decide"), PAYROLL_ROLES)
    write_actions = frozenset({"create", "revise", "decide"})
    serializer_class = Output

    def page(self, qs):
        return self.get_paginated_response(Output(self.paginate_queryset(qs), many=True).data)

    def list(self, request):
        query = Filters(data=request.query_params)
        query.is_valid(raise_exception=True)
        params = query.validated_data
        qs = current(request.user)
        if term := params.get("search"):
            qs = qs.filter(Q(name__icontains=term) | Q(incident__employee__code__icontains=term))
        for key in ("kind", "status"):
            if key in params:
                qs = qs.filter(**{key: params[key]})
        if since := params.get("since"):
            qs = qs.filter(end__gte=since)
        if until := params.get("until"):
            qs = qs.filter(start__lte=until)
        return self.page(qs.order_by("-start", "-id"))

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        HistoryFilter(data=request.query_params).is_valid(raise_exception=True)
        incident = get_object_or_404(Incident.objects.all(), pk=pk)
        return self.page(rows(request.user).filter(incident=incident).order_by("-id"))

    def write(self, request, serializer, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        body = serializer(data=request.data)
        body.is_valid(raise_exception=True)
        return Response(
            Output(save(request.user, dict(body.validated_data), pk)).data,
            status=200 if pk else 201,
        )

    def create(self, request):
        return self.write(request, Create)

    @action(detail=True, methods=["post"])
    def revise(self, request, pk=None):
        return self.write(request, Edit, pk)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        return self.write(request, Decision, pk)
