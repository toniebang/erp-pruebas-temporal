"""D-062: un tercero solo se desactiva con saldo cero en TODAS las cuentas (como las
cuentas, D-014). El saldo se mira por cuenta, no en neto: 411 +X y 401 -X del mismo
tercero no permiten desactivarlo. Servicio y API (``/api/parties/{id}/deactivate/``)."""

import pytest

from apps.core.models import AuditAction, AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from apps.parties.services import PartyError
from tests.conftest import company_host

from .helpers import line, post
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

URL = "/api/parties/"


@pytest.fixture
def ledger(company_a, admin_a):
    return make_party_ledger(company_a, admin_a)


@pytest.fixture
def party(company_a, admin_a, ledger):
    with company_context(company_a):
        return make_party(admin_a, code="CLI1", is_supplier=True)


@pytest.fixture
def api(client_for, admin_a, company_a):
    client = client_for(admin_a)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    return client


def _sale(user, ledger, party, amount="1000"):
    post(user, [line(ledger["411"], debit=amount, party=party), line(ledger["701"], credit=amount)])


def _collection(user, ledger, party, amount="1000"):
    post(user, [line(ledger["571"], debit=amount), line(ledger["411"], credit=amount, party=party)])


def _offset_411_401(user, ledger, party, amount="500"):
    """411 +amount y 401 -amount del mismo tercero: neto global cero, por cuenta no."""
    post(
        user,
        [
            line(ledger["411"], debit=amount, party=party),
            line(ledger["401"], credit=amount, party=party),
        ],
    )


def _deactivations(party):
    return AuditLog.objects.filter(
        object_type="parties.Party", object_id=str(party.pk), action=AuditAction.UPDATE
    ).count()


def _is_active(company, party):
    with company_context(company):
        return Party.objects.get(pk=party.pk).is_active


# --------------------------------------------------------------------------- servicio


def test_deactivation_with_balance_in_one_account_is_rejected(company_a, admin_a, ledger, party):
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        with pytest.raises(
            PartyError,
            match=r"^El tercero CLI1 Cliente Uno SA tiene saldo en la cuenta 411 \(1000\): "
            r"no se puede desactivar hasta saldarlo\.$",
        ):
            party_services.set_party_active(party, is_active=False, user=admin_a)
        assert _deactivations(party) == 0
    assert _is_active(company_a, party)


def test_opposite_balances_in_two_accounts_are_not_offset(company_a, admin_a, ledger, party):
    with company_context(company_a):
        _offset_411_401(admin_a, ledger, party)
        # La primera cuenta con saldo, por código: 401 (-500).
        with pytest.raises(PartyError, match=r"saldo en la cuenta 401 \(-500\)"):
            party_services.set_party_active(party, is_active=False, user=admin_a)
    assert _is_active(company_a, party)


def test_deactivation_with_every_account_at_zero_is_accepted(company_a, admin_a, ledger, party):
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        _offset_411_401(admin_a, ledger, party)
        _collection(admin_a, ledger, party, "1500")
        # 401 aún en -500: rechazado; tras saldarla, aceptado.
        with pytest.raises(PartyError, match="cuenta 401"):
            party_services.set_party_active(party, is_active=False, user=admin_a)
        post(
            admin_a,
            [line(ledger["401"], debit="500", party=party), line(ledger["571"], credit="500")],
        )
        party_services.set_party_active(party, is_active=False, user=admin_a)
        assert _deactivations(party) == 1
    assert not _is_active(company_a, party)


def test_party_without_movements_can_be_deactivated(company_a, admin_a, party):
    with company_context(company_a):
        party_services.set_party_active(party, is_active=False, user=admin_a)
    assert not _is_active(company_a, party)


def test_reactivation_does_not_look_at_balances(company_a, admin_a, ledger, party):
    with company_context(company_a):
        party_services.set_party_active(party, is_active=False, user=admin_a)
        party_services.set_party_active(party, is_active=True, user=admin_a)
    assert _is_active(company_a, party)


def test_balance_of_another_party_does_not_count(company_a, admin_a, ledger, party):
    with company_context(company_a):
        other = make_party(admin_a, "Otro cliente")
        _sale(admin_a, ledger, other)
        party_services.set_party_active(party, is_active=False, user=admin_a)
    assert not _is_active(company_a, party)


def test_message_uses_base_currency_decimals(company_eur, admin_a):
    Membership.objects.get_or_create(
        user=admin_a, company=company_eur, defaults={"role": Role.ADMIN}
    )
    ledger = make_party_ledger(company_eur, admin_a)
    with company_context(company_eur):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party, "12.5")
        with pytest.raises(PartyError, match=r"cuenta 411 \(12\.50\)"):
            party_services.set_party_active(party, is_active=False, user=admin_a)


# --------------------------------------------------------------------------- API


def test_api_deactivation_with_balance_is_400(api, company_a, admin_a, ledger, party):
    with company_context(company_a):
        _sale(admin_a, ledger, party)
    response = api.post(f"{URL}{party.pk}/deactivate/", {}, format="json")
    assert response.status_code == 400
    assert response.data["detail"] == (
        "El tercero CLI1 Cliente Uno SA tiene saldo en la cuenta 411 (1000): "
        "no se puede desactivar hasta saldarlo."
    )
    assert _is_active(company_a, party)


def test_api_opposite_balances_are_not_offset(api, company_a, admin_a, ledger, party):
    with company_context(company_a):
        _offset_411_401(admin_a, ledger, party)
    response = api.post(f"{URL}{party.pk}/deactivate/", {}, format="json")
    assert response.status_code == 400
    assert "cuenta 401 (-500)" in response.data["detail"]
    assert _is_active(company_a, party)


def test_api_deactivation_at_zero_is_200(api, company_a, admin_a, ledger, party):
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        _collection(admin_a, ledger, party)
    response = api.post(f"{URL}{party.pk}/deactivate/", {}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["is_active"] is False
