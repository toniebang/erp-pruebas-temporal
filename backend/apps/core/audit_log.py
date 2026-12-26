"""Consulta de la auditoría de la empresa (pantalla «Auditoría», D-269).

``GET /api/audit-log/`` (``views.AuditLogListView``, solo administradores): todos los
registros de la empresa activa, del más reciente al más antiguo, con filtros por área,
persona, fechas (días de Africa/Malabo) y texto (``search``: autor o referencia).
``GET /api/audit-log/people/``: quiénes tienen
algún registro, para el filtro de personas.

``changes`` se entrega tal como se guardó, salvo los datos del servidor de OhadaERP
(``HIDDEN_KEYS``). Como guarda ids, cada registro lleva además:
- ``reference``: el documento, la persona o el mes de que trata, en texto;
- ``names``: el nombre de cada id que aparece en ``changes`` (``{campo: {id: nombre}}``).
Se buscan de una vez para toda la página, siempre dentro de la empresa.

Autor de un registro: el email, solo si sigue siendo miembro ACTIVO (como la actividad
reciente, B2); el nombre, solo si tiene o tuvo acceso a la empresa, y el que tenía al dejarla
(``MemberNames``). Un email que forma parte
del propio cambio (una invitación, un cambio de correo) sí se ve: es lo que se audita.
"""

import datetime
from collections import defaultdict

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.utils import timezone
from rest_framework import serializers

from .fields import (
    MAX_ID,
    QueryBooleanField,
    StrictCharField,
    StrictDateField,
    StrictIntegerField,
    StrictQueryParamsMixin,
)
from .member_names import MemberNames
from .models import AuditAction, AuditLog, Membership, User
from .tenancy import require_current_company_id
from .text import no_control_chars

# Tipo de objeto de la auditoría -> (área del filtro, clave para la interfaz).
OBJECTS = {
    "core.User": ("users", "user"),
    "core.Membership": ("users", "membership"),
    "core.Invitation": ("users", "invitation"),
    "core.Company": ("company", "company"),
    "invoicing.CompanyFiscalProfile": ("company", "fiscal_profile"),
    "accounting.Account": ("accounting", "account"),
    "accounting.Journal": ("accounting", "journal"),
    "accounting.JournalEntry": ("accounting", "journal_entry"),
    "accounting.FiscalYear": ("accounting", "fiscal_year"),
    "accounting.AccountingPeriod": ("accounting", "period"),
    "accounting.StatementNote": ("accounting", "statement_note"),
    "parties.Party": ("parties", "party"),
    "invoicing.Invoice": ("sales", "sales_invoice"),
    "invoicing.InvoicingSettings": ("sales", "sales_settings"),
    "invoicing.PurchaseInvoice": ("purchases", "purchase_invoice"),
    "invoicing.PurchaseInvoiceAttachment": ("purchases", "purchase_attachment"),
    "invoicing.PurchasingSettings": ("purchases", "purchase_settings"),
    "payroll.Employee": ("payroll", "employee"),
    "payroll.ContractRevision": ("payroll", "employee"),
    "payroll.EmployeeProfile": ("payroll", "employee_profile"),
    "payroll.EmployeeDocument": ("payroll", "employee_document"),
    "payroll.Incident": ("payroll", "incident"),
    "payroll.VacationMovement": ("payroll", "vacation"),
    "payroll.Advance": ("payroll", "advance"),
    "payroll.AdvanceMovement": ("payroll", "advance_movement"),
    "payroll.Payslip": ("payroll", "payslip"),
    "payroll.PayrollApproval": ("payroll", "payroll_approval"),
    "payroll.SalaryPayment": ("payroll", "salary_payment"),
    "payroll.SalaryPaymentReversal": ("payroll", "salary_reversal"),
    "payroll.PayrollSettings": ("payroll", "payroll_settings"),
}
# Cuentas del servidor y de la base de datos: internas de OhadaERP.
HIDDEN_KEYS = frozenset({"os_user", "db_role"})
AREAS = tuple(dict.fromkeys(area for area, _ in OBJECTS.values()))

# El cálculo de un mes de nómina se anota sobre la empresa: se reconoce por su clave.
_PAYROLL_MONTH = Q(object_type="core.Company", changes__has_key="payroll_month")

