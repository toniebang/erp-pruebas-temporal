"""Nóminas mensuales en XAF. Salario, horas extra y cotizaciones se calculan con los ajustes
de nómina del mes (D-232 a D-234) y el impuesto con la tabla de la ley, salvo corrección a
mano (D-311); los demás importes se revisan a mano."""

import calendar
import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Max, Min, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers

from apps.core import audit, two_factor
from apps.core.exceptions import ConflictError, DomainError
from apps.core.models import AuditAction, Company, Role
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id

from .advances import advances
from .incidents import current
from .income_tax import applicable_scale, monthly_tax
from .models import AdvanceMovement, ContractRevision, PayrollApproval, Payslip
from .permissions import require_payroll
from .profiles import account_changes
from .rates import VALUES as SETTING_VALUES
from .rates import applicable

FIELDS = (
    "salary",
    "day_rate",
    "night_rate",
    "extra",
    "exempt",
    "absence_cost",
    "social",
    "fund",
    "tax",
    "other",
    "employer",
)
VARIABLES = ("day_overtime", "night_overtime", "absence", "late", "bonus", "deduction")


def latest(month):
    rows = Payslip.objects.filter(month=month, employee__void__isnull=True)
    ids = rows.order_by("employee_id", "-id").distinct("employee_id").values("id")
    return rows.filter(pk__in=ids).exclude(source={})


def version(month):
    return Payslip.objects.filter(month=month).aggregate(v=Max("id", default=0))["v"]


# Corte de incidencias del 16 del mes anterior al 15 del mes de la nómina (D-233).
CUTOFF_DAY = 15
# Importes que calcula el servidor (D-234): no se editan en la revisión.
COMPUTED = ("salary", "day_rate", "night_rate", "social", "fund", "employer")
MANUAL = ("extra", "exempt", "absence_cost", "other")
OVERTIME = ("day_overtime", "night_overtime")


def incident_period(month):
    """Del 16 del mes anterior al 15 del mes de la nómina, ambos incluidos."""
    previous = (month - datetime.timedelta(days=1)).replace(day=CUTOFF_DAY + 1)
    return previous, month.replace(day=CUTOFF_DAY)


def worked_days(month, start, last_day):
    """Días trabajados del mes sobre 30 (D-234, POR VERIFICAR con asesora). ``start`` y
    ``last_day`` son el primer y el último día trabajados, o None si no limitan."""
    end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    first = max(start, month) if start else month
    last = min(last_day, end) if last_day else end
    if last < first:
        return 0
    if first == month and last == end:
        return 30
    end_day = 30 if last == end else min(last.day, 30)
    return max(0, end_day - min(first.day, 30) + 1)


def money(value):
    return Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP)


def settled_incidents(month):
    """Incidencias ya pagadas en otro mes aprobado, y horas extra excluidas allí que aún
    no se han pagado (pasan al mes siguiente, decisión del usuario)."""
    months = PayrollApproval.objects.exclude(month=month).values("month")
    rows = Payslip.objects.filter(month__in=months)
    ids = rows.order_by("month", "employee_id", "-id").distinct("month", "employee_id")
    paid, excluded = set(), set()
    for source, inputs in Payslip.objects.filter(pk__in=ids.values("id")).values_list(
        "source", "inputs"
    ):
        skipped = set(inputs.get("excluded_overtime", []))
        excluded |= skipped
        # Solo las variables se pagan; las informativas (vacaciones, permisos) que siguen
        # en el mes siguiente vuelven a mostrarse en su recibo.
        paid |= {i[0] for i in source.get("incidents", []) if i[1] in VARIABLES} - skipped
    return paid, excluded - paid


def late_window(month):
    """Periodos ya cerrados en los que aún puede quedar una incidencia sin pagar (aprobada
    tarde): desde el primer periodo aprobado hasta el último aprobado antes de ``month``.
    Lo anterior al primer mes aprobado se liquidó fuera del sistema (decisión del
    usuario: las tardías pasan al mes siguiente)."""
    bounds = PayrollApproval.objects.filter(month__lt=month).aggregate(
        first=Min("month"), last=Max("month")
    )
    if bounds["first"] is None:
        return None
    return incident_period(bounds["first"])[0], incident_period(bounds["last"])[1]


