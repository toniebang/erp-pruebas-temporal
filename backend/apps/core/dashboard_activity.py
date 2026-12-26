"""Columna «Actividad reciente» del dashboard de Inicio (D-187; docs/dashboard.md §4.12).

``GET /api/dashboard/activity/``: SOLO administradores (P-C1). Últimos movimientos de
los DEMÁS usuarios de la empresa activa, leídos de la auditoría existente
(``core_auditlog``), en resumen: quién, qué acción, sobre qué documento y cuándo.

Qué NO sale (docs/dashboard.md §4.12):
- Las acciones del propio usuario que mira y las del sistema (sin usuario).
- Los cambios de usuarios y accesos (membresías, invitaciones, usuarios): solo en la
  pantalla de Usuarios. Tampoco la empresa, sus datos fiscales, la configuración, los
  adjuntos ni las exportaciones. Se usa una LISTA BLANCA de tipos de objeto
  (``ACTIVITY_TYPES``): un tipo nuevo de la auditoría no aparece hasta añadirlo aquí.
- Los datos sensibles de ``changes`` (importes, líneas, terceros, emails, notas...): la
  consulta solo extrae de ``changes`` las claves de ``ACTIVITY_TYPES`` (número del
  documento, código, fechas, estado), nunca el JSON completo.

Paginación por cursor (``before`` = id del último registro recibido), 20 por página:
«Cargar más» no repite ni salta registros aunque lleguen otros nuevos mientras tanto.
Orden ``(-created_at, -id)``, el del índice ``auditlog_company_created``. El cursor tiene
que ser un registro que la propia lista podría devolver (misma empresa, tipo y acción de
la lista blanca, de otro usuario): si no, 400 (no sirve para sondear la auditoría).

Coste acotado (revisión de seguridad, M2): solo los registros de los últimos
``ACTIVITY_WINDOW_DAYS`` días (90), así que la consulta recorre como mucho ese tramo del
índice aunque la auditoría tenga años o casi todo sea del propio usuario; además, tiempo
máximo por sentencia ``REPORT_STATEMENT_TIMEOUT`` (``SET LOCAL``, como los informes) y,
si se supera, 503 con ``Retry-After`` de 60 s, como los informes.

Email del autor (B2): solo si sigue siendo miembro ACTIVO de la empresa (el administrador
ya lo ve en Usuarios); de un antiguo miembro, solo el nombre (``email`` null; la interfaz
muestra «Antiguo usuario» si tampoco hay nombre).

Privacidad: es actividad de empleados. POR VERIFICAR: plazo de conservación y obligación
de informar a los usuarios según la normativa de protección de datos de Guinea
Ecuatorial (el mismo aviso que el estado «en línea» de la función B).
"""

from __future__ import annotations

import datetime

from django.conf import settings
from django.db import DatabaseError, connection
from django.db.models import Exists, OuterRef, Q
from django.db.models.fields.json import KT
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from .api import CompanyScopedMixin
from .fields import MAX_ID, StrictIntegerField, StrictQueryParamsMixin
from .member_names import MemberNames
from .models import AuditAction, AuditLog, Membership, Role
from .permissions import require_company_role
from .tenancy import require_current_company_id
from .throttling import CompanyReadThrottle

ACTIVITY_PAGE_SIZE = 20
# Ventana de la columna (M2): actividad de los últimos 90 días, nunca toda la auditoría.
ACTIVITY_WINDOW_DAYS = 90
QUERY_CANCELED = "57014"
ACTIVITY_TIMEOUT_MESSAGE = "La actividad reciente tarda demasiado. Inténtalo de nuevo en un minuto."
ACTIVITY_TIMEOUT_RETRY_AFTER = "60"
ACTIVITY_ROLES = (Role.ADMIN,)

