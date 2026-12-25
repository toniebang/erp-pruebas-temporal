"""Dos inicios de sesión a la vez con el mismo código: solo entra uno.

Datos confirmados con nombre único, como ``tests/accounting/test_concurrency.py``; la 2FA
se borra al terminar para no estorbar a las pruebas que cuentan filas."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection, transaction

from apps.core import two_factor
from apps.core.models import Company, Membership, Role, TwoFactor, User
from apps.core.tenancy import company_context

from .conftest import TenantAPIClient, company_host


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@pytest.fixture
def enrolled(django_db_setup, django_db_blocker):
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        company = Company.all_objects.create(name=f"Dos pasos {tag}")
        user = User.objects.create_user(f"dos-pasos-{tag}@example.com", "x")
        member = Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company), transaction.atomic():
            secret = two_factor.begin_setup(member, verified=False)["secret"]
            code = two_factor.totp(secret, two_factor.current_step())
            recovery = two_factor.confirm_setup(member, code)
        # El código de la confirmación está gastado: se libera para usarlo en la prueba.
        TwoFactor.objects.filter(membership=member).update(last_used_step=None)
        yield company, user, member, secret, recovery
        TwoFactor.objects.filter(membership=member).delete()


@pytest.mark.parametrize("kind", ["app", "recovery"])
def test_two_simultaneous_logins_cannot_share_a_code(kind, enrolled):
    company, user, member, secret, recovery = enrolled
    code = two_factor.totp(secret, two_factor.current_step()) if kind == "app" else recovery[0]
    challenge = two_factor.make_challenge(member, user)
    barrier = threading.Barrier(2)

    def enter(_):
        try:
            client = TenantAPIClient(HTTP_HOST=company_host(company))
            barrier.wait(timeout=10)
            body = {"challenge": challenge, "code": code}
            return client.post("/api/auth/login/verify/", body, format="json").status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(enter, range(2), timeout=30)) == [200, 401]
