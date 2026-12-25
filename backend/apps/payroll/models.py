import uuid

from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.files import MAX_FILE_BYTES
from apps.core.models import TenantModel, User


class Employee(TenantModel):
    """Identidad estable para contratos, incidencias y futuras nóminas."""

    code = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="employee_code_unique"),
            models.UniqueConstraint(fields=["company", "id"], name="employee_company_pk"),
            models.CheckConstraint(
                condition=Q(code__regex=r"^[A-Z0-9][A-Z0-9_-]{0,19}$"), name="employee_code_format"
            ),
        ]


class ContractRevision(TenantModel):
    """Una versión por cambio. El historial conserva incluso correcciones del mismo día."""

    class Schedule(models.TextChoices):
        DAY = "day", "Diurna"
        NIGHT = "night", "Nocturna"
        MIXED = "mixed", "Mixta"
        OFFSHORE = "offshore", "Costa afuera"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="revisions")
    name = models.CharField(max_length=150)
    position = models.CharField(max_length=120)
    department = models.CharField(max_length=100)
    schedule = models.CharField(max_length=10, choices=Schedule)
    base_salary = models.DecimalField(max_digits=14, decimal_places=0)
    effective_from = models.DateField()
    # NULL en las fichas anteriores al registro de contratos.
    contract_start = models.DateField(null=True)
    contract_end = models.DateField(null=True)
    inactive_from = models.DateField(null=True)
    exit_reason = models.CharField(max_length=200, default="", blank=True)
    event = models.CharField(max_length=12, default="conditions")

    @property
    def contract_status(self):
        if not self.contract_start:
            return "unregistered"
        if self.inactive_from:
            return "terminated"
        if self.contract_end and self.contract_end < timezone.localdate():
            return "expired"
        return "active"

    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "employee", "-id"], name="contract_latest_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(contract_start=None, contract_end=None, inactive_from=None)
                | (
                    Q(contract_start__isnull=False, contract_start__lte=models.F("effective_from"))
                    & (Q(contract_end=None) | Q(contract_end__gte=models.F("effective_from")))
                ),
                name="contract_dates_valid",
            ),
            models.CheckConstraint(
                condition=Q(inactive_from=None, exit_reason="")
                | (
                    Q(inactive_from__isnull=False, inactive_from=models.F("effective_from"))
                    & ~Q(exit_reason="")
                ),
                name="contract_exit_valid",
            ),
            models.CheckConstraint(
                condition=Q(base_salary__gte=0), name="contract_salary_nonnegative"
            ),
            models.CheckConstraint(
                condition=Q(schedule__in=["day", "night", "mixed", "offshore"]),
                name="contract_schedule_valid",
            ),
        ]


class Incident(TenantModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="incidents")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "id"], name="incident_company_pk")
        ]


HOURS = ("day_overtime", "night_overtime", "absence", "late")
LEAVE = ("vacation", "leave")
MONEY = ("bonus", "deduction")
KINDS = HOURS + LEAVE + MONEY
STATES = ("pending", "approved", "rejected", "cancelled")


class IncidentRevision(TenantModel):
    incident = models.ForeignKey(Incident, on_delete=models.PROTECT, related_name="revisions")
    kind = models.CharField(max_length=16)
    start = models.DateField()
    end = models.DateField()
    hours = models.DecimalField(max_digits=4, decimal_places=2, null=True)
    amount = models.DecimalField(max_digits=14, decimal_places=0, null=True)
    note = models.CharField(max_length=250, blank=True)
    status = models.CharField(max_length=10)
    reason = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["company", "incident", "-id"], name="incident_latest_idx"),
            models.Index(fields=["company", "-start", "-id"], name="incident_date_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(status__in=STATES), name="incident_state_valid"),
            models.CheckConstraint(
                condition=(
                    Q(kind__in=LEAVE, end__gte=models.F("start"), hours=None, amount=None)
                    | Q(
                        kind__in=HOURS,
                        end=models.F("start"),
                        hours__isnull=False,
                        hours__gt=0,
                        hours__lte=24,
                        amount=None,
                    )
                    | Q(
                        kind__in=MONEY,
                        end=models.F("start"),
                        hours=None,
                        amount__isnull=False,
                        amount__gt=0,
                    )
                ),
                name="incident_value_valid",
            ),
        ]