# La carga del plan de cuentas, también: es un cambio de contabilidad, no de la empresa.
_CHART = Q(object_type="core.Company", action=AuditAction.LOAD_TEMPLATE)
_COMPANY_EXCEPTIONS = {"payroll": _PAYROLL_MONTH, "accounting": _CHART}


def _area_filter(area: str) -> Q:
    condition = Q(object_type__in=[label for label, (a, _) in OBJECTS.items() if a == area])
    if area == "company":
        return condition & ~_PAYROLL_MONTH & ~_CHART
    return condition | _COMPANY_EXCEPTIONS[area] if area in _COMPANY_EXCEPTIONS else condition


def describe(row: AuditLog) -> tuple[str, str]:
    """(área, clave) de un registro. Un tipo sin catalogar no se esconde: sale como otro."""
    if row.object_type == "core.Company" and "payroll_month" in row.changes:
        return "payroll", "payroll_month"
    if row.object_type == "core.Company" and row.action == AuditAction.LOAD_TEMPLATE:
        return "accounting", "chart"
    # Los pagos de un mes se anotan juntos sobre su aprobación.
    if row.object_type == "payroll.PayrollApproval" and "salary_payments" in row.changes:
        return "payroll", "salary_payment"
    return OBJECTS.get(row.object_type, ("other", "other"))


class AuditLogQuery(StrictQueryParamsMixin, serializers.Serializer):
    area = serializers.ChoiceField(choices=AREAS, required=False)
    user = StrictIntegerField(min_value=1, max_value=MAX_ID, required=False)
    system = QueryBooleanField(required=False)  # cambios sin persona de la empresa
    date_from = StrictDateField(required=False)
    date_to = StrictDateField(required=False)
    search = StrictCharField(required=False, max_length=200, validators=[no_control_chars])
    page = StrictIntegerField(min_value=1, required=False)

    def validate(self, attrs):
        start, end = attrs.get("date_from"), attrs.get("date_to")
        if start and end and start > end:
            raise serializers.ValidationError("date_from no puede ser posterior a date_to.")
        if "user" in attrs and "system" in attrs:
            raise serializers.ValidationError("Usa user o system, no los dos.")
        return attrs


def _midnight(day: datetime.date, plus: int = 0) -> datetime.datetime:
    # Fuera de este margen no hay registros y el cambio de zona horaria se desbordaría.
    day = min(max(day, datetime.date(2000, 1, 1)), datetime.date(9000, 1, 1))
    day += datetime.timedelta(days=plus)
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time.min))


# Tipo -> campos por los que se busca: los que forman su ``reference``.
SEARCH_FIELDS = {
    "core.Invitation": ("email",),
    "accounting.Account": ("code", "name"),
    "accounting.Journal": ("code", "name"),
    "parties.Party": ("code", "name"),
    "invoicing.Invoice": ("number",),
    "invoicing.PurchaseInvoice": ("number", "supplier_invoice_number"),
    "invoicing.PurchaseInvoiceAttachment": ("filename",),
    "payroll.Employee": ("code",),
    "payroll.ContractRevision": ("employee__code", "name"),
    "payroll.EmployeeProfile": ("employee__code",),
    "payroll.EmployeeDocument": ("employee__code", "filename"),
    "payroll.Incident": ("employee__code",),
    "payroll.VacationMovement": ("employee__code",),
    "payroll.Advance": ("employee__code",),
    "payroll.AdvanceMovement": ("advance__employee__code",),
    "payroll.Payslip": ("employee__code",),
    "payroll.SalaryPayment": ("payslip__employee__code",),
    "payroll.SalaryPaymentReversal": ("payment__payslip__employee__code",),
}


def _pks(queryset, field="pk"):
    return queryset.order_by().annotate(_text=Cast(field, CharField())).values("_text")