def salary_segments(employees, month, end):
    """Salario base por tramos cuando la ficha cambia de salario dentro del mes (decisión
    del usuario: prorrateo sobre 30 días). Devuelve ``{empleado: [(desde, base), ...]}``
    solo para quien tiene más de un salario en el mes."""
    changes = {}
    rows = (
        ContractRevision.objects.filter(
            employee_id__in=employees, effective_from__gt=month, effective_from__lte=end
        )
        .order_by("employee_id", "effective_from", "id")
        .values_list("employee_id", "effective_from", "base_salary")
    )
    for employee_id, since, base in rows:
        changes.setdefault(employee_id, {})[since] = base  # la última del mismo día manda
    if not changes:
        return {}
    starts = (
        ContractRevision.objects.filter(employee_id__in=changes, effective_from__lte=month)
        .order_by("employee_id", "-effective_from", "-id")
        .distinct("employee_id")
        .values_list("employee_id", "base_salary")
    )
    opening = dict(starts)
    result = {}
    for employee_id, by_day in changes.items():
        timeline = [(month, opening[employee_id])] if employee_id in opening else []
        for since, base in sorted(by_day.items()):
            if not timeline or timeline[-1][1] != base:
                timeline.append((since, base))
        if len({base for _, base in timeline}) > 1:
            result[employee_id] = timeline
    return result


def settings_snapshot(month):
    row = applicable(month)
    values = {k: (None if row is None else getattr(row, k)) for k in SETTING_VALUES}
    return (None if row is None else row.pk), {
        k: (None if v is None else str(v)) for k, v in values.items()
    }


def sources(company, month):
    end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    since, until = incident_period(month)
    settings_id, rates = settings_snapshot(month)
    scale = applicable_scale(month)
    contracts = (
        ContractRevision.objects.filter(effective_from__lte=end, employee__void__isnull=True)
        .select_related("employee")
        .order_by("employee_id", "-id")
        .distinct("employee_id")
    )
    data = {}
    limits = {}
    for c in contracts:
        if (c.inactive_from and c.inactive_from <= month) or (
            c.contract_end and c.contract_end < month
        ):
            continue
        last_day = (
            c.inactive_from - datetime.timedelta(days=1) if c.inactive_from else c.contract_end
        )
        # Sin contrato registrado no se conoce el alta: no se prorratea el inicio.
        days = worked_days(month, c.contract_start, last_day)
        limits[c.employee_id] = (c.contract_start, last_day)
        data[c.employee_id] = dict(
            company=company.name,
            code=c.employee.code,
            name=c.name,
            position=c.position,
            contract=c.pk,
            base=str(c.base_salary),
            start=str(c.contract_start or c.effective_from),
            end=str(c.inactive_from or c.contract_end or ""),
            registered=bool(c.contract_start),
            days=days,
            period=[str(since), str(until)],
            settings=settings_id,
            rates=rates,
            **{k: "0" for k in VARIABLES},
            incidents=[],
            overtime=[],
            **({"tax_scale": scale} if scale else {}),
        )
    # Baja con primer día libre el 1 del mes siguiente: su versión aún no está vigente, pero
    # este es su último mes y su último recibo liquida las incidencias pendientes.
    next_day = end + datetime.timedelta(days=1)
    leaving = (
        ContractRevision.objects.filter(employee_id__in=list(data))
        .order_by("employee_id", "-id")
        .distinct("employee_id")
        .values_list("employee_id", "inactive_from")
    )
    for employee_id, inactive_from in leaving:
        if inactive_from == next_day:
            limits[employee_id] = (limits[employee_id][0], end)
            data[employee_id]["end"] = str(next_day)
    for employee_id, timeline in salary_segments(list(data), month, end).items():
        start, last_day = limits[employee_id]
        segments = []
        for index, (since_day, base) in enumerate(timeline):
            following = timeline[index + 1][0] if index + 1 < len(timeline) else None
            first = max(start, since_day) if start else since_day
            to = following - datetime.timedelta(days=1) if following else None
            last = min((d for d in (last_day, to) if d), default=None)
            segments.append([str(base), worked_days(month, first, last)])
        data[employee_id]["segments"] = segments
        data[employee_id]["days"] = sum(days for _, days in segments)
    # Con la cuenta en la foto, cambiarla después de revisar obliga a recalcular y volver a
    # revisar: el aviso no se puede esquivar antes de aprobar (D-281).
    for employee_id, changes in account_changes(list(data)).items():
        data[employee_id]["account"] = changes[-1][0]
    paid, carried = settled_incidents(month)
    window = late_window(month)
    approved = current().filter(status="approved")
    pending = Q(start__range=window) if window else Q(pk__in=[])
    # Hasta fin de mes: en el mes de la baja, el periodo llega al último día trabajado.
    variable = approved.filter(kind__in=VARIABLES).filter(
        Q(start__range=(since, end)) | Q(pk__in=carried, kind__in=OVERTIME) | pending
    )
    informative = approved.exclude(kind__in=VARIABLES).filter(start__lte=end, end__gte=month)
    # ``id`` es la versión aprobada de la incidencia (convención previa de ``incidents``):
    # una incidencia aprobada solo admite anulación, así que su versión vigente no cambia.
    fields = (
        "id",
        "incident_id",
        "incident__employee_id",
        "kind",
        "hours",
        "amount",
        "start",
        "end",
    )
    rows = list(variable.values(*fields)) + list(informative.values(*fields))
    for event in sorted(rows, key=lambda e: e["id"]):
        employee_id = event["incident__employee_id"]
        src = data.get(employee_id)
        if src is None or event["id"] in paid:
            continue
        kind = event["kind"]
        if kind in VARIABLES and event["start"] > until:
            last_day = limits[employee_id][1]
            if not last_day or last_day > end or event["start"] > last_day:
                continue  # sigue al próximo periodo
        src["incidents"].append([event["id"], kind, str(event["start"]), str(event["end"])])
        if kind in OVERTIME:
            src["overtime"].append(
                [event["id"], kind, str(event["start"]), str(event["hours"]), event["incident_id"]]
            )
        if kind in VARIABLES:
            src[kind] = str(Decimal(src[kind]) + (event["amount"] or event["hours"]))
    loans = (
        advances()
        .filter(first_month__lte=month, status="open")
        .order_by("pk")
        .values("id", "employee_id", "amount", "paid", "version", "installment")
    )
    for loan in loans:
        src = data.get(loan["employee_id"])
        if src is None:
            continue
        balance = loan["amount"] - loan["paid"]
        src.setdefault("loans", []).append(
            dict(
                id=loan["id"],
                version=loan["version"],
                remaining=str(balance),
                due=str(min(loan["installment"], balance)),
            )
        )
    return data


