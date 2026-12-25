import pytest

from apps.core.models import Membership, Role
from apps.core.tenancy import company_context

from .helpers import build_scene


@pytest.fixture
def member(make_user, company_a):
    def _make(role):
        user = make_user(f"{role}.invoicing.a@example.com")
        Membership.objects.create(user=user, company=company_a, role=role)
        return user

    return _make


@pytest.fixture
def accountant_a(member):
    return member(Role.ACCOUNTANT)


@pytest.fixture
def viewer_a(member):
    return member(Role.VIEWER)


@pytest.fixture
def scene(company_a, admin_a):
    with company_context(company_a):
        return build_scene(company_a, admin_a)


@pytest.fixture
def scene_b(company_b, admin_b):
    with company_context(company_b):
        return build_scene(company_b, admin_b)


@pytest.fixture
def pscene(company_a, admin_a):
    """Escenario de compras (función 6b) en la empresa A."""
    from .purchase_helpers import build_purchase_scene

    with company_context(company_a):
        return build_purchase_scene(company_a, admin_a)


@pytest.fixture
def pscene_b(company_b, admin_b):
    from .purchase_helpers import build_purchase_scene

    with company_context(company_b):
        return build_purchase_scene(company_b, admin_b)
