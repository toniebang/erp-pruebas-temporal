"""Consulta de la auditoría: filtros, nombres y aislamiento (D-269)."""

import datetime

import pytest
from django.apps import apps
from django.db import connection
from django.utils import timezone

from apps.core.audit_log import AREAS, OBJECTS, REFERENCES, SEARCH_FIELDS
from apps.core.models import AuditAction, AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.parties.models import Party

from .conftest import company_host

pytestmark = pytest.mark.django_db
URL = "/api/audit-log/"


@pytest.fixture
def get(admin_a, company_a, client_for):
    client = client_for(admin_a)

    def _get(url=URL, **params):
        return client.get(url, params, HTTP_HOST=company_host(company_a))

    return _get


@pytest.fixture
def log(company_a):
    """Crea un registro; ``at`` fija la fecha (la tabla no admite cambios después)."""

    def _log(object_type="core.Company", *, company=company_a, at=None, **values):
        with company_context(company):
            row = AuditLog(
                object_type=object_type, object_id=str(values.pop("object_id", 1)), **values
            )
            row.action = row.action or "update"
            if at is not None:
                field = AuditLog._meta.get_field("created_at")
                field.auto_now_add = False
                row.created_at = at
                try:
                    row.save()
                finally:
                    field.auto_now_add = True
            else:
                row.save()
            return row

    return _log


def _party(code, name, user):
    return Party.objects.create(
        code=code, name=name, kind="company", is_customer=True, created_by=user
    )


def _rows(response):
    assert response.status_code == 200, response.json()
    return response.json()["results"]


def _ids(response):
    return {row["id"] for row in _rows(response)}


def test_every_audited_model_has_an_area():
    labels = {
        model._meta.label
        for app in ("accounting", "parties", "invoicing", "payroll")
        for model in apps.get_app_config(app).get_models()
    }
    internal = {
        "accounting.Sequence",
        "accounting.JournalEntryLine",
        "accounting.PeriodStatusChange",
        "invoicing.InvoiceSequence",
        "invoicing.InvoiceLine",
        "invoicing.PurchaseInvoiceSequence",
        "invoicing.PurchaseInvoiceLine",
        "payroll.IncidentRevision",
        "payroll.EmployeeVoid",
    }
    # Un modelo nuevo: añadirlo a OBJECTS (y a los textos de la pantalla) o aquí.
    assert labels - internal == {label for label in OBJECTS if not label.startswith("core.")}


@pytest.mark.parametrize("area", AREAS)
def test_filter_by_area(get, log, area):
    rows = {label: log(label, object_id=999_999).pk for label in OBJECTS if label != "core.Company"}
    company = log("core.Company").pk
    month = log("core.Company", changes={"payroll_month": "2026-12-01"}).pk
    expected = {pk for label, pk in rows.items() if OBJECTS[label][0] == area}
    expected |= {"company": {company}, "payroll": {month}}.get(area, set())
    found = _rows(get(area=area))
    assert {row["area"] for row in found} == {area}
    ours = {*rows.values(), company, month}
    assert {row["id"] for row in found} & ours == expected


def test_payroll_records_get_their_own_kind(get, log):
    month = log("core.Company", changes={"payroll_month": "2026-12-01", "recalculated": 3})
    paid = log("payroll.PayrollApproval", changes={"salary_payments": [1], "month": "2026-12-01"})
    rows = {row["id"]: row for row in _rows(get(area="payroll"))}
    assert rows[month.pk]["kind"] == "payroll_month" and rows[month.pk]["reference"] == "2026-12"
    assert rows[paid.pk]["kind"] == "salary_payment"


def test_an_unknown_type_is_shown_and_not_hidden(get, log):
    row = log("test.Nuevo")
    found = next(r for r in _rows(get()) if r["id"] == row.pk)
    assert (found["area"], found["kind"]) == ("other", "other")


def test_filter_by_person_and_by_system(get, log, admin_a, second_admin_a):
    mine, other, system = log(user=admin_a), log(user=second_admin_a), log(user=None)
    assert _ids(get(user=admin_a.pk)) == {mine.pk}
    assert _ids(get(user=second_admin_a.pk)) == {other.pk}
    by_system = _ids(get(system="true"))
    assert system.pk in by_system and not by_system & {mine.pk, other.pk}
    assert _ids(get(system="false")) == {mine.pk, other.pk}


