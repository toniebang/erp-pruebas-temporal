import pytest
from django.db import IntegrityError, transaction

from apps.core.models import Company, Currency, Membership, Role, User

pytestmark = pytest.mark.django_db


def test_create_user_normalizes_email_to_lowercase():
    user = User.objects.create_user("Ana.Obiang@Example.COM", "x")
    assert user.email == "ana.obiang@example.com"


def test_create_user_requires_email():
    with pytest.raises(ValueError):
        User.objects.create_user("", "x")


def test_user_password_is_stored_hashed():
    user = User.objects.create_user("a@example.com", "secreto-largo-123")
    assert user.password != "secreto-largo-123"
    assert user.check_password("secreto-largo-123")


def test_user_email_is_unique():
    User.objects.create_user("a@example.com", "x")
    with pytest.raises(IntegrityError):
        User.objects.create_user("a@example.com", "y")


def test_company_base_currency_defaults_to_xaf():
    assert Company.all_objects.create(name="X").base_currency == Currency.XAF


def test_company_rejects_unknown_currency_in_database():
    with pytest.raises(IntegrityError):
        Company.all_objects.create(name="X", base_currency="GBP")


def test_membership_is_unique_per_user_and_company(admin_a, company_a):
    with pytest.raises(IntegrityError):
        Membership.objects.create(user=admin_a, company=company_a, role=Role.VIEWER)


def test_membership_rejects_unknown_role_in_database(make_user, company_a):
    user = make_user("x@example.com")
    with pytest.raises(IntegrityError), transaction.atomic():
        Membership.objects.create(user=user, company=company_a, role="owner")