def _search_filter(term: str) -> Q:
    """Registros cuyo autor o cuya referencia contienen el texto. Solo busca en lo que la
    lista enseña: objetos de la empresa y nombres de quienes tienen o tuvieron acceso."""
    company_id = require_current_company_id()
    former = MemberNames(company_id).former
    known = [pk for pk, name in former.items() if term.casefold() in name.casefold()]
    members = Membership.objects.filter(company_id=company_id).filter(
        Q(user__full_name__icontains=term) & ~Q(user_id__in=former.keys()) | Q(user_id__in=known)
    )
    condition = (
        Q(user_id__in=members.values("user_id"))
        | Q(object_type="core.Membership", object_id__in=_pks(members))
        | Q(object_type="core.User", object_id__in=_pks(members, "user_id"))
    )
    # El número de un asiento no es una columna: se compone (reports.search_entries).
    from apps.accounting.reports import search_entries

    entries = search_entries(apps.get_model("accounting.JournalEntry").objects.all(), term)
    condition |= Q(object_type="accounting.JournalEntry", object_id__in=_pks(entries))
    for label, fields in SEARCH_FIELDS.items():
        found = Q()
        for field in fields:
            found |= Q(**{f"{field}__icontains": term})
        objects = apps.get_model(label).objects.filter(found)
        condition |= Q(object_type=label, object_id__in=_pks(objects))
    if term.isascii() and term.isdigit():
        # Cuentas creadas (o recolocadas) de una vez con el plan oficial: código exacto.
        condition |= _CHART & (
            Q(changes__codes__contains=[term]) | Q(changes__adopted_children__has_key=term)
        )
    return condition


def filtered(
    *, area=None, user=None, system=None, date_from=None, date_to=None, search=None, page=None
):
    rows = AuditLog.objects.select_related("user")
    if search:
        rows = rows.filter(_search_filter(search))
    if area:
        rows = rows.filter(_area_filter(area))
    if user is not None:
        rows = rows.filter(user_id=user)
    if system is not None:
        rows = rows.filter(user__isnull=system)
    if date_from:
        rows = rows.filter(created_at__gte=_midnight(date_from))
    if date_to:
        rows = rows.filter(created_at__lt=_midnight(date_to, plus=1))
    return rows