# Tipo de objeto de la auditoría -> (clave de la API, acciones que se muestran).
ACTIVITY_TYPES: dict[str, tuple[str, tuple[str, ...]]] = {
    "accounting.JournalEntry": ("journal_entry", (AuditAction.CREATE, AuditAction.REVERSE)),
    "invoicing.Invoice": (
        "sales_invoice",
        (AuditAction.CREATE, AuditAction.UPDATE, AuditAction.DELETE, AuditAction.ISSUE),
    ),
    "invoicing.PurchaseInvoice": (
        "purchase_invoice",
        (AuditAction.CREATE, AuditAction.UPDATE, AuditAction.DELETE, AuditAction.REGISTER),
    ),
    "parties.Party": ("party", (AuditAction.CREATE, AuditAction.UPDATE)),
    "accounting.Account": ("account", (AuditAction.CREATE, AuditAction.UPDATE)),
    "accounting.Journal": ("journal", (AuditAction.CREATE, AuditAction.UPDATE)),
    "accounting.FiscalYear": ("fiscal_year", (AuditAction.CREATE,)),
    "accounting.AccountingPeriod": ("period", (AuditAction.UPDATE,)),
    # Nómina (D-248): cambios de otros usuarios, con el código del empleado o el mes como
    # referencia; sin importes, nombres ni motivos. No salen las descargas de PDF ni la
    # delegación de nóminas (accesos), las revisiones de recibos ni los movimientos
    # automáticos.
    "payroll.ContractRevision": ("employee", (AuditAction.CREATE,)),
    "payroll.Employee": ("employee", (AuditAction.DELETE,)),
    "payroll.Incident": ("incident", (AuditAction.CREATE, AuditAction.UPDATE)),
    "payroll.Advance": ("advance", (AuditAction.CREATE,)),
    "payroll.AdvanceMovement": ("advance_movement", (AuditAction.CREATE,)),
    "payroll.VacationMovement": ("vacation", (AuditAction.CREATE,)),
    "core.Company": ("payroll_month", (AuditAction.CREATE,)),
    "payroll.PayrollApproval": ("payroll_approval", (AuditAction.CREATE, AuditAction.UPDATE)),
    "payroll.SalaryPaymentReversal": ("salary_reversal", (AuditAction.CREATE,)),
    "payroll.PayrollSettings": ("payroll_settings", (AuditAction.CREATE,)),
}

# Condición extra de algunos tipos: de la empresa solo el cálculo del mes de nómina (no sus
# datos ni su configuración) y de las vacaciones solo los ajustes manuales.
_EXTRA = {
    "core.Company": Q(changes__has_key="payroll_month"),
    "payroll.VacationMovement": Q(changes__kind="adjust"),
}

_ALLOWED = Q()
for _object_type, (_key, _actions) in ACTIVITY_TYPES.items():
    _ALLOWED |= Q(object_type=_object_type, action__in=_actions) & _EXTRA.get(_object_type, Q())

# Referencia de cada tipo de nómina: clave de ``changes`` y si es un mes (se envía AAAA-MM).
_PAYROLL_REFERENCE = {
    "payroll.ContractRevision": ("code", False),
    "payroll.Employee": ("code", False),
    "payroll.Incident": ("code", False),
    "payroll.Advance": ("code", False),
    "payroll.AdvanceMovement": ("code", False),
    "payroll.VacationMovement": ("code", False),
    "payroll.SalaryPaymentReversal": ("code", False),
    "core.Company": ("payroll_month", True),
    "payroll.PayrollApproval": ("month", True),
    "payroll.PayrollSettings": ("effective_from", True),
}


class ActivityQuery(StrictQueryParamsMixin, serializers.Serializer):
    before = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)


def _reference(row: dict) -> str | None:
    """Texto corto del documento: número (asientos y facturas emitidas o registradas),
    código (cuentas, diarios y terceros), fechas (ejercicio) o mes (periodo). None si el
    registro no lo lleva (p. ej. un borrador de factura, que aún no tiene número)."""
    object_type = row["object_type"]
    if object_type in _PAYROLL_REFERENCE:
        key, is_month = _PAYROLL_REFERENCE[object_type]
        value = row[key]
        if not value or value.startswith(("[", "{")):
            return None
        return value[:7] if is_month else value
    if object_type == "accounting.FiscalYear":
        if row["start_date"] and row["end_date"]:
            return f"{row['start_date']}/{row['end_date']}"
        return None
    if object_type == "accounting.AccountingPeriod":
        start = row["start_date"]
        return start[:7] if start else None  # AAAA-MM
    value = row["code"] if object_type in _CODE_TYPES else row["number"]
    # En una modificación la clave puede ser [anterior, nuevo] (JSON): no se muestra.
    if not value or value.startswith(("[", "{")):
        return None
    return value


_CODE_TYPES = ("accounting.Account", "accounting.Journal", "parties.Party")


def _status(row: dict) -> str | None:
    """Matiz del texto: estado nuevo de un periodo o de una incidencia, tipo de cambio de
    la ficha de un empleado, anticipo o préstamo, y tipo de movimiento de un anticipo."""
    object_type = row["object_type"]
    if object_type == "accounting.AccountingPeriod":
        return row["new_status"]
    if object_type == "payroll.ContractRevision":
        return "created" if row["created"] == "true" else row["event"]
    if object_type == "payroll.Incident":
        # Alta (o registro anterior a D-249): texto; modificación: [anterior, nuevo].
        return row["new_status"] or row["plain_status"]
    if object_type == "payroll.Advance":
        return "loan" if row["loan"] == "true" else "advance"
    if object_type == "payroll.AdvanceMovement":
        return row["kind"]
    return None


