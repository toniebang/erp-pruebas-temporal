import pytest

from apps.accounting import services
from apps.core.models import Company, Currency, Membership, Role
from apps.core.tenancy import company_context

LEDGER = {
    "521": "Bancos",
    "571": "Caja",
    "601": "Compras de mercaderías",
    "701": "Ventas de mercaderías",
}


def make_ledger(company, user=None):
    with company_context(company):
        return {
            code: services.create_account(code=code, name=name, user=user)
            for code, name in LEDGER.items()
        }


@pytest.fixture
def ledger_a(company_a, admin_a):
    return make_ledger(company_a, admin_a)


@pytest.fixture
def ledger_b(company_b, admin_b):
    return make_ledger(company_b, admin_b)


@pytest.fixture
def company_eur(db):
    return Company.all_objects.create(name="Empresa en euros", base_currency=Currency.EUR)


@pytest.fixture
def ledger_eur(company_eur, admin_a):
    Membership.objects.get_or_create(
        user=admin_a, company=company_eur, defaults={"role": Role.ADMIN}
    )
    return make_ledger(company_eur, admin_a)


@pytest.fixture
def user_with_role(make_user, company_a):
    """Usuario con el rol indicado en company_a."""

    def _make(role):
        user = make_user(f"{role}.a@example.com")
        Membership.objects.create(user=user, company=company_a, role=role)
        return user

    return _make
