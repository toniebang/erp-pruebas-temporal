"""Avisos para quien revisa un recibo (D-252): qué dato cambió desde la última nómina
aprobada y quién lo cambió. Solo informan; no bloquean la revisión ni la aprobación."""

from .models import ContractRevision, PayrollApproval, PayrollSettings, Payslip
from .profiles import account_changes, usual_methods
from .rates import VALUES as SETTING_VALUES


def _change(field, before, after, author, at):
    return dict(field=field, before=before, after=after, author=author, at=at)


def _baselines(month, employees):
    """Foto de datos del último mes aprobado anterior, por empleado."""
    from .monthly import latest

    approval = PayrollApproval.objects.filter(month__lt=month).order_by("-month").first()
    if approval is None:
        return {}
    rows = latest(approval.month).filter(employee_id__in=employees)
    return dict(rows.values_list("employee_id", "source"))


def _salary_changes(slips, baselines):
    """Cambios de salario entre la versión de la ficha del último recibo aprobado (o el alta)
    y la usada en este recibo. Incluye los que se deshicieron entre medias."""
    revisions = {}
    rows = (
        ContractRevision.objects.filter(employee_id__in=[s.employee_id for s in slips])
        .order_by("id")
        .values_list("employee_id", "id", "base_salary", "created_by__email", "created_at")
    )
    for employee_id, *revision in rows:
        revisions.setdefault(employee_id, []).append(revision)
    result = {}
    for slip in slips:
        since = baselines.get(slip.employee_id, {}).get("contract", 0)
        history = revisions.get(slip.employee_id, [])
        result[slip.pk] = [
            _change("salary", str(old[1]), str(new[1]), new[2], new[3])
            for old, new in zip(history, history[1:], strict=False)
            if since < new[0] <= slip.source.get("contract", 0) and old[1] != new[1]
        ]
    return result


def _rate_changes(slip, baseline, settings):
    before, after = baseline.get("rates"), slip.source.get("rates")
    row = settings.get(slip.source.get("settings"))
    if before is None or after is None or row is None:
        return []
    return [
        _change(key, before.get(key), after.get(key), row.author, row.created_at)
        for key in SETTING_VALUES
        if before.get(key) != after.get(key)
    ]


def _account_notices(baseline, history):
    """Cambios de cuenta desde ``baseline`` (D-281): la foto del último recibo aprobado o, en
    un mes ya aprobado, la del propio recibo. Incluye los posteriores al cálculo. La primera
    cuenta solo se avisa a quien ya cobró una nómina: a los demás no les sustituye ninguna."""
    since = (baseline or {}).get("account", 0)
    return [
        _change("account", before, after, author, at)
        for pk, before, after, author, at in history
        if pk > since and (before or baseline)
    ]


def _has_manual_amounts(slip):
    """Algún importe manual distinto de cero, o el impuesto corregido a mano (D-311), aunque
    se haya dejado en cero."""
    from .monthly import MANUAL, typed_tax

    return typed_tax(slip) is not None or any(
        slip.inputs.get(k, "0") not in ("0", "") for k in MANUAL
    )


def _manual_authors(month, slips):
    """Última revisión guardada de los recibos con importes manuales."""
    employees = [s.employee_id for s in slips if _has_manual_amounts(s)]
    rows = (
        Payslip.objects.filter(month=month, employee_id__in=employees, reviewed=True)
        .order_by("employee_id", "-id")
        .distinct("employee_id")
        .values_list("employee_id", "created_by__email", "created_at")
    )
    return {employee_id: dict(author=author, at=at) for employee_id, author, at in rows}


def attach(month, slips):
    """Añade ``changes``, ``manual_by`` y ``usual_method`` a los recibos de una página de un mes
    sin aprobar, sin consultas por fila."""
    employees = [s.employee_id for s in slips]
    baselines = _baselines(month, employees)
    salaries = _salary_changes(slips, baselines)
    accounts = account_changes(employees)
    methods = usual_methods(employees)
    manual = _manual_authors(month, slips)
    settings = PayrollSettings.objects.in_bulk(
        {s.source["settings"] for s in slips if s.source.get("settings")}
    )
    for slip in slips:
        baseline = baselines.get(slip.employee_id, {})
        slip.changes = (
            salaries[slip.pk]
            + _account_notices(baseline, accounts.get(slip.employee_id, []))
            + _rate_changes(slip, baseline, settings)
        )
        slip.usual_method = methods.get(slip.employee_id, "")
        slip.manual_by = manual.get(slip.employee_id)
    return slips


def attach_approved(slips):
    """En un mes aprobado solo importa, a quien paga, si la cuenta cambió después."""
    pending = [s for s in slips if s.net > s.paid]
    accounts = account_changes([s.employee_id for s in pending])
    for slip in pending:
        slip.changes = _account_notices(slip.source, accounts.get(slip.employee_id, []))
    return slips
