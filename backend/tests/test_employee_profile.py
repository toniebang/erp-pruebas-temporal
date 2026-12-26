"""Ficha ampliada del empleado (D-281): datos de pago, identificación y documentos."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, transaction

from apps.core.files import MAX_FILE_BYTES, path_for
from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.payroll.models import MAX_DOCUMENTS, EmployeeDocument, EmployeeProfile

from .invoicing.test_attachments import pdf, picture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("any_code")]
EMPLOYEES = "/api/payroll/employees/"
MONTHLY = "/api/payroll/monthly/"
EMPLOYEE = dict(
    name="Persona Ficticia",
    code="EMP-7",
    department="Ventas",
    position="Analista",
    schedule="day",
    base_salary="300000",
    effective_from="2025-01-01",
)
TRANSFER = dict(
    payment_method="transfer",
    bank="Banco Ficticio",
    account_holder="Persona Ficticia",
    account_number="0001 0002 0003",
    id_document="DIP-1",
    tax_id="NIF-1",
    inseso_number="INS-1",
)
BLANK = dict.fromkeys(TRANSFER, "")


@pytest.fixture(autouse=True)
def storage(settings, tmp_path):
    settings.PURCHASE_ATTACHMENT_ROOT = tmp_path
    return tmp_path


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def url(api):
    row = api.post(EMPLOYEES, EMPLOYEE, format="json").json()
    return f"{EMPLOYEES}{row['employee_id']}/"


def save(api, url, version=0, **fields):
    body = {**TRANSFER, "version": version, **fields}
    return api.post(url + "profile/", body, format="json")


def upload(api, url, name="cv.pdf", data=None, kind="cv", **extra):
    file = SimpleUploadedFile(name, pdf() if data is None else data)
    return api.post(url + "documents/", {"file": file, "kind": kind, **extra}, format="multipart")


def test_detail_gathers_the_whole_record(api, url):
    empty = api.get(url)
    assert "no-store" in empty["Cache-Control"]
    data = empty.json()
    assert data["name"] == EMPLOYEE["name"] and data["voidable"] is True
    assert data["documents"] == []
    assert data["profile"] == {"version": 0, **BLANK, "updated_by": None, "updated_at": None}
    saved = save(api, url)
    assert saved.status_code == 200, saved.data
    document = upload(api, url)
    assert document.status_code == 201, document.data
    data = api.get(url).json()
    assert {k: data["profile"][k] for k in TRANSFER} == TRANSFER
    assert data["profile"] == saved.json()
    assert data["documents"] == [document.json()] and document.json()["kind"] == "cv"
    assert api.get(url + "?x=1").status_code == 400
    assert api.get(EMPLOYEES + "999999/").status_code == 404


def test_each_change_is_a_new_row_and_old_versions_conflict(api, url, company_a, admin_a):
    first = save(api, url).json()["version"]
    assert save(api, url).json()["code"] == "version_conflict"
    # Guardar lo mismo no crea una versión.
    assert save(api, url, first).json()["version"] == first
    second = save(api, url, first, account_number="999").json()
    assert second["version"] > first and second["updated_by"] == admin_a.email
    assert save(api, url, first).status_code == 409
    with company_context(company_a):
        rows = EmployeeProfile.objects.order_by("id").values_list("account_number", flat=True)
        assert list(rows) == ["0001 0002 0003", "999"]


def test_audit_names_private_fields_without_their_value(api, url, company_a):
    version = save(api, url).json()["version"]
    save(api, url, version, account_number="999", bank="Otro banco")
    with company_context(company_a):
        logs = AuditLog.objects.filter(object_type="payroll.EmployeeProfile").order_by("id")
        created, updated = logs
        assert (created.action, updated.action) == ("create", "update")
        assert updated.changes["bank"] == ["Banco Ficticio", "Otro banco"]
        assert updated.changes["text_changed"] == ["account_number"]
        text = str([created.changes, updated.changes])
        for private in ("0001", "999", "DIP-1", "NIF-1", "INS-1", "Persona"):
            assert private not in text
    shown = api.get("/api/audit-log/", {"area": "payroll", "search": "EMP-7"}).json()["results"]
    assert "employee_profile" in {row["kind"] for row in shown}


@pytest.mark.parametrize(
    "fields",
    [
        dict(bank=""),
        dict(account_number=""),
        dict(payment_method="cheque"),
        dict(account_number="1" * 51),
        dict(id_document="a\u202eb"),
        dict(sobra="x"),
        dict(version="0"),
        dict(version=-1),
    ],
)
def test_invalid_profile(api, url, fields):
    assert save(api, url, **fields).status_code == 400


def test_cash_needs_no_account_and_everything_can_be_cleared(api, url):
    version = save(api, url, **{**BLANK, "payment_method": "cash"}).json()["version"]
    cleared = save(api, url, version, **BLANK)
    assert cleared.status_code == 200 and cleared.json()["payment_method"] == ""


def test_documents_download_and_remove(api, url, storage, company_a, admin_a):
    first = upload(api, url, "currículum.pdf").json()
    second = upload(api, url, "contrato.png", picture(), "contract").json()
    assert [d["filename"] for d in api.get(url).json()["documents"]] == [
        "currículum.pdf",
        "contrato.png",
    ]
    file = f"{url}documents/{first['id']}/"
    response = api.get(file)
    assert response.content == pdf() and response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"].startswith("attachment;")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in response["Cache-Control"]
    assert api.delete(file).status_code == 204
    assert api.get(file).status_code == api.delete(file).status_code == 404
    assert [d["id"] for d in api.get(url).json()["documents"]] == [second["id"]]
    with company_context(company_a):
        item = EmployeeDocument.objects.get(pk=first["id"])
        assert item.deleted_by_id == admin_a.pk
        assert path_for(item).read_bytes() == pdf()  # se retira, no se destruye
        logs = AuditLog.objects.filter(
            object_type="payroll.EmployeeDocument", object_id=first["id"]
        )
        assert sorted(logs.values_list("action", flat=True)) == ["create", "delete", "export"]


@pytest.mark.parametrize(
    "bad",
    [
        dict(kind="foto"),
        dict(kind=""),
        dict(name="cv.exe"),
        dict(data=b"no es un pdf"),
        dict(data=b""),
        dict(data=b"a" * (MAX_FILE_BYTES + 1)),
        dict(sobra="x"),
    ],
)
def test_invalid_document(api, url, storage, bad):
    response = upload(api, url, **bad)
    assert response.status_code == 400 and "attachment" in response.json()
    assert (
        not [p for p in storage.rglob("*") if p.is_file()]
        and api.get(url).json()["documents"] == []
    )


def test_document_limit(api, url):
    ids = [upload(api, url, f"{n}.pdf").json()["id"] for n in range(MAX_DOCUMENTS)]
    assert upload(api, url).json()["attachment"] == "limit"
    assert api.delete(f"{url}documents/{ids[3]}/").status_code == 204
    assert upload(api, url).status_code == 201


def test_only_payroll_people_of_the_company(
    api, url, client_for, make_user, company_a, company_b, admin_b
):
    save(api, url)
    document = upload(api, url).json()["id"]
    file = f"{url}documents/{document}/"

    def statuses(client):
        return {
            client.get(url).status_code,
            save(client, url).status_code,
            upload(client, url).status_code,
            client.get(file).status_code,
            client.delete(file).status_code,
        }

    assert statuses(client_for(admin_b, company_b)) == {404}
    for role in (Role.ACCOUNTANT, Role.VIEWER):
        user = make_user(f"{role}@example.com")
        Membership.objects.create(user=user, company=company_a, role=role)
        assert statuses(client_for(user, company_a)) == {403}, role
    for role, extra in ((Role.HR, {}), (Role.ACCOUNTANT, {"can_manage_payroll": True})):
        user = make_user(f"payroll-{role}@example.com")
        Membership.objects.create(user=user, company=company_a, role=role, **extra)
        client = client_for(user, company_a)
        assert client.get(url).json()["profile"]["account_number"] == TRANSFER["account_number"]
        assert client.get(file).status_code == 200


def test_documents_of_another_employee_are_not_found(api, url):
    other = api.post(EMPLOYEES, {**EMPLOYEE, "code": "EMP-8"}, format="json").json()
    document = upload(api, url).json()["id"]
    wrong = f"{EMPLOYEES}{other['employee_id']}/documents/{document}/"
    assert api.get(wrong).status_code == api.delete(wrong).status_code == 404


def test_voided_employee_loses_its_documents(api, url, company_a):
    save(api, url)
    document = upload(api, url).json()["id"]
    body = dict(version=api.get(url).json()["version"], reason="Alta duplicada")
    assert api.post(url + "void/", body, format="json").status_code == 204
    assert api.get(url).status_code == save(api, url).status_code == 404
    assert upload(api, url).status_code == 404
    assert api.get(f"{url}documents/{document}/").status_code == 404
    with company_context(company_a):
        assert EmployeeDocument.objects.get().deleted_at is not None


def test_database_protects_the_documents(api, url, company_a, admin_a):
    first, second = upload(api, url).json()["id"], upload(api, url, "b.pdf").json()["id"]
    api.delete(f"{url}documents/{first}/")
    with company_context(company_a):
        for change in (
            "UPDATE payroll_employeedocument SET filename = 'x.pdf' WHERE id = %s",
            "UPDATE payroll_employeedocument SET deleted_at = now() WHERE id = %s",
            "DELETE FROM payroll_employeedocument WHERE id = %s",
        ):
            with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(change, [second])
        with pytest.raises(DatabaseError), transaction.atomic():
            EmployeeDocument.objects.filter(pk=first).update(deleted_at=None, deleted_by=None)


# ------------------------------------------------------------------- nóminas


def slip(api, month):
    rows = api.get(MONTHLY, {"month": month}).json()["results"]
    return rows[0]


def approve(api, other, month):
    row = slip(api, month)
    review = dict.fromkeys(("extra", "exempt", "absence_cost", "tax", "other"), "0")
    body = {**review, "method": "transfer"}
    assert api.post(f"{MONTHLY}{row['id']}/review/", body, format="json").status_code == 200
    version = api.get(MONTHLY, {"month": month}).json()["version"]
    body = dict(month=month, version=version, code="123456")
    assert other.post(MONTHLY + "approve/", body, format="json").status_code == 204


OLD = "Banco Ficticio · 0001 0002 0003 · Persona Ficticia"
NEW = "Banco Ficticio · 999 · Persona Ficticia"


def generate(api, month):
    response = api.post(MONTHLY + "generate/", dict(month=month), format="json")
    assert response.status_code == 200, response.data


def accounts(api, month):
    changes = slip(api, month)["changes"]
    return [(c["before"], c["after"]) for c in changes if c["field"] == "account"]


@pytest.fixture
def other(client_for, second_admin_a, company_a):
    return client_for(second_admin_a, company_a)


def test_payroll_proposes_the_method_and_warns_of_a_new_account(api, url, other, admin_a):
    generate(api, "2025-03-01")
    assert slip(api, "2025-03-01")["usual_method"] == ""
    version = save(api, url).json()["version"]
    row = slip(api, "2025-03-01")
    # Sin nóminas anteriores, la primera cuenta no es un cambio.
    assert row["usual_method"] == "transfer" and row["changes"] == []
    generate(api, "2025-03-01")
    approve(api, other, "2025-03-01")
    generate(api, "2025-04-01")
    assert accounts(api, "2025-04-01") == []
    version = save(api, url, version, tax_id="NIF-2").json()["version"]  # no es la cuenta
    version = save(api, url, version, account_number="999").json()["version"]
    save(api, url, version)  # se deshace: los dos cambios se ven
    assert accounts(api, "2025-04-01") == [(OLD, NEW), (NEW, OLD)]
    assert slip(api, "2025-04-01")["changes"][0]["author"] == admin_a.email


def test_changing_the_account_after_the_review_blocks_the_approval(api, url, other):
    """Revisar, cambiar la cuenta y aprobar: el cambio no puede pasar sin verse."""
    version = save(api, url).json()["version"]
    month = "2025-03-01"
    generate(api, month)
    row = slip(api, month)
    body = {**dict.fromkeys(("extra", "exempt", "absence_cost", "tax", "other"), "0")}
    body["method"] = "transfer"
    assert api.post(f"{MONTHLY}{row['id']}/review/", body, format="json").status_code == 200
    save(api, url, version, account_number="999")
    current = api.get(MONTHLY, {"month": month}).json()["version"]
    body = dict(month=month, version=current, code="123456")
    assert other.post(MONTHLY + "approve/", body, format="json").status_code == 409
    generate(api, month)
    row = slip(api, month)
    assert row["reviewed"] is False and accounts(api, month) == [(OLD, NEW)]
    approve(api, other, month)
    generate(api, "2025-04-01")
    assert accounts(api, "2025-04-01") == []


def test_other_profile_changes_do_not_undo_the_review(api, url, other):
    version = save(api, url).json()["version"]
    generate(api, "2025-03-01")
    save(api, url, version, tax_id="NIF-2", payment_method="cash")
    approve(api, other, "2025-03-01")


def test_whoever_pays_sees_an_account_changed_after_the_approval(api, url, other):
    version = save(api, url).json()["version"]
    month = "2025-03-01"
    generate(api, month)
    approve(api, other, month)
    assert slip(api, month)["changes"] == []
    version = save(api, url, version, account_number="999").json()["version"]
    assert accounts(api, month) == [(OLD, NEW)]
    row = slip(api, month)
    body = dict(
        month=month,
        date="2025-03-31",
        method="transfer",
        reference="TR-1",
        request_key="a" * 32,
        lines=[dict(id=row["id"], version=row["payment_version"], amount=row["net"])],
    )
    paid = api.post(MONTHLY + "pay/", body, format="json")
    assert paid.status_code == 200, paid.data
    assert slip(api, month)["changes"] == []


def test_first_account_of_someone_already_paid_is_a_change(api, url, other):
    generate(api, "2025-03-01")
    approve(api, other, "2025-03-01")
    save(api, url)
    generate(api, "2025-04-01")
    assert accounts(api, "2025-04-01") == [("", OLD)]


def test_emptying_the_account_first_does_not_hide_the_change(api, url, other):
    version = save(api, url).json()["version"]
    generate(api, "2025-03-01")
    approve(api, other, "2025-03-01")
    version = save(api, url, version, **BLANK).json()["version"]
    save(api, url, version, account_number="999")
    generate(api, "2025-04-01")
    assert accounts(api, "2025-04-01") == [(OLD, ""), (OLD, NEW)]