class VacationMovement(TenantModel):
    employee = models.ForeignKey(
        Employee, on_delete=models.PROTECT, related_name="vacation_movements"
    )
    incident = models.ForeignKey(
        Incident, on_delete=models.PROTECT, null=True, related_name="vacation_movements"
    )
    kind = models.CharField(max_length=12)
    days = models.IntegerField()
    reason = models.CharField(max_length=250, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")

    class Meta:
        indexes = [
            models.Index(fields=["company", "employee", "-id"], name="vacation_employee_idx")
        ]
        constraints = [
            models.UniqueConstraint(fields=["incident", "kind"], name="vacation_once"),
            models.CheckConstraint(
                condition=(
                    (Q(kind="adjust", incident=None) & ~Q(days=0) & ~Q(reason=""))
                    | Q(kind="debit", incident__isnull=False, days__lt=0)
                    | Q(kind="refund", incident__isnull=False, days__gt=0)
                ),
                name="vacation_kind_valid",
            ),
        ]


class Advance(TenantModel):
    """Entrega a empleado. Solo los préstamos tienen cuota y primer mes."""

    installment = models.DecimalField(max_digits=14, decimal_places=0, null=True)
    first_month = models.DateField(null=True)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="advances")
    request_key = models.CharField(max_length=32)
    date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=0)
    note = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "-date", "-id"], name="advance_date_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(installment__isnull=True, first_month__isnull=True)
                | Q(
                    installment__isnull=False,
                    first_month__isnull=False,
                    first_month__day=1,
                    installment__gt=0,
                    installment__lte=models.F("amount"),
                ),
                name="employee_loan_terms",
            ),
            models.UniqueConstraint(fields=["company", "id"], name="advance_company_pk"),
            models.UniqueConstraint(
                fields=["company", "request_key"], name="advance_request_unique"
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="advance_positive"),
        ]


class AdvanceMovement(TenantModel):
    payslip = models.ForeignKey(
        "Payslip", on_delete=models.PROTECT, null=True, related_name="loan_movements"
    )
    advance = models.ForeignKey(Advance, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=10)
    date = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=0)
    note = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "advance", "-id"], name="advance_movement_idx")]
        constraints = [
            models.UniqueConstraint(fields=["advance", "payslip"], name="loan_per_slip_once"),
            models.CheckConstraint(
                condition=Q(kind="payroll", amount__gt=0, payslip__isnull=False)
                | (
                    Q(payslip__isnull=True)
                    & (
                        Q(kind="repay", amount__gt=0)
                        | (Q(kind="correct", amount__lt=0) & ~Q(note=""))
                        | (Q(kind="cancel", amount=0) & ~Q(note=""))
                    )
                ),
                name="advance_movement_valid",
            ),
            models.UniqueConstraint(
                fields=["advance"], condition=Q(kind="cancel"), name="advance_single_cancel"
            ),
        ]


