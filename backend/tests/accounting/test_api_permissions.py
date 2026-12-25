"""Matriz de permisos de la API de contabilidad: endpoint x rol.

viewer: lectura; accountant: lectura + crear cuentas, asientos y reversiones, y renombrar
cuentas sin movimientos; admin: todo lo anterior + renombrar con movimientos, activar y
desactivar cuentas, y crear, renombrar, activar y desactivar diarios (los diarios los
ven todos los roles). Sin membresía: 403. Sin autenticar: 401. Lo no mapeado (PUT, PATCH,
DELETE, OPTIONS) se deniega por defecto; HEAD cuenta como lectura. Escrituras con límite
de frecuencia por usuario y empresa (429).
"""

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from apps.accounting import services
from apps.accounting.models import Account, Journal, JournalEntry
from apps.core.models import AuditLog, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import DOCUMENT, od_journal, simple_entry

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"


@pytest.fixture
def setup(company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        services.set_account_active(ledger_a["701"], is_active=False, user=admin_a)
        sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
        closed = services.create_journal(code="COM", name="Compras", user=admin_a)
        services.set_journal_active(closed, is_active=False, user=admin_a)
        od = od_journal()
    return {
        "company": company_a,
        "ledger": ledger_a,
        "entry": entry,
        "od": od,
        "sales": sales,
        "closed": closed,
    }


def _with_company(client, company):
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


def _entry_body(setup):
    ledger = setup["ledger"]
    return {
        "journal": setup["od"].pk,
        "document_reference": DOCUMENT,
        "date": "2026-03-02",
        "description": "Compra",
        "lines": [
            {"account": ledger["601"].pk, "debit": "500"},
            {"account": ledger["571"].pk, "credit": "500"},
        ],
    }


ENDPOINTS = {
    "accounts-list": lambda c, s: c.get(f"{BASE}/accounts/"),
    "accounts-detail": lambda c, s: c.get(f"{BASE}/accounts/{s['ledger']['601'].pk}/"),
    "accounts-create": lambda c, s: c.post(
        f"{BASE}/accounts/", {"code": "8", "name": "Otros"}, format="json"
    ),
    "accounts-deactivate": lambda c, s: c.post(
        f"{BASE}/accounts/{s['ledger']['521'].pk}/deactivate/", format="json"
    ),
    "accounts-activate": lambda c, s: c.post(
        f"{BASE}/accounts/{s['ledger']['701'].pk}/activate/", format="json"
    ),
    "accounts-rename": lambda c, s: c.post(
        f"{BASE}/accounts/{s['ledger']['521'].pk}/rename/", {"name": "Bancos"}, format="json"
    ),
    "entries-list": lambda c, s: c.get(f"{BASE}/entries/"),
    "entries-detail": lambda c, s: c.get(f"{BASE}/entries/{s['entry'].pk}/"),
    "entries-create": lambda c, s: c.post(f"{BASE}/entries/", _entry_body(s), format="json"),
    "entries-reverse": lambda c, s: c.post(
        f"{BASE}/entries/{s['entry'].pk}/reverse/",
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        format="json",
    ),
    "journals-list": lambda c, s: c.get(f"{BASE}/journals/"),
    "journals-detail": lambda c, s: c.get(f"{BASE}/journals/{s['od'].pk}/"),
    "journals-create": lambda c, s: c.post(
        f"{BASE}/journals/", {"code": "BAN", "name": "Bancos"}, format="json"
    ),
    "journals-rename": lambda c, s: c.post(
        f"{BASE}/journals/{s['sales'].pk}/rename/", {"name": "Ventas nacionales"}, format="json"
    ),
    "journals-deactivate": lambda c, s: c.post(
        f"{BASE}/journals/{s['sales'].pk}/deactivate/", format="json"
    ),
    "journals-activate": lambda c, s: c.post(
        f"{BASE}/journals/{s['closed'].pk}/activate/", format="json"
    ),
}

OK = {
    "accounts-list": 200,
    "accounts-detail": 200,
    "accounts-create": 201,
    "accounts-deactivate": 200,
    "accounts-activate": 200,
    "accounts-rename": 200,
    "entries-list": 200,
    "entries-detail": 200,
    "entries-create": 201,
    "entries-reverse": 201,
    "journals-list": 200,
    "journals-detail": 200,
    "journals-create": 201,
    "journals-rename": 200,
    "journals-deactivate": 200,
    "journals-activate": 200,
}

JOURNAL_WRITES = {"journals-create", "journals-rename", "journals-deactivate", "journals-activate"}

ALLOWED = {
    Role.ADMIN: set(ENDPOINTS),
    Role.ACCOUNTANT: set(ENDPOINTS) - {"accounts-deactivate", "accounts-activate"} - JOURNAL_WRITES,
    Role.VIEWER: {
        "accounts-list",
        "accounts-detail",
        "entries-list",
        "entries-detail",
        "journals-list",
        "journals-detail",
    },
}


def _state(company):
    """Huella de lo que una petición puede escribir: si un 403 no deja rastro."""
    with company_context(company):
        return (
            Account.objects.count(),
            Account.objects.filter(is_active=False).count(),
            sorted(Account.objects.values_list("name", flat=True)),
            JournalEntry.objects.count(),
            sorted(Journal.objects.values_list("code", "name", "is_active")),
            AuditLog.objects.count(),
        )


@pytest.mark.parametrize("endpoint", list(ENDPOINTS))
@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER])
def test_role_matrix(setup, user_with_role, admin_a, client_for, role, endpoint):
    user = admin_a if role == Role.ADMIN else user_with_role(role)
    client = _with_company(client_for(user), setup["company"])
    before = _state(setup["company"])
    response = ENDPOINTS[endpoint](client, setup)
    if endpoint in ALLOWED[role]:
        assert response.status_code == OK[endpoint], response.content
    else:
        assert response.status_code == 403, response.content
        assert response.json() == {"detail": "Tu rol no permite esta acción."}
        assert _state(setup["company"]) == before


