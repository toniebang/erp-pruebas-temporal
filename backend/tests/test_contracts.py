from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.models import Membership, Role
from tests.test_payroll import DATA, URL

pytestmark = pytest.mark.django_db


@pytest.fixture
def record(client_for, admin_a, company_a):
    client = client_for(admin_a, company_a)
    row = client.post(URL, DATA, format="json").json()
    assert row["contract_status"] == "unregistered"
    return client, f"{URL}{row['employee_id']}/", row


def test_contract_lifecycle(record):
    api, path, row = record
    today = timezone.localdate()

    def change(op, **params):
        response = api.post(
            path + "contract/", dict(operation=op, version=row["version"], **params), format="json"
        )
        assert response.status_code == 200, response.data
        row.update(response.json())

    change("register", start=DATA["effective_from"], end=str(today))
    assert api.get(URL + "?status=active").json()["count"] == 1
    change("renew", end=str(today + timedelta(days=100)))
    change("renew", end=None)
    assert row["contract_end"] is None
    change("terminate", start=str(today), reason="Fin de relación")
    assert api.get(URL + "?status=terminated").json()["count"] == 1
    assert api.get(URL).json()["total_base_salary"] == "0"
    change("register", start=str(today), end=None)
    assert row["event"] == "rehire"
    assert not row["exit_reason"]
    assert api.get(URL).json()["total_base_salary"] == "750000"
    assert [r["event"] for r in api.get(path + "history/").json()["results"]] == [
        "rehire",
        "terminate",
        "renew",
        "renew",
        "register",
        "conditions",
    ]


def test_expiry_and_overlap(record):
    api, path, row = record

    def post(data):
        return api.post(path + "contract/", data, format="json")

    initial = dict(
        version=row["version"], operation="register", start="2025-01-01", end="2025-01-31"
    )
    result = post(initial).json()
    assert result["contract_status"] == "expired"
    assert post(initial).status_code == 409
    assert api.get(URL + "?status=expired").json()["total_base_salary"] == "0"
    data = {**initial, "version": result["version"], "end": None}
    assert post({**data, "start": "2025-01-31"}).status_code == 400
    revision = {**DATA, "version": result["version"]}
    del revision["code"]
    assert api.post(path + "revise/", revision, format="json").status_code == 400
    assert post({**data, "start": "2025-02-01"}).status_code == 200


def test_contract_validation_and_permissions(
    record, company_a, company_b, admin_b, make_user, client_for
):
    api, path, row = record
    data = dict(operation="register", version=row["version"], start="2025-01-01", end="2099-01-01")
    other = client_for(admin_b, company_b)
    assert other.post(path + "contract/", data, format="json").status_code == 404
    user = make_user("accountant@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    assert (
        client_for(user, company_a).post(path + "contract/", data, format="json").status_code == 403
    )
    for extra in [
        {"end": "2024-12-31"},
        {"start": "2999-01-01"},
        {"company": 1},
        {"operation": "terminate"},
    ]:
        assert api.post(path + "contract/", {**data, **extra}, format="json").status_code == 400
    result = api.post(path + "contract/", data, format="json").json()
    revision = {**DATA, "version": result["version"], "base_salary": "820000"}
    del revision["code"]
    revised = api.post(path + "revise/", revision, format="json").json()
    assert revised["contract_end"] == data["end"]
    assert revised["contract_start"] == data["start"]
