from django.utils import timezone
from rest_framework import serializers

from apps.core.fields import (
    MAX_ID,
    JSONIntegerField,
    StrictFieldsMixin,
    StrictIntegerField,
    StrictQueryParamsMixin,
)
from apps.core.text import no_control_chars

from .models import ContractRevision
from .positions import BY_TITLE


class ContractInput(StrictFieldsMixin, serializers.Serializer):
    name = serializers.CharField(max_length=150, validators=[no_control_chars])
    department = serializers.CharField(max_length=100, validators=[no_control_chars])
    position = serializers.CharField(max_length=120, validators=[no_control_chars])
    schedule = serializers.ChoiceField(choices=ContractRevision.Schedule.choices)
    base_salary = serializers.DecimalField(max_digits=14, decimal_places=0, min_value=0)
    effective_from = serializers.DateField()

    def validate_effective_from(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("No se admiten cambios futuros.")
        return value


class EmployeeInput(ContractInput):
    code = serializers.RegexField(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,19}$")

    def validate_code(self, value):
        return value.upper()


class RevisionInput(ContractInput):
    version = JSONIntegerField(min_value=1, max_value=MAX_ID)


class VoidInput(StrictFieldsMixin, serializers.Serializer):
    version = JSONIntegerField(min_value=1, max_value=MAX_ID)
    reason = serializers.CharField(max_length=250, validators=[no_control_chars])


class ContractChangeInput(StrictFieldsMixin, serializers.Serializer):
    version = JSONIntegerField(min_value=1, max_value=MAX_ID)
    operation = serializers.ChoiceField(choices=("register", "renew", "terminate"))
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=200, required=False, validators=[no_control_chars])

    def validate(self, attrs):
        if attrs["operation"] != "terminate" and "end" not in attrs:
            raise serializers.ValidationError({"end": "Indica una fecha o null para indefinido."})
        return attrs


class EmployeeOutput(serializers.ModelSerializer):
    position_labels = serializers.SerializerMethodField()

    def get_position_labels(self, row):
        return BY_TITLE.get(row.position.upper())

    code = serializers.CharField(source="employee.code")
    version = serializers.IntegerField(source="pk")
    # Solo lo calcula el listado; en las demás respuestas no se ofrece anular.
    voidable = serializers.BooleanField(read_only=True, default=False)

    class Meta:
        model = ContractRevision
        fields = (
            "employee_id",
            "version",
            "code",
            "name",
            "department",
            "position",
            "position_labels",
            "schedule",
            "base_salary",
            "effective_from",
            "contract_start",
            "contract_end",
            "inactive_from",
            "exit_reason",
            "event",
            "contract_status",
            "voidable",
        )


class HistoryFilter(StrictQueryParamsMixin, serializers.Serializer):
    page = StrictIntegerField(min_value=1, required=False)


SORT_FIELDS = ("name", "code", "department", "position", "schedule", "contract", "salary")


class EmployeeLookupFilter(HistoryFilter):
    search = serializers.CharField(max_length=100, required=False, validators=[no_control_chars])


class EmployeeFilter(HistoryFilter):
    ordering = serializers.ChoiceField(
        choices=[*SORT_FIELDS, *("-" + key for key in SORT_FIELDS)], default="name"
    )
    language = serializers.ChoiceField(choices=("es", "fr", "en"), default="es")
    department = serializers.CharField(
        max_length=100, required=False, validators=[no_control_chars]
    )
    status = serializers.ChoiceField(
        choices=("active", "unregistered", "expired", "terminated"), required=False
    )
    search = serializers.CharField(
        max_length=100, required=False, allow_blank=True, validators=[no_control_chars]
    )
    schedule = serializers.ChoiceField(choices=ContractRevision.Schedule.choices, required=False)