def computed(source):
    """Importes que fija el servidor a partir de la ficha y los ajustes del mes (D-234).
    Cotizaciones sobre el salario del periodo (base POR VERIFICAR con asesora). Un
    ajuste sin configurar cuenta 0 y solo se avisa (decisión del usuario)."""
    rates = source.get("rates") or {}

    def rate(key):
        value = rates.get(key)
        return Decimal(0) if value is None else Decimal(value)

    if "segments" in source:  # cambio de salario dentro del mes
        total = sum((Decimal(base) * days for base, days in source["segments"]), Decimal(0))
        salary = money(total / 30)
    else:
        salary = money(Decimal(source["base"]) * source.get("days", 30) / 30)
    return {
        "salary": str(salary),
        "day_rate": str(rate("day_overtime_rate")),
        "night_rate": str(rate("night_overtime_rate")),
        "social": str(money(salary * rate("social_rate") / 100)),
        "fund": str(money(salary * rate("fund_rate") / 100)),
        "employer": str(money(salary * rate("employer_rate") / 100)),
    }


def loan_total(source, inputs):
    chosen = set(inputs.get("loan_ids", []))
    return sum(
        (Decimal(item["due"]) for item in source.get("loans", []) if item["id"] in chosen),
        Decimal(0),
    )


def overtime_hours(source, inputs, period):
    excluded = set(inputs.get("excluded_overtime", []))
    items = source.get("overtime")
    if items is None:  # recibos anteriores a D-233
        return Decimal(source[period + "_overtime"])
    return sum(
        (
            Decimal(item[3])
            for item in items
            if item[1] == period + "_overtime" and item[0] not in excluded
        ),
        Decimal(0),
    )


def overtime(source, inputs, period):
    rate = Decimal(inputs.get(period + "_rate", "0"))
    return money(overtime_hours(source, inputs, period) * rate)


def taxable_income(source, inputs):
    """Ingresos del mes sujetos a impuesto: todo el bruto menos los importes exentos."""
    return (
        Decimal(inputs.get("salary", "0"))
        + overtime(source, inputs, "day")
        + overtime(source, inputs, "night")
        + Decimal(source["bonus"])
        + Decimal(inputs.get("extra", "0"))
    )


