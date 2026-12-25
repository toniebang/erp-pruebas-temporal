"""``GET /api/dashboard/``: cifras del dashboard de Inicio (función C, docs/dashboard.md).

Permisos: todos los roles pasan la primera barrera (``action_roles``) y después se exige
el acceso al dashboard (administrador, o ``can_view_dashboard``): sin él, 403 sin
ninguna cifra, antes de calcular nada. El servicio lo vuelve a exigir.

Como los informes (``ReportView``): fuera de la transacción de la petición, límite de
frecuencia que cuenta todas las peticiones que pasan los permisos (el de los informes
pesados, ``ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE``, con contador propio), tiempo máximo
por sentencia (``REPORT_STATEMENT_TIMEOUT``, 503 si se supera) y foto fija
(``last_posting_number`` y ``generated_at``). Ventana del ejercicio actual: year, quarter o month.

Caché (revisión de seguridad, M1): el cuerpo se guarda en la caché de Django
(``CACHES["default"]``) con la clave de ``dashboard.cache_key`` (empresa, moneda, hoy,
``last_posting_number`` y huella de ejercicios, periodos y facturas), durante
``DASHBOARD_CACHE_SECONDS``. Antes de leerla se comprueban SIEMPRE los permisos y el
límite de frecuencia. Con la caché, ``generated_at`` es el del cálculo (la foto fija sigue
siendo exacta: la clave lleva ``last_posting_number``). Los nombres de cuenta del gráfico 2
se leen en cada petición.

Tareas (B1): solo el resumen de close-status (clave, estado, recuento y, en periodos,
``available``), sin ``items``, ``page``, ``pages`` ni ``difference``: el dashboard no
muestra listas ni importes de cuadre (la vista close-status no cambia).

Importes como texto con los decimales de la moneda base (XAF sin decimales). La marca
``provisional`` de cada cifra señala lo que la interfaz debe rotular así
(docs/dashboard.md §4).
"""

from __future__ import annotations

import copy

from django.core.cache import cache
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from apps.core.dashboard_access import NO_DASHBOARD_MESSAGE, has_dashboard_access
from apps.core.fields import StrictQueryParamsMixin

from . import dashboard
from .report_views import ReportView, _snapshot

DASHBOARD_CACHE_SECONDS = 300
# Detalle de close-status que el dashboard no envía (B1).
TASK_DETAIL_KEYS = ("items", "page", "pages", "difference")


class DashboardParams(StrictQueryParamsMixin, serializers.Serializer):
    window = serializers.ChoiceField(choices=("year", "quarter", "month"), default="year")


def task_summary(status: dict) -> dict:
    return {
        "fiscal_year": status["fiscal_year"],
        "tasks": [
            {key: value for key, value in task.items() if key not in TASK_DETAIL_KEYS}
            for task in status["tasks"]
        ],
    }