@pytest.mark.parametrize("endpoint", list(ENDPOINTS))
def test_user_without_membership_gets_403(setup, admin_b, client_for, endpoint):
    # admin_b es miembro de otra empresa, no de company_a.
    client = _with_company(client_for(admin_b), setup["company"])
    before = _state(setup["company"])
    response = ENDPOINTS[endpoint](client, setup)
    assert response.status_code == 403
    assert response.json() == {"detail": "No tienes acceso a esta empresa."}
    assert _state(setup["company"]) == before


@pytest.mark.parametrize("endpoint", list(ENDPOINTS))
def test_anonymous_gets_401(setup, endpoint):
    client = APIClient()
    client.credentials(HTTP_HOST=company_host(setup["company"]))
    before = _state(setup["company"])
    assert ENDPOINTS[endpoint](client, setup).status_code == 401
    assert _state(setup["company"]) == before


@pytest.mark.parametrize("endpoint", list(ENDPOINTS))
def test_without_company_host_gets_401(setup, admin_a, client_for, endpoint):
    """Sin Host de empresa (antes: sin cabecera X-Company, 400): ningún token vale."""
    before = _state(setup["company"])
    assert ENDPOINTS[endpoint](client_for(admin_a), setup).status_code == 401
    assert _state(setup["company"]) == before


@pytest.mark.parametrize(
    "method, path",
    [
        (method, path)
        for method in ("put", "patch", "delete", "options")
        for path in (
            "accounts/",
            "accounts/{account}/",
            "entries/",
            "entries/{entry}/",
            "journals/",
            "journals/{journal}/",
        )
    ],
)
def test_unmapped_actions_are_denied_by_default(setup, admin_a, client_for, method, path):
    client = client_for(admin_a)
    url = f"{BASE}/" + path.format(
        account=setup["ledger"]["601"].pk, entry=setup["entry"].pk, journal=setup["od"].pk
    )
    before = _state(setup["company"])
    response = getattr(client, method)(
        url, {"name": "X"}, format="json", HTTP_HOST=company_host(setup["company"])
    )
    assert response.status_code == 403
    assert _state(setup["company"]) == before


