"""El lector no ve los emails de usuarios internos en NINGÚN módulo (decisión del usuario,
tabla común ``apps.core.permissions.VIEW_INTERNAL_USER_EMAIL_ROLES``): detalle de
asiento, ejercicios con sus periodos, detalle de periodo con su historial y fichas de
terceros. El administrador y el contador sí los ven."""

import pytest

from apps.accounting import services
from apps.accounting.models import AccountingPeriod
from apps.core.models import Role
from apps.core.permissions import VIEW_INTERNAL_USER_EMAIL_ROLES
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from tests.conftest import company_host

from .helpers import DAY, simple_entry

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"


@pytest.fixture
def client_as(client_for, company_a, admin_a, user_with_role):
    def _make(role):
        user = admin_a if role == Role.ADMIN else user_with_role(role)
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company_a),
        )
        return client

    return _make


@pytest.fixture
def data(company_a, admin_a, ledger_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        period = AccountingPeriod.objects.get(start_date__lte=DAY, end_date__gte=DAY)
        services.lock_period(period, user=admin_a)
        party = party_services.create_party(
            user=admin_a, name="Cliente", kind="company", is_customer=True
        )
    return entry, period, party


def _responses(client, entry, period, party):
    return {
        "entry": client.get(f"{BASE}/entries/{entry.pk}/").json(),
        "fiscal_years": client.get(f"{BASE}/fiscal-years/").json(),
        "period": client.get(f"{BASE}/periods/{period.pk}/").json(),
        "periods": client.get(f"{BASE}/periods/").json(),
        "party": client.get(f"/api/parties/{party.pk}/").json(),
        "parties": client.get("/api/parties/").json(),
    }


def test_table_is_admin_and_accountant():
    assert set(VIEW_INTERNAL_USER_EMAIL_ROLES) == {Role.ADMIN, Role.ACCOUNTANT}


def test_viewer_never_receives_internal_user_emails(client_as, data, admin_a):
    responses = _responses(client_as(Role.VIEWER), *data)
    for name, body in responses.items():
        text = str(body)
        assert "_by_email" not in text, name
        assert admin_a.email not in text, name
    # Lo demás sigue ahí.
    assert responses["period"]["status"] == "locked"
    assert responses["period"]["status_history"][0]["new_status"] == "locked"
    assert responses["entry"]["lines"]


@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT])
def test_admin_and_accountant_receive_internal_user_emails(client_as, data, admin_a, role):
    responses = _responses(client_as(role), *data)
    assert responses["entry"]["created_by_email"] == admin_a.email
    assert responses["period"]["status_changed_by_email"] == admin_a.email
    assert responses["period"]["status_history"][0]["changed_by_email"] == admin_a.email
    assert responses["party"]["created_by_email"] == admin_a.email
    assert "status_changed_by_email" in responses["fiscal_years"]["results"][0]["periods"][0]