class DashboardView(ReportView):
    params_serializer = DashboardParams
    throttle_scope = "dashboard"
    throttle_rate_setting = "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE"

    def check_permissions(self, request):
        super().check_permissions(request)
        # Antes del límite de frecuencia y de cualquier consulta de cifras.
        if not has_dashboard_access(self.get_membership(request)):
            raise PermissionDenied(NO_DASHBOARD_MESSAGE)

    def build(self, request, **params) -> dict:
        ctx = dashboard.start(request.user)
        window = params["window"]
        key = (
            f"{dashboard.cache_key(ctx)}:{window}"  # antes de leer cifras (ver dashboard.cache_key)
        )
        body = cache.get(key)
        if body is None:
            body = self.compute(request, ctx, window)
            cache.set(key, body, DASHBOARD_CACHE_SECONDS)
        elif body["expenses_by_nature"] is not None:
            body = copy.deepcopy(body)
            groups = body["expenses_by_nature"]["groups"]
            names = dashboard.expense_group_names(ctx.company_id, [g["code"] for g in groups])
            for group in groups:
                group["name"] = names.get(group["code"], "")
        return body

    def compute(self, request, ctx, window) -> dict:
        data = dashboard.build_dashboard(user=request.user, ctx=ctx, window=window)
        self.currency = data.currency
        year = data.fiscal_year
        body = {
            "currency": data.currency,
            **_snapshot(data.snapshot),
            "today": data.today.isoformat(),
            "fiscal_year": None,
            "kpis": None,
            "monthly": None,
            "expenses_by_nature": None,
            "periods": None,
            "latest_entries": None,
            "tasks": None,
        }
        if year is None:
            return body
        k = data.kpis
        money = self.money
        body["analysis"] = {
            "window": window,
            "start_date": data.start_date.isoformat(),
            "previous": None,
        }
        if data.previous:
            start, end, figures = data.previous
            body["analysis"]["previous"] = {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                **{
                    key: money(getattr(figures, key))
                    for key in (
                        "result",
                        "revenue",
                        "expenses",
                        "receivables",
                        "payables",
                        "treasury",
                    )
                },
            }
        body.update(
            {
                "fiscal_year": {
                    "id": year.pk,
                    "start_date": year.start_date.isoformat(),
                    "end_date": year.end_date.isoformat(),
                },
                "kpis": {
                    # KPI 1: −S(6+7+8) desde el inicio del ejercicio. Provisional (sin
                    # amortizaciones, provisiones, variación de existencias,
                    # periodificaciones ni impuesto). Es el resultado neto (línea XI).
                    "result": {
                        "amount": money(k.result),
                        "class_8_net": money(k.class_8_net),
                        "provisional": True,
                    },
                    # KPI 2 y 3: −S(7) y S(6).
                    "revenue": {
                        "amount": money(k.revenue),
                        "provisional": False,
                    },
                    "expenses": {
                        "amount": money(k.expenses),
                        "provisional": False,
                    },
                    # KPI 4 y 5: saldos desde el origen, con signo. Provisionales hasta las
                    # funciones 7 (IVA) y 8 (cobros y pagos).
                    "receivables": {
                        "amount": money(k.receivables),
                        "customer_advances": money(k.customer_advances),
                        "provisional": True,
                    },
                    "payables": {
                        "amount": money(k.payables),
                        "supplier_advances": money(k.supplier_advances),
                        "provisional": True,
                    },
                    # KPI 6: tesorería (``dashboard.TREASURY``), créditos −S(56) y neta.
                    "treasury": {
                        "amount": money(k.treasury),
                        "treasury_credits": money(k.treasury_credits),
                        "net_treasury": money(k.net_treasury),
                        "provisional": False,
                    },
                },
                "monthly": [
                    {
                        "month": f"{m.month.year:04d}-{m.month.month:02d}",
                        "revenue": money(m.revenue),
                        "expenses": money(m.expenses),
                        "future": m.future,
                    }
                    for m in data.monthly
                ],
                "expenses_by_nature": {
                    "groups": [
                        {"code": g.code, "name": g.name, "amount": money(g.amount)}
                        for g in data.expense_groups
                    ],
                    "others": (None if data.expense_others is None else money(data.expense_others)),
                    "others_count": data.expense_others_count,
                    "total": money(k.expenses),
                },
                "periods": {
                    "items": [
                        {
                            "id": p.id,
                            "label": p.label,
                            "start_date": p.start_date.isoformat(),
                            "end_date": p.end_date.isoformat(),
                            "status": p.status,
                            "close_deadline": p.close_deadline.isoformat(),
                            "close_overdue": p.close_overdue,
                        }
                        for p in data.periods
                    ],
                },
                "latest_entries": [
                    {
                        "id": e.id,
                        "number": e.number,
                        "registration_number": e.registration_number,
                        "fiscal_year": {
                            "id": e.fiscal_year_id,
                            "start_date": e.fiscal_year_start.isoformat(),
                            "end_date": e.fiscal_year_end.isoformat(),
                        },
                        "date": e.date.isoformat(),
                        "description": e.description,
                        "reversal_of": e.reversal_of_id,
                        "reversal_of_number": e.reversal_of_number,
                    }
                    for e in data.latest_entries
                ],
                "tasks": task_summary(data.tasks),
            }
        )
        return body
