import pytest

from apps.core.models import Membership, Role


@pytest.fixture
def member(make_user, company_a):
    """Usuario con el rol indicado en company_a."""

    def _make(role):
        user = make_user(f"{role}.parties.a@example.com")
        Membership.objects.create(user=user, company=company_a, role=role)
        return user

    return _make


@pytest.fixture
def accountant_a(member):
    return member(Role.ACCOUNTANT)


@pytest.fixture
def viewer_a(member):
    return member(Role.VIEWER)