def test_inactive_membership_is_denied(setup, user_with_role, client_for):
    user = user_with_role(Role.ACCOUNTANT)
    user.memberships.update(is_active=False)
    response = ENDPOINTS["entries-list"](_with_company(client_for(user), setup["company"]), setup)
    assert response.status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        "accounts/",
        "accounts/{account}/",
        "entries/",
        "entries/{entry}/",
        "journals/",
        "journals/{journal}/",
    ],
)
def test_head_is_allowed_for_reading(setup, user_with_role, client_for, path):
    client = _with_company(client_for(user_with_role(Role.VIEWER)), setup["company"])
    url = f"{BASE}/" + path.format(
        account=setup["ledger"]["601"].pk, entry=setup["entry"].pk, journal=setup["od"].pk
    )
    assert client.head(url).status_code == 200


def test_accountant_cannot_rename_account_with_movements(setup, user_with_role, client_for):
    """Decisión del usuario: con movimientos, solo admin renombra."""
    client = _with_company(client_for(user_with_role(Role.ACCOUNTANT)), setup["company"])
    before = _state(setup["company"])
    response = client.post(
        f"{BASE}/accounts/{setup['ledger']['601'].pk}/rename/", {"name": "Otro"}, format="json"
    )
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Solo un administrador puede renombrar una cuenta con movimientos."
    }
    assert _state(setup["company"]) == before


def test_admin_can_rename_account_with_movements(setup, admin_a, client_for):
    client = _with_company(client_for(admin_a), setup["company"])
    response = client.post(
        f"{BASE}/accounts/{setup['ledger']['601'].pk}/rename/", {"name": "Otro"}, format="json"
    )
    assert response.status_code == 200


# ---------------------------------------------------------------- límite de escrituras


WRITES = [
    "accounts-create",
    "accounts-deactivate",
    "accounts-activate",
    "accounts-rename",
    "entries-create",
    "entries-reverse",
    *sorted(JOURNAL_WRITES),
]


@pytest.mark.parametrize("endpoint", WRITES)
def test_writes_are_throttled_per_user_and_company(
    setup, admin_a, client_for, monkeypatch, endpoint
):
    from django.core.cache import cache

    monkeypatch.setattr(settings, "ACCOUNTING_WRITE_THROTTLE_RATE", "2/min")
    cache.clear()
    client = _with_company(client_for(admin_a), setup["company"])
    write = ENDPOINTS["accounts-rename"]
    write(client, setup)
    write(client, setup)
    before = _state(setup["company"])
    response = ENDPOINTS[endpoint](client, setup)
    assert response.status_code == 429
    assert _state(setup["company"]) == before


def test_write_throttle_is_per_company_and_does_not_limit_reads(
    setup, admin_a, client_for, monkeypatch, company_b, ledger_b
):
    from django.core.cache import cache

    from apps.core.models import Membership

    monkeypatch.setattr(settings, "ACCOUNTING_WRITE_THROTTLE_RATE", "1/min")
    cache.clear()
    client = _with_company(client_for(admin_a), setup["company"])
    assert ENDPOINTS["accounts-rename"](client, setup).status_code == 200
    assert ENDPOINTS["accounts-rename"](client, setup).status_code == 429
    for _ in range(3):
        assert ENDPOINTS["accounts-list"](client, setup).status_code == 200
    # Otra empresa del mismo usuario: su propio contador.
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    other = _with_company(client_for(admin_a), company_b)
    url = f"{BASE}/accounts/{ledger_b['521'].pk}/rename/"
    assert other.post(url, {"name": "B"}, format="json").status_code == 200
