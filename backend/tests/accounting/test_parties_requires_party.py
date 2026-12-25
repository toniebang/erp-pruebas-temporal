"""``Account.requires_party`` (función 5): solo el administrador lo fija (al crear la
cuenta o con ``require-party``/``unrequire-party``), y solo cambia si las líneas
existentes ya cumplen el valor nuevo. En el servicio, en la API y en la base."""

import pytest

from apps.accounting import services
from apps.accounting.models import Account
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditLog, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import CHECK_VIOLATION, db_accepts, db_rejects, line, post, simple_entry, sql
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"


@pytest.fixture
def ledger(company_a, admin_a):
    return make_party_ledger(company_a, admin_a)


@pytest.fixture
def api_for(client_for, company_a):
    def _api(user):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company_a),
        )
        return client

    return _api


# --------------------------------------------------------------------------- servicio


def test_new_accounts_do_not_require_party_by_default(ledger):
    assert ledger["571"].requires_party is False
    assert ledger["411"].requires_party is True


def test_only_admin_creates_an_account_requiring_party(company_a, user_with_role):
    accountant = user_with_role(Role.ACCOUNTANT)
    with company_context(company_a):
        with pytest.raises(NotAuthorizedError):
            services.create_account(code="412", name="X", user=accountant, requires_party=True)
        account = services.create_account(code="412", name="X", user=accountant)
        assert account.requires_party is False


def test_create_account_rejects_non_boolean_flag(company_a, admin_a):
    with company_context(company_a), pytest.raises(AccountingError):
        services.create_account(code="412", name="X", user=admin_a, requires_party="true")


def test_set_requires_party_is_admin_only_and_audited(company_a, admin_a, ledger, user_with_role):
    accountant = user_with_role(Role.ACCOUNTANT)
    with company_context(company_a):
        with pytest.raises(NotAuthorizedError):
            services.set_account_requires_party(ledger["571"], requires_party=True, user=accountant)
        account = services.set_account_requires_party(
            ledger["571"], requires_party=True, user=admin_a
        )
        assert account.requires_party is True
        services.set_account_requires_party(account, requires_party=True, user=admin_a)  # nada
        services.set_account_requires_party(account, requires_party=False, user=admin_a)
        logs = AuditLog.objects.filter(
            object_type="accounting.Account", object_id=str(account.pk), action="update"
        ).order_by("id")
        assert [log.changes for log in logs] == [
            {"requires_party": [False, True]},
            {"requires_party": [True, False]},
        ]


def test_cannot_require_party_when_account_has_lines_without_party(company_a, admin_a, ledger):
    with company_context(company_a):
        simple_entry(admin_a, ledger["601"], ledger["571"])
        with pytest.raises(
            AccountingError,
            match=(
                "ya tiene movimientos sin tercero: no puede pasar a exigirlo. Marca las "
                "cuentas antes del primer asiento; para esta, crea una cuenta hermana que "
                "exija tercero y traspasa el saldo por tercero con un asiento."
            ),
        ):
            services.set_account_requires_party(ledger["571"], requires_party=True, user=admin_a)
        assert Account.objects.get(pk=ledger["571"].pk).requires_party is False