def recent_activity(*, user, before: int | None = None) -> dict:
    """Página de actividad de los demás usuarios (ver el docstring del módulo).

    Dos consultas como mucho (el cursor y la página), con el usuario y su membresía en
    la misma consulta: sin N+1. Lanza ``NotAuthorizedError`` si ``user`` no es administrador."""
    require_company_role(user, ACTIVITY_ROLES)
    company_id = require_current_company_id()
    # Lo que la lista puede devolver (sin la ventana): también valida el cursor.
    visible = AuditLog.objects.filter(_ALLOWED, company_id=company_id, user__isnull=False).exclude(
        user_id=user.pk
    )
    since = timezone.now() - datetime.timedelta(days=ACTIVITY_WINDOW_DAYS)
    rows = visible.filter(created_at__gte=since)
    if before is not None:
        cursor = visible.filter(pk=before).values_list("created_at", flat=True).first()
        if cursor is None:
            raise serializers.ValidationError({"before": ["Cursor no válido."]})
        rows = rows.filter(Q(created_at__lt=cursor) | Q(created_at=cursor, pk__lt=before))
    active_member = Membership.objects.filter(
        user_id=OuterRef("user_id"), company_id=company_id, is_active=True
    )
    page = list(
        rows.order_by("-created_at", "-id")
        .annotate(
            number=KT("changes__number"),
            code=KT("changes__code"),
            start_date=KT("changes__start_date"),
            end_date=KT("changes__end_date"),
            new_status=KT("changes__status__1"),
            plain_status=KT("changes__status"),
            event=KT("changes__event"),
            created=KT("changes__created"),
            loan=KT("changes__loan"),
            kind=KT("changes__kind"),
            month=KT("changes__month"),
            payroll_month=KT("changes__payroll_month"),
            effective_from=KT("changes__effective_from"),
            is_member=Exists(active_member),
        )
        .values(
            "id",
            "action",
            "object_type",
            "object_id",
            "created_at",
            "user_id",
            "user__full_name",
            "user__email",
            "number",
            "code",
            "start_date",
            "end_date",
            "new_status",
            "plain_status",
            "event",
            "created",
            "loan",
            "kind",
            "month",
            "payroll_month",
            "effective_from",
            "is_member",
        )[: ACTIVITY_PAGE_SIZE + 1]
    )
    more = len(page) > ACTIVITY_PAGE_SIZE
    page = page[:ACTIVITY_PAGE_SIZE]
    date_time = serializers.DateTimeField()
    known = MemberNames(company_id)
    results = []
    for row in page:
        object_type = row["object_type"]
        results.append(
            {
                "id": row["id"],
                "user": {
                    "id": row["user_id"],
                    "full_name": known.name(row["user_id"], row["user__full_name"]),
                    # Solo administradores ven esta lista: ya ven los emails internos
                    # de los miembros (VIEW_INTERNAL_USER_EMAIL_ROLES). De un antiguo
                    # miembro, no (B2): solo el nombre.
                    "email": row["user__email"] if row["is_member"] else None,
                },
                "action": row["action"],
                "object_type": ACTIVITY_TYPES[object_type][0],
                "object_id": int(row["object_id"]) if row["object_id"].isdigit() else None,
                "reference": _reference(row),
                # Periodo: open | locked | closed. Nómina: ver ``_status``. Null en los demás.
                "status": _status(row),
                "created_at": date_time.to_representation(row["created_at"]),
            }
        )
    return {
        "results": results,
        "next_before": results[-1]["id"] if more else None,
    }


class DashboardActivityView(CompanyScopedMixin, APIView):
    """``GET /api/dashboard/activity/?before=<id>`` (solo administradores, P-C1)."""

    action_roles = {"get": ACTIVITY_ROLES}

    def get_throttles(self):
        # Lectura ligera (una página de la auditoría), como la lista de Usuarios.
        return [CompanyReadThrottle("dashboard_activity", "MEMBERSHIP_LIST_THROTTLE_RATE")]

    def get(self, request):
        query = ActivityQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        # En la transacción de la petición (company_context): dura hasta el final.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                [settings.REPORT_STATEMENT_TIMEOUT],
            )
        return Response(recent_activity(user=request.user, **query.validated_data))

    def handle_exception(self, exc):
        # El manejador global ya da 503 a 57014; aquí, el mensaje y el Retry-After de los
        # informes (ReportView).
        response = super().handle_exception(exc)
        if (
            isinstance(exc, DatabaseError)
            and getattr(exc.__cause__, "sqlstate", None) == QUERY_CANCELED
        ):
            response.data = {"detail": ACTIVITY_TIMEOUT_MESSAGE}
            response["Retry-After"] = ACTIVITY_TIMEOUT_RETRY_AFTER
        return response