class Payslip(TenantModel):
    """Cada cálculo y revisión conserva su propia foto de datos e importes."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payslips")
    month = models.DateField()
    source = models.JSONField()
    inputs = models.JSONField(default=dict)
    gross = models.DecimalField(max_digits=20, decimal_places=0)
    deductions = models.DecimalField(max_digits=20, decimal_places=0)
    net = models.DecimalField(max_digits=20, decimal_places=0)
    reviewed = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["company", "month", "employee", "-id"], name="payslip_latest_idx")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "id"], name="payroll_payslip_company_id_unique"
            ),
            models.CheckConstraint(
                condition=Q(
                    net=models.F("gross") - models.F("deductions"), gross__gte=0, deductions__gte=0
                ),
                name="payslip_net_valid",
            ),
        ]


class PayrollApproval(TenantModel):
    month = models.DateField()
    version = models.BigIntegerField()
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "month"], name="payroll_month_once")
        ]


class SalaryPayment(TenantModel):
    payslip = models.ForeignKey(Payslip, on_delete=models.PROTECT, related_name="payments")
    date = models.DateField()
    amount = models.DecimalField(max_digits=20, decimal_places=0)
    reference = models.CharField(max_length=80)
    request_key = models.CharField(max_length=32)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    author = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "id"], name="salary_payment_company_id"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="salary_payment_positive"),
            models.UniqueConstraint(
                fields=["company", "payslip", "reference"], name="salary_payment_ref_once"
            ),
            models.UniqueConstraint(
                fields=["company", "request_key", "payslip"], name="salary_payment_request_once"
            ),
        ]


class EmployeeVoid(TenantModel):
    """Anulación de un empleado creado por error (D-237, decisión del usuario).

    La ficha y sus versiones son inmutables, así que no se borran: esta fila, también
    inmutable, la saca de listas, buscadores y nóminas. Solo se admite sin historial
    (una única versión, sin contrato registrado, incidencias, anticipos, nóminas ni
    movimientos de vacaciones). El código queda reservado."""

    employee = models.OneToOneField(Employee, on_delete=models.PROTECT, related_name="void")
    reason = models.CharField(max_length=250)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    author = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=~Q(reason=""), name="employee_void_reason")]


class EmployeeProfile(TenantModel):
    """Datos de pago e identificación del empleado (D-281). Una fila por cambio, como la
    ficha: la última es la vigente y las anteriores dicen quién cambió la cuenta y cuándo."""

    class Method(models.TextChoices):
        CASH = "cash", "Efectivo"
        TRANSFER = "transfer", "Transferencia"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="profiles")
    # Vacía: sin forma de pago habitual.
    payment_method = models.CharField(max_length=10, choices=Method, blank=True)
    bank = models.CharField(max_length=100, blank=True)
    account_holder = models.CharField(max_length=150, blank=True)
    # Formato de las cuentas CEMAC POR VERIFICAR: se guarda como se escribe.
    account_number = models.CharField(max_length=50, blank=True)
    id_document = models.CharField(max_length=40, blank=True)
    tax_id = models.CharField(max_length=40, blank=True)
    inseso_number = models.CharField(max_length=40, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    author = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "employee", "-id"], name="profile_latest_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(payment_method__in=["", "cash", "transfer"]),
                name="profile_method_valid",
            ),
            models.CheckConstraint(
                condition=~Q(payment_method="transfer") | (~Q(bank="") & ~Q(account_number="")),
                name="profile_transfer_account",
            ),
        ]


MAX_DOCUMENTS = 10


class EmployeeDocument(TenantModel):
    """CV y contratos firmados, con las mismas garantías que los justificantes de compra
    (D-150): el archivo no cambia y retirarlo solo lo marca."""

    class Kind(models.TextChoices):
        CV = "cv", "CV"
        CONTRACT = "contract", "Contrato firmado"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="documents")
    kind = models.CharField(max_length=10, choices=Kind)
    slot = models.PositiveSmallIntegerField()
    storage_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    filename = models.CharField(max_length=180)
    content_type = models.CharField(max_length=32)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, related_name="+")
    deleted_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=["cv", "contract"]), name="employee_document_kind"
            ),
            models.CheckConstraint(
                condition=Q(slot__range=(1, MAX_DOCUMENTS)), name="employee_document_slot"
            ),
            models.UniqueConstraint(
                fields=["company", "employee", "slot"],
                condition=Q(deleted_at=None),
                name="employee_document_active_slot",
            ),
            models.CheckConstraint(
                condition=Q(size__range=(1, MAX_FILE_BYTES)), name="employee_document_size"
            ),
            models.CheckConstraint(
                condition=Q(deleted_at=None, deleted_by=None)
                | Q(deleted_at__isnull=False, deleted_by__isnull=False),
                name="employee_document_state",
            ),
        ]


class SalaryPaymentReversal(TenantModel):
    """Anulación íntegra e inmutable de una sola entrega, incluso dentro de un lote."""

    payment = models.OneToOneField(SalaryPayment, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=250)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    author = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(reason=""), name="salary_reversal_reason")
        ]


class PayrollSettings(TenantModel):
    """Ajustes de nómina de la empresa con vigencia mensual (D-232).

    Inmutable: cada cambio es una fila nueva. Para un mes vale la última fila (por
    ``effective_from`` y después por ``id``) cuyo ``effective_from`` no sea posterior a
    ese mes. ``None`` significa «sin configurar». Importes en XAF por hora extra y
    porcentajes sobre la base que fije el cálculo. Todos los valores son POR VERIFICAR
    con asesora (art. 78 y cotizaciones)."""

    effective_from = models.DateField()
    day_overtime_rate = models.DecimalField(max_digits=14, decimal_places=0, null=True)
    night_overtime_rate = models.DecimalField(max_digits=14, decimal_places=0, null=True)
    social_rate = models.DecimalField(max_digits=6, decimal_places=3, null=True)
    fund_rate = models.DecimalField(max_digits=6, decimal_places=3, null=True)
    employer_rate = models.DecimalField(max_digits=6, decimal_places=3, null=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    author = models.CharField(max_length=254)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(effective_from__day=1), name="payroll_settings_first_day"
            ),
            models.CheckConstraint(
                condition=(Q(day_overtime_rate__isnull=True) | Q(day_overtime_rate__gte=0))
                & (Q(night_overtime_rate__isnull=True) | Q(night_overtime_rate__gte=0)),
                name="payroll_settings_rates_positive",
            ),
            models.CheckConstraint(
                condition=(Q(social_rate__isnull=True) | Q(social_rate__range=(0, 100)))
                & (Q(fund_rate__isnull=True) | Q(fund_rate__range=(0, 100)))
                & (Q(employer_rate__isnull=True) | Q(employer_rate__range=(0, 100))),
                name="payroll_settings_percent_range",
            ),
        ]