def test_cannot_unrequire_party_when_account_has_lines_with_party(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        post(
            admin_a,
            [line(ledger["411"], debit="500", party=party), line(ledger["701"], credit="500")],
        )
        with pytest.raises(AccountingError, match="con tercero"):
            services.set_account_requires_party(ledger["411"], requires_party=False, user=admin_a)
        assert Account.objects.get(pk=ledger["411"].pk).requires_party is True


def test_flags_can_change_while_lines_comply(company_a, admin_a, ledger):
    """Hacia True sin líneas sin tercero; hacia False sin líneas con tercero (sin líneas,
    los dos sentidos)."""
    with company_context(company_a):
        account = services.create_account(code="4011", name="Proveedores locales", user=admin_a)
        services.set_account_requires_party(account, requires_party=True, user=admin_a)
        services.set_account_requires_party(account, requires_party=False, user=admin_a)


def test_set_requires_party_rejects_non_boolean_and_foreign_account(
    company_a, company_b, admin_a, admin_b, ledger
):
    with company_context(company_a), pytest.raises(AccountingError):
        services.set_account_requires_party(ledger["571"], requires_party=1, user=admin_a)
    with company_context(company_b), pytest.raises(AccountingError, match="no existe"):
        services.set_account_requires_party(ledger["571"], requires_party=True, user=admin_b)


# --------------------------------------------------------------------------- API


def test_api_require_and_unrequire_party(api_for, admin_a, ledger):
    api = api_for(admin_a)
    pk = ledger["571"].pk
    response = api.post(f"{BASE}/accounts/{pk}/require-party/", {}, format="json")
    assert response.status_code == 200 and response.data["requires_party"] is True
    response = api.post(f"{BASE}/accounts/{pk}/unrequire-party/", {}, format="json")
    assert response.status_code == 200 and response.data["requires_party"] is False
    assert (
        api.post(f"{BASE}/accounts/{pk}/require-party/", {"x": 1}, format="json").status_code == 400
    )


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_api_flag_change_is_admin_only(api_for, user_with_role, ledger, role):
    api = api_for(user_with_role(role))
    pk = ledger["571"].pk
    assert api.post(f"{BASE}/accounts/{pk}/require-party/", {}, format="json").status_code == 403
    assert api.post(f"{BASE}/accounts/{pk}/unrequire-party/", {}, format="json").status_code == 403


def test_api_create_account_with_requires_party(api_for, admin_a, user_with_role, ledger):
    body = {"code": "4111", "name": "Clientes Malabo", "requires_party": True}
    accountant = api_for(user_with_role(Role.ACCOUNTANT))
    assert accountant.post(f"{BASE}/accounts/", body, format="json").status_code == 403
    response = api_for(admin_a).post(f"{BASE}/accounts/", body, format="json")
    assert response.status_code == 201, response.data
    assert response.data["requires_party"] is True and response.data["parent_code"] == "411"


def test_api_rejects_non_boolean_requires_party(api_for, admin_a, ledger):
    body = {"code": "4121", "name": "X", "requires_party": "true"}
    assert api_for(admin_a).post(f"{BASE}/accounts/", body, format="json").status_code == 400


def test_api_flag_change_with_conflicting_lines_is_400(api_for, admin_a, company_a, ledger):
    with company_context(company_a):
        simple_entry(admin_a, ledger["601"], ledger["571"])
    api = api_for(admin_a)
    response = api.post(f"{BASE}/accounts/{ledger['571'].pk}/require-party/", {}, format="json")
    assert response.status_code == 400 and "sin tercero" in response.data["detail"]


def test_api_account_shows_requires_party(api_for, admin_a, ledger):
    data = api_for(admin_a).get(f"{BASE}/accounts/{ledger['411'].pk}/").data
    assert data["requires_party"] is True


# --------------------------------------------------------------------------- base


def _set_flag(account_id, value):
    return lambda: sql(
        "UPDATE accounting_account SET requires_party = %s WHERE id = %s", [value, account_id]
    )


def test_db_rejects_requiring_party_with_lines_without_party(company_a, admin_a, ledger):
    with company_context(company_a):
        simple_entry(admin_a, ledger["601"], ledger["571"])
        assert db_rejects(_set_flag(ledger["571"].pk, True)) == CHECK_VIOLATION
        db_accepts(_set_flag(ledger["521"].pk, True))  # sin líneas


def test_db_rejects_unrequiring_party_with_lines_with_party(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        post(
            admin_a,
            [line(ledger["411"], debit="500", party=party), line(ledger["701"], credit="500")],
        )
        assert db_rejects(_set_flag(ledger["411"].pk, False)) == CHECK_VIOLATION
        db_accepts(_set_flag(ledger["401"].pk, False))  # sin líneas


def test_db_default_is_false_for_raw_inserts(company_a):
    with company_context(company_a):
        (value,) = sql(
            "INSERT INTO accounting_account (company_id, code, name, is_active, created_at) "
            "VALUES (%s, '999', 'SQL', true, now()) RETURNING requires_party",
            [company_a.pk],
        )[0]
        assert value is False