def limit_query_time() -> None:
    """Como los informes: si la consulta tarda demasiado, 503 (api_exception_handler)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('statement_timeout', %s, true)",
            [settings.REPORT_STATEMENT_TIMEOUT],
        )


# ---------------------------------------------------------------------------- nombres


def _join(*parts) -> str:
    return " · ".join(str(part) for part in parts if part)


def _by_code(obj) -> str:
    return _join(obj.code, obj.name)


def _employee(obj) -> str:
    return obj.employee.code


def _month(obj) -> str:
    return obj.month.isoformat()[:7]


# Tipo -> (relaciones que se cargan, texto). Los que faltan usan ``_from_changes``.
REFERENCES = {
    "core.Invitation": ((), lambda o: o.email),
    "accounting.Account": ((), _by_code),
    "accounting.Journal": ((), _by_code),
    "accounting.JournalEntry": (("journal",), lambda o: o.number),
    "accounting.FiscalYear": ((), lambda o: f"{o.start_date}/{o.end_date}"),
    "accounting.AccountingPeriod": ((), lambda o: o.start_date.isoformat()[:7]),
    "parties.Party": ((), _by_code),
    "invoicing.Invoice": ((), lambda o: o.number),
    "invoicing.PurchaseInvoice": ((), lambda o: o.number or o.supplier_invoice_number),
    "invoicing.PurchaseInvoiceAttachment": ((), lambda o: o.filename),
    "payroll.Employee": ((), lambda o: o.code),
    "payroll.ContractRevision": (("employee",), lambda o: _join(o.employee.code, o.name)),
    "payroll.EmployeeProfile": (("employee",), _employee),
    "payroll.EmployeeDocument": (("employee",), lambda o: _join(o.employee.code, o.filename)),
    "payroll.Incident": (("employee",), _employee),
    "payroll.VacationMovement": (("employee",), _employee),
    "payroll.Advance": (("employee",), _employee),
    "payroll.AdvanceMovement": (("advance__employee",), lambda o: o.advance.employee.code),
    "payroll.Payslip": (("employee",), lambda o: _join(o.employee.code, _month(o))),
    "payroll.PayrollApproval": ((), _month),
    "payroll.SalaryPayment": (
        ("payslip__employee",),
        lambda o: _join(o.payslip.employee.code, _month(o.payslip)),
    ),
    "payroll.SalaryPaymentReversal": (
        ("payment__payslip__employee",),
        lambda o: _join(o.payment.payslip.employee.code, _month(o.payment.payslip)),
    ),
    "payroll.PayrollSettings": ((), lambda o: o.effective_from.isoformat()[:7]),
}
# Campos de ``changes`` con ids -> de qué son.
ID_FIELDS = {
    "user": "core.User",
    "accepted_by": "core.User",
    "customer": "parties.Party",
    "supplier": "parties.Party",
    "employee_id": "payroll.Employee",
}


def _ids(value) -> list[int]:
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, int) and not isinstance(v, bool)]


def _from_changes(changes: dict) -> str:
    """El objeto ya no existe (un borrador borrado) o no tiene texto propio."""
    for key in ("number", "code", "name", "email", "payroll_month", "month"):
        value = changes.get(key)
        if isinstance(value, str) and value:
            return value[:7] if key.endswith("month") else value
    return ""


class PageNames:
    """Textos de los objetos y de los ids de una página: una consulta por tipo."""

    def __init__(self, rows: list[AuditLog], company_id: int):
        wanted: dict[str, set[int]] = defaultdict(set)
        memberships = set()
        for row in rows:
            if row.object_type == "core.Membership" and row.object_id.isdigit():
                memberships.add(int(row.object_id))
            elif row.object_id.isdigit():
                wanted[row.object_type].add(int(row.object_id))
            for field, label in ID_FIELDS.items():
                wanted[label].update(_ids(row.changes.get(field)))
        # Solo personas con acceso, actual o pasado, a esta empresa.
        user_ids = wanted.pop("core.User", set()) | {r.user_id for r in rows if r.user_id}
        members = Membership.objects.filter(company_id=company_id).filter(
            Q(pk__in=memberships) | Q(user_id__in=user_ids)
        )
        self.known = MemberNames(company_id)
        self.people, self.member_users = {}, {}
        for member in members.select_related("user"):
            self.member_users[member.pk] = member.user_id
            user = member.user
            self.people[user.pk] = self.known.of(user) or self.known.email(user) or ""
        self.texts = {
            label: {
                obj.pk: REFERENCES[label][1](obj)
                for obj in apps.get_model(label)
                .objects.filter(pk__in=ids)
                .select_related(*REFERENCES[label][0])
            }
            for label, ids in wanted.items()
            if ids and label in REFERENCES
        }

    def text(self, label: str, pk: int) -> str:
        if label == "core.User":
            return self.people.get(pk, "")
        return self.texts.get(label, {}).get(pk) or ""

    def reference(self, row: AuditLog) -> str:
        pk = int(row.object_id) if row.object_id.isdigit() else 0
        if row.object_type == "core.Membership":
            return self.people.get(self.member_users.get(pk), "")
        if row.object_type == "core.User":
            return self.people.get(pk, "")
        return self.text(row.object_type, pk) or _from_changes(row.changes)

    def names(self, row: AuditLog) -> dict[str, dict[str, str]]:
        out = {}
        for field, label in ID_FIELDS.items():
            found = {str(pk): self.text(label, pk) for pk in _ids(row.changes.get(field))}
            if found := {pk: name for pk, name in found.items() if name}:
                out[field] = found
        return out


def serialize(rows: list[AuditLog], company_id: int) -> list[dict]:
    names = PageNames(rows, company_id)
    date_time = serializers.DateTimeField()
    out = []
    for row in rows:
        area, kind = describe(row)
        out.append(
            {
                "id": row.pk,
                "action": row.action,
                "area": area,
                "kind": kind,
                "object_type": row.object_type,
                "object_id": row.object_id,
                "reference": names.reference(row),
                "changes": {k: v for k, v in row.changes.items() if k not in HIDDEN_KEYS},
                "names": names.names(row),
                "user": person(row.user, names.known, member=row.user_id in names.people),
                "created_at": date_time.to_representation(row.created_at),
            }
        )
    return out


def person(user: User | None, known: MemberNames, *, member: bool) -> dict | None:
    if user is None:
        return None
    return {
        "id": user.pk,
        "full_name": known.of(user) if member else "",
        "email": known.email(user),
    }


def people(company_id: int) -> list[dict]:
    """Quién tiene algún registro en la empresa activa, también antiguos miembros."""
    known = MemberNames(company_id)
    members = set(
        Membership.objects.filter(company_id=company_id).values_list("user_id", flat=True)
    )
    authors = AuditLog.objects.filter(user__isnull=False).order_by().values("user_id")
    users = User.objects.filter(pk__in=authors.distinct()).order_by("full_name", "email")
    return [person(user, known, member=user.pk in members) for user in users]