def proposed_tax(source, inputs):
    """Impuesto calculado con la tabla guardada en el recibo, o None si no la lleva. A la base
    se le restan las ausencias, que no se cobran, y las cuotas del trabajador (art. 129).
    Los descuentos por deudas o préstamos no la reducen."""
    scale = source.get("tax_scale")
    if not scale:
        return None
    unearned = sum(Decimal(inputs.get(k, "0")) for k in ("absence_cost", "social", "fund"))
    base = max(Decimal(0), taxable_income(source, inputs) - unearned)
    return money(monthly_tax(base, scale["brackets"]))


def settle_tax(source, inputs, typed):
    """Fija ``tax`` en ``inputs``: el importe escrito a mano (``typed``) o, sin él, el
    calculado. ``tax_manual`` marca solo una corrección distinta de lo calculado (D-311)."""
    inputs.pop("tax_manual", None)
    proposed = proposed_tax(source, inputs)
    if typed is not None:
        inputs["tax"] = typed
        if proposed is not None and Decimal(typed) != proposed:
            inputs["tax_manual"] = True
    elif proposed is not None:
        inputs["tax"] = str(proposed)


def typed_tax(row):
    """Impuesto escrito a mano en ``row``, que se conserva al recalcular, o None. Un recibo
    calculado antes de D-311 no lleva tabla: su importe, si no es 0, lo escribió alguien."""
    if row is None or "tax" not in row.inputs:
        return None
    if "tax_scale" in row.source:
        return row.inputs["tax"] if row.inputs.get("tax_manual") else None
    return row.inputs["tax"] if Decimal(row.inputs["tax"]) else None


def totals(source, inputs):
    def value(name):
        return Decimal(inputs.get(name, "0"))

    gross = taxable_income(source, inputs) + value("exempt")
    deductions = (
        Decimal(source["deduction"])
        + loan_total(source, inputs)
        + sum(value(k) for k in ("absence_cost", "social", "fund", "tax", "other"))
    )
    return dict(gross=gross, deductions=deductions, net=gross - deductions)


def writable(user, month):
    require_payroll(user)
    company = Company.objects.select_for_update(no_key=True).get(pk=require_current_company_id())
    require_payroll(user)
    if company.base_currency != "XAF":
        raise serializers.ValidationError("Esta versión solo admite XAF.")
    if PayrollApproval.objects.filter(month=month).exists():
        raise serializers.ValidationError("El mes ya está aprobado.")
    return company


def conflict(current_version):
    raise ConflictError(
        "Los datos han cambiado. Actualiza el mes y revisa los cambios.",
        code="version_conflict",
        field="version",
        extra={"current_version": current_version},
    )


@transaction.atomic
def generate(user, month):
    company = writable(user, month)
    old = {row.employee_id: row for row in latest(month)}
    changes = []
    for employee_id, source in sources(company, month).items():
        before = old.pop(employee_id, None)
        if before and source == before.source:
            continue
        # Se conservan los importes manuales, la forma de pago y las cuotas elegidas; los
        # importes calculados se rehacen (D-234).
        kept_keys = {*MANUAL, "method", "loan_ids"}
        inputs = {
            **{k: v for k, v in (before.inputs if before else {}).items() if k in kept_keys},
            **computed(source),
        }
        offered = {item[0] for item in source["overtime"]}
        previous_excluded = (before.inputs if before else {}).get("excluded_overtime", [])
        kept = [i for i in previous_excluded if i in offered]
        if kept:
            inputs["excluded_overtime"] = kept
        # Una incidencia nueva no debe reactivar una cuota aplazada en esta nómina.
        previous = {item["id"] for item in before.source.get("loans", [])} if before else set()
        deferred = previous - set(inputs.pop("loan_ids", []))
        if source.get("loans"):
            inputs["loan_ids"] = [
                item["id"] for item in source["loans"] if item["id"] not in deferred
            ]
        # Al final: depende de las horas extra que siguen excluidas.
        settle_tax(source, inputs, typed_tax(before))
        changes.append(
            Payslip(
                company=company,
                month=month,
                employee_id=employee_id,
                source=source,
                inputs=inputs,
                created_by=user,
                **totals(source, inputs),
            )
        )
    for employee_id in old:
        changes.append(
            Payslip(
                company=company,
                month=month,
                employee_id=employee_id,
                source={},
                gross=0,
                deductions=0,
                net=0,
                created_by=user,
            )
        )
    if changes:
        Payslip.objects.bulk_create(changes, batch_size=250)
        audit.record(
            user=user,
            obj=company,
            action=AuditAction.CREATE,
            changes={"payroll_month": str(month), "recalculated": len(changes)},
        )
    return len(changes)