def test_dates_are_days_of_malabo(get, log):
    """Malabo va una hora por delante de UTC: las 23:30 UTC ya son del día siguiente."""
    late = log(at=datetime.datetime(2025, 3, 9, 23, 30, tzinfo=datetime.UTC))
    before = log(at=datetime.datetime(2025, 3, 9, 22, 59, 59, tzinfo=datetime.UTC))
    end = log(at=datetime.datetime(2025, 3, 10, 22, 59, 59, tzinfo=datetime.UTC))
    after = log(at=datetime.datetime(2025, 3, 10, 23, 0, tzinfo=datetime.UTC))
    assert _ids(get(date_from="2025-03-10", date_to="2025-03-10")) == {late.pk, end.pk}
    assert _ids(get(date_to="2025-03-09")) == {before.pk}
    assert after.pk in _ids(get(date_from="2025-03-11"))
    assert before.pk not in _ids(get(date_from="2025-03-10"))


def test_extreme_dates_do_not_break(get):
    assert _rows(get(date_from="0001-01-01", date_to="9999-12-31"))
    assert _rows(get(date_to="0001-01-01")) == []
    assert _rows(get(date_from="9999-12-31")) == []


@pytest.mark.parametrize(
    "params",
    [
        {"area": "otra"},
        {"user": "x"},
        {"user": "0"},
        {"user": "1", "system": "true"},
        {"system": "1"},
        {"date_from": "10/03/2025"},
        {"date_from": "2025-03-11", "date_to": "2025-03-10"},
        {"buscar": "a"},
        {"page": "0"},
    ],
)
def test_invalid_filters_are_refused(get, params):
    assert get(**params).status_code == 400


def test_references_and_names_replace_the_ids(get, log, make_user, company_a):
    user = make_user("bea@example.com", full_name="Bea Obiang")
    member = Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    with company_context(company_a):
        party = _party("CLI9", "Bahía", user)
    row = log("core.Membership", object_id=member.pk, changes={"role": ["a", "b"], "user": user.pk})
    draft = log("invoicing.Invoice", object_id=9_999, changes={"customer": [None, party.pk]})
    issued = log("invoicing.Invoice", changes={"number": "F-1", "customer": {"id": party.pk}})
    third = log("parties.Party", object_id=party.pk)
    rows = {r["id"]: r for r in _rows(get())}
    assert rows[row.pk]["reference"] == "Bea Obiang"
    assert rows[row.pk]["names"] == {"user": {str(user.pk): "Bea Obiang"}}
    assert rows[draft.pk]["names"] == {"customer": {str(party.pk): "CLI9 · Bahía"}}
    assert rows[draft.pk]["reference"] == ""
    assert rows[issued.pk]["reference"] == "F-1" and rows[issued.pk]["names"] == {}
    assert rows[third.pk]["reference"] == "CLI9 · Bahía"


def test_names_of_other_companies_never_appear(get, log, admin_b, company_b):
    with company_context(company_b):
        party = _party("SEC", "Ajeno", admin_b)
    log("parties.Party", object_id=party.pk, changes={"customer": party.pk, "user": admin_b.pk})
    log("core.User", object_id=admin_b.pk)
    foreign = Membership.objects.get(user=admin_b, company=company_b)
    log("core.Membership", object_id=foreign.pk)
    hidden = log("core.Company", company=company_b, user=admin_b)
    body = get().content.decode()
    assert "Ajeno" not in body and "SEC" not in body and admin_b.email not in body
    assert hidden.pk not in _ids(get())
    assert _rows(get(user=admin_b.pk)) == []


def test_a_former_member_keeps_the_name_but_not_the_email(get, log, make_user, company_a):
    user = make_user("ido@example.com", full_name="Ido Mba")
    member = Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    row = log(user=user)
    assert _rows(get(user=user.pk))[0]["user"]["email"] == "ido@example.com"
    Membership.objects.filter(pk=member.pk).update(is_active=False)
    expected = {"id": user.pk, "full_name": "Ido Mba", "email": None}
    assert next(r for r in _rows(get()) if r["id"] == row.pk)["user"] == expected
    assert expected in _rows(get(URL + "people/"))


def test_an_author_without_access_ever_is_not_named(get, log, admin_b):
    row = log(user=admin_b)
    anonymous = {"id": admin_b.pk, "full_name": "", "email": None}
    assert next(r for r in _rows(get()) if r["id"] == row.pk)["user"] == anonymous
    assert _rows(get(URL + "people/")) == [anonymous]


def test_server_accounts_are_not_shown(get, log):
    row = log(changes={"os_user": "root", "db_role": "erp_owner", "source": "sql"})
    assert next(r for r in _rows(get()) if r["id"] == row.pk)["changes"] == {"source": "sql"}


