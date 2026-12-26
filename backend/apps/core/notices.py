"""Campana de avisos de la barra superior (D-153, D-296, D-297).

``GET /api/notices/`` → ``{"notices": [...]}``: lo que espera a quien pregunta, calculado en
el momento. No se guarda nada: cada aviso desaparece solo cuando se resuelve. De momento
todo lo que avisa lo resuelve un administrador, así que solo él la consulta:

- ``periods_overdue``: periodos sin cerrar con el plazo orientativo vencido (D-055).
  ``count``, ``month`` (el más antiguo) y ``fiscal_year`` (el suyo).
- ``payroll_ready``: un mes con todas sus nóminas revisadas y sin aprobar. ``count`` y
  ``month``. Quien revisó alguna no puede aprobarlo (D-252): a esa persona no se le avisa.
  Si después de revisar cambia un contrato o una incidencia, el aviso sigue: comprobarlo
  obligaría a recalcular el mes en cada consulta. Lo comprueba la aprobación.

Los vencimientos de compras esperan a que el ERP registre los pagos (D-296).
"""

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from .api import CompanyScopedMixin
from .fields import NoQueryParamsSerializer
from .models import Role
from .throttling import CompanyReadThrottle

# Meses de nómina que se miran hacia atrás: uno más antiguo ya no es algo pendiente de hoy.
PAYROLL_MONTHS = 12


def overdue_periods(today) -> list[dict]:
    from apps.accounting.models import AccountingPeriod, PeriodStatus, close_overdue_cutoff

    periods = AccountingPeriod.objects.filter(end_date__lt=close_overdue_cutoff(today)).exclude(
        status=PeriodStatus.CLOSED
    )
    oldest = periods.order_by("start_date").first()
    if oldest is None:
        return []
    return [
        {
            "kind": "periods_overdue",
            "count": periods.count(),
            "month": oldest.start_date.replace(day=1),
            "fiscal_year": oldest.fiscal_year_id,
        }
    ]


def payroll_ready(user, today) -> list[dict]:
    from apps.payroll.models import PayrollApproval, Payslip

    since = today.replace(year=today.year - PAYROLL_MONTHS // 12, day=1)
    # Cada revisión o recálculo es una fila nueva: vale la última de cada empleado y mes.
    slips = Payslip.objects.filter(month__gte=since, employee__void__isnull=True)
    last = slips.order_by("month", "employee_id", "-id").distinct("month", "employee_id")
    months = (
        Payslip.objects.filter(pk__in=last.values("id"))
        .exclude(source={})
        .exclude(month__in=PayrollApproval.objects.values("month"))
        .order_by()
        .values("month")
        .annotate(
            count=Count("id"),
            waiting=Count("id", filter=Q(reviewed=False)),
            own=Count("id", filter=Q(created_by=user)),
        )
        .filter(waiting=0, own=0)
        .order_by("month")
    )
    return [{"kind": "payroll_ready", "count": m["count"], "month": m["month"]} for m in months]


class NoticesView(CompanyScopedMixin, APIView):
    action_roles = {"get": (Role.ADMIN,)}
    counts_as_activity = False

    def get_throttles(self):
        return [*super().get_throttles(), CompanyReadThrottle("notices", "NOTICES_THROTTLE_RATE")]

    def get(self, request):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        today = timezone.localdate()
        return Response({"notices": [*payroll_ready(request.user, today), *overdue_periods(today)]})