@transaction.atomic
def review(user, pk, inputs):
    require_payroll(user)
    row = get_object_or_404(Payslip.objects.all(), pk=pk)
    writable(user, row.month)
    if not latest(row.month).filter(pk=pk).exists():
        conflict(version(row.month))
    offered = {item["id"] for item in row.source.get("loans", [])}
    selected = inputs.get("loan_ids", [])
    if (
        (offered and "loan_ids" not in inputs)
        or len(set(selected)) != len(selected)
        or not set(selected) <= offered
    ):
        raise serializers.ValidationError("Revisa las cuotas de los préstamos.")
    excluded = inputs.get("excluded_overtime", [])
    offered_overtime = {item[0] for item in row.source.get("overtime", [])}
    if len(set(excluded)) != len(excluded) or not set(excluded) <= offered_overtime:
        raise serializers.ValidationError("Revisa las horas extra excluidas.")
    if not excluded:
        inputs.pop("excluded_overtime", None)
    # Salario, tarifas y cotizaciones los fija el servidor (D-234), nunca la revisión.
    inputs = {**inputs, **{k: row.inputs.get(k, "0") for k in COMPUTED}}
    # Sin ``tax`` en la petición se usa el calculado; con él, manda lo escrito (D-311).
    settle_tax(row.source, inputs, inputs.get("tax"))
    if "tax" not in inputs:
        raise serializers.ValidationError({"tax": ["Indica el impuesto."]})
    values = totals(row.source, inputs)
    if values["net"] < 0:
        raise serializers.ValidationError("El neto no puede ser negativo.")
    new = Payslip.objects.create(
        employee_id=row.employee_id,
        month=row.month,
        created_by=user,
        inputs=inputs,
        source=row.source,
        reviewed=True,
        **values,
    )
    # Valor anterior y nuevo de lo revisado y de los totales (D-249).
    before = {**row.inputs, **{k: getattr(row, k) for k in values}}
    changes = audit.diff(before, {**inputs, **values})
    for key in set(row.inputs) - set(inputs):
        changes[key] = [audit.value(row.inputs[key]), None]
    audit.record(
        user=user,
        obj=new,
        action=AuditAction.CREATE,
        changes={
            **changes,
            "previous": row.pk,
            "code": row.source.get("code"),
            "month": str(row.month),
        },
    )
    return new


@transaction.atomic
def approve(user, month, expected, code) -> dict | None:
    """Aprueba el mes con el código de la verificación en dos pasos (D-299). Se comprueba al
    final, para no gastarlo si hay otro problema. Un código erróneo no aprueba nada y su
    error se devuelve, no se lanza: así el fallo queda contado (``two_factor.require_code``)."""
    company = writable(user, month)
    member = require_company_role(user, (Role.ADMIN,))
    v = version(month)
    if expected != v:
        conflict(v)
    rows = list(latest(month))
    if not rows or not all(r.reviewed for r in rows):
        raise serializers.ValidationError("Revisa todas las nóminas antes de aprobar.")
    if {r.employee_id: r.source for r in rows} != sources(company, month):
        conflict(v)
    if any(r.created_by_id == user.pk for r in rows):
        # Quien prepara no aprueba, sin excepciones (D-252).
        raise DomainError(
            "Has revisado nóminas de este mes. Debe aprobarlo otro administrador.",
            code="self_approval",
        )
    _, error = two_factor.require_code(member, code, user=user)
    if error is not None:
        return error
    approval = PayrollApproval.objects.create(month=month, created_by=user, version=v)
    today = timezone.localdate()
    movements = []
    for row in rows:
        chosen = set(row.inputs.get("loan_ids", []))
        for item in row.source.get("loans", []):
            if item["id"] in chosen:
                movements.append(
                    AdvanceMovement(
                        company=company,
                        advance_id=item["id"],
                        kind="payroll",
                        payslip=row,
                        date=today,
                        amount=Decimal(item["due"]),
                        created_by=user,
                    )
                )
    if movements:
        AdvanceMovement.objects.bulk_create(movements, batch_size=250)
    audit.record(
        user=user,
        obj=approval,
        action=AuditAction.CREATE,
        changes={"month": str(month), "count": len(rows), "loan_installments": len(movements)},
    )
    return None


def summary(rows):
    stats = rows.aggregate(
        gross=Sum("gross", default=0),
        deductions=Sum("deductions", default=0),
        net=Sum("net", default=0),
    )
    return {k: str(v) for k, v in stats.items()}