def test_requests_that_fail_also_count_for_the_limit(get, settings):
    settings.AUDIT_LOG_THROTTLE_RATE = "2/min"
    assert [get(page="99999").status_code for _ in range(3)] == [404, 404, 429]


def test_a_query_that_takes_too_long_is_refused(get, monkeypatch):
    def slow(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_sleep(5)")

    monkeypatch.setattr("apps.core.audit_log.filtered", slow)
    monkeypatch.setattr("django.conf.settings.REPORT_STATEMENT_TIMEOUT", "50ms")
    response = get()
    assert response.status_code == 503 and response["Retry-After"]


def test_people_lists_only_who_appears_in_this_company(get, log, admin_a, admin_b, company_b):
    log(user=admin_a)
    log(user=admin_a)
    log(company=company_b, user=admin_b)
    assert [p["id"] for p in _rows(get(URL + "people/"))] == [admin_a.pk]
    assert get(URL + "people/", x="1").status_code == 400


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER, Role.HR])
def test_only_administrators_see_the_people(make_user, company_a, client_for, role):
    user = make_user("otro@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    for url in (URL, URL + "people/"):
        assert client_for(user).get(url, HTTP_HOST=company_host(company_a)).status_code == 403


def test_a_page_costs_a_fixed_number_of_queries(
    get, log, admin_a, company_a, django_assert_max_num_queries
):
    with company_context(company_a):
        for n in range(30):
            party = _party(f"T{n}", f"T{n}", admin_a)
            log("parties.Party", object_id=party.pk, user=admin_a)
            log("invoicing.Invoice", object_id=n + 1, changes={"customer": party.pk})
    with django_assert_max_num_queries(25):
        body = get().json()
    assert len(body["results"]) == 50 and body["next"]
    assert timezone.is_aware(datetime.datetime.fromisoformat(body["results"][0]["created_at"]))
    assert connection.vendor == "postgresql"


def test_search_matches_the_author_and_the_reference(get, log, admin_a, company_a):
    User = type(admin_a)
    User.objects.filter(pk=admin_a.pk).update(full_name="Ana Nsue")
    with company_context(company_a):
        party = _party("C77", "Comercial Bahía", admin_a)
    by_reference = log("parties.Party", object_id=party.pk)
    by_author = log("core.Company", user=admin_a)
    member = Membership.objects.get(user=admin_a, company=company_a)
    about_person = log("core.Membership", object_id=member.pk)
    assert _ids(get(search="bahía")) == {by_reference.pk}
    assert _ids(get(search="c77")) == {by_reference.pk}
    assert {by_author.pk, about_person.pk} <= _ids(get(search="ana nsue"))
    assert by_reference.pk not in _ids(get(search="ana nsue"))
    assert _ids(get(search="bahía", area="users")) == set()
    assert _ids(get(search="no existe")) == set()


def test_search_does_not_reach_another_company(get, log, admin_b, company_b):
    """Un id igual en otra empresa, o el nombre de alguien sin acceso, no se encuentran."""
    type(admin_b).objects.filter(pk=admin_b.pk).update(full_name="Persona Ajena")
    with company_context(company_b):
        party = _party("AJENO", "Tercero ajeno", admin_b)
    log("parties.Party", object_id=party.pk)
    log("core.User", object_id=admin_b.pk, user=admin_b)
    assert _ids(get(search="ajen")) == set()


def test_search_fields_exist_and_are_strict(get):
    for label, fields in SEARCH_FIELDS.items():
        assert label in REFERENCES
        for field in fields:
            apps.get_model(label).objects.model._meta.get_field(field.split("__")[0])
    assert get(search="50%_").status_code == 200
    assert get(search="x" * 201).status_code == 400
    assert get(search="a\x00").status_code == 400


def test_the_official_chart_is_an_accounting_change_and_is_found_by_code(get, log):
    row = log(
        "core.Company",
        action=AuditAction.LOAD_TEMPLATE,
        changes={"codes": ["57", "5711"], "adopted_children": {"52111": ["52", "5211"]}},
    )
    (shown,) = [r for r in _rows(get(area="accounting")) if r["id"] == row.pk]
    assert shown["kind"] == "chart"
    assert row.pk not in _ids(get(area="company"))
    for code in ("5711", "52111"):
        assert _ids(get(search=code)) == {row.pk}
    assert _ids(get(search="571")) == set()
