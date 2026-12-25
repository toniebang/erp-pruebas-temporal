import threading
import uuid

import pytest
from django.db import connection
from rest_framework.test import APIClient
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.core.exceptions import DomainError
from apps.core.memberships import change_access
from apps.core.models import AuditLog, Company, Membership, Role, User
from apps.core.tenancy import company_context

from .accounting.test_concurrency import _in_thread, _join
from .conftest import PASSWORD, company_host
from .test_subdomain_auth import REFRESH, _cookie_post, _login_refresh

URL = "/api/memberships/"


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def member(make_user, company_a):
    return Membership.objects.create(
        user=make_user("member@example.com"), company=company_a, role=Role.VIEWER
    )


def test_list_and_last_login_only_in_this_company(
    api, member, company_a, company_b, admin_b, client_for
):
    other = Membership.objects.create(user=member.user, company=company_b, role=Role.ACCOUNTANT)
    assert api.get(URL + "?company=2").status_code == 400
    assert api.get(URL + "?page=1&page=2").status_code == 400
    login = APIClient(HTTP_HOST=company_host(company_a))
    body = {"email": member.user.email, "password": PASSWORD}
    assert login.post("/api/auth/login/", body, format="json").status_code == 200
    rows = api.get(URL).json()["results"]
    assert len(rows) == 2
    assert rows[1]["id"] == member.pk
    assert rows[1]["last_login_at"]
    assert set(rows[1]) == {
        "id",
        "email",
        "full_name",
        "role",
        "last_login_at",
        "user_is_active",
        "can_view_dashboard",
        "two_factor_enabled",
        "last_seen_at",
        "has_open_session",
    }
    assert rows[1]["has_open_session"] is True  # el login de arriba
    other_rows = client_for(admin_b, company_b).get(URL).json()["results"]
    assert other_rows[1]["id"] == other.pk
    assert other_rows[1]["last_login_at"] is None


def test_search_by_name_or_email_only_in_this_company(api, member, make_user, company_a, company_b):
    member.user.full_name = "Bea Obiang"
    member.user.save()
    outsider = make_user("bea.fuera@example.com", full_name="Bea Fuera")
    Membership.objects.create(user=outsider, company=company_b, role=Role.VIEWER)

    def found(term):
        return [row["id"] for row in api.get(URL, {"search": term}).json()["results"]]

    assert found("obiang") == found("MEMBER@") == found("bea") == [member.pk]
    assert found("fuera") == []
    assert api.get(URL, {"search": "x" * 201}).status_code == 400
    assert api.get(URL, {"search": "a\x00"}).status_code == 400


@pytest.mark.parametrize("role", [Role.VIEWER, Role.ACCOUNTANT])
def test_only_admin(role, member, client_for, company_a):
    member.role = role
    member.save()
    client = client_for(member.user, company_a)
    url = f"{URL}{member.pk}/"
    assert client.get(URL).status_code == 403
    assert client.patch(url, {"role": "admin"}, format="json").status_code == 403
    assert client.delete(url).status_code == 403


def test_foreign_member_hidden(api, admin_b):
    url = f"{URL}{Membership.objects.get(user=admin_b).pk}/"
    assert api.patch(url, {"role": "viewer"}, format="json").status_code == 404
    assert api.delete(url).status_code == 404


def test_changes_are_scoped_audited_and_immediate(
    api, member, admin_a, company_a, company_b, client_for
):
    other = Membership.objects.create(user=member.user, company=company_b, role=Role.ADMIN)
    client = client_for(member.user, company_a)
    url = f"{URL}{member.pk}/"
    for body in ({"role": "owner"}, {"role": "viewer", "company": 1}, {}):
        assert api.patch(url, body, format="json").status_code == 400
    for _ in range(2):
        assert api.patch(url, {"role": "admin"}, format="json").status_code == 200
    assert client.get(URL).status_code == 200
    assert api.delete(url).status_code == 204
    assert api.delete(url).status_code == 404
    assert client.get("/api/me/").status_code == 403
    assert api.get(URL).json()["count"] == 1
    assert client_for(member.user, company_b).get(URL).status_code == 200
    member.refresh_from_db()
    other.refresh_from_db()
    assert not member.is_active and other.is_active
    with company_context(company_a):
        records = AuditLog.objects.filter(
            object_type="core.Membership", object_id=str(member.pk), user=admin_a
        ).order_by("id")
        assert list(records.values_list("changes", flat=True)) == [
            {"role": ["viewer", "admin"]},
            {"is_active": [True, False], "role": ["admin", "admin"]},
        ]


def test_cannot_lose_last_admin(api, admin_a, member):
    url = f"{URL}{Membership.objects.get(user=admin_a).pk}/"
    member.role = Role.ADMIN
    member.save()
    member.user.is_active = False
    member.user.save()
    assert api.patch(url, {"role": "viewer"}, format="json").json()["code"] == "last_admin"
    assert api.delete(url).json()["code"] == "last_admin"
    member.user.is_active = True
    member.user.save()
    assert api.delete(url).status_code == 204


def test_inactive_user_is_listed_and_removable(api, member):
    member.user.is_active = False
    member.user.save()
    rows = {row["id"]: row for row in api.get(URL).json()["results"]}
    assert rows[member.pk]["user_is_active"] is False
    assert api.delete(f"{URL}{member.pk}/").status_code == 204
    member.refresh_from_db()
    assert not member.is_active


def test_removal_revokes_only_that_company_sessions(member, company_a, company_b, api):
    Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    hosts = [company_host(company) for company in (company_a, company_b)]
    raw = [_login_refresh(host, member.user.email) for host in hosts]
    assert api.delete(f"{URL}{member.pk}/").status_code == 204
    revoked = BlacklistedToken.objects.filter(token__user=member.user)
    assert [token_backend.decode(t.token.token, verify=False)["cid"] for t in revoked] == [
        company_a.pk
    ]
    assert _cookie_post(REFRESH, hosts[1], raw[1]).status_code == 200
    # Aunque se reactive la membresía (p. ej. desde el admin de Django), la cookie
    # antigua ya no sirve: hay que volver a iniciar sesión.
    Membership.objects.filter(pk=member.pk).update(is_active=True)
    assert _cookie_post(REFRESH, hosts[0], raw[0]).status_code == 401


def test_removal_also_revokes_refresh_without_company_claim(member, company_b, api):
    """Refresh guardados sin ``cid`` (antes de la corrección de ``get_token``): no se sabe
    de qué empresa son y se revocan por precaución (revisión B2). Los de otra empresa no."""
    from rest_framework_simplejwt.tokens import RefreshToken

    from apps.core.authentication import COMPANY_CLAIM

    legacy = RefreshToken.for_user(member.user)  # se guarda sin cid
    other = RefreshToken.for_user(member.user)
    other[COMPANY_CLAIM] = company_b.pk
    OutstandingToken.objects.filter(jti=other["jti"]).update(token=str(other))
    assert api.delete(f"{URL}{member.pk}/").status_code == 204
    revoked = set(
        BlacklistedToken.objects.filter(token__user=member.user).values_list(
            "token__jti", flat=True
        )
    )
    assert legacy["jti"] in revoked
    assert other["jti"] not in revoked


def test_errors_do_not_lock_the_company(api, admin_a, member, monkeypatch):
    def no_lock(*args, **kwargs):
        raise AssertionError("bloqueo de empresa tomado en un error previsible")

    monkeypatch.setattr(Company.objects, "select_for_update", no_lock)
    admin_url = f"{URL}{Membership.objects.get(user=admin_a).pk}/"
    assert api.patch(f"{URL}999999/", {"role": "viewer"}, format="json").status_code == 404
    assert api.delete(f"{URL}{10**30}/").status_code == 404
    assert api.delete(admin_url).json()["code"] == "last_admin"
    assert api.patch(admin_url, {"role": "admin"}, format="json").status_code == 200


def test_audit_failure_rolls_back_role(admin_a, company_a, member, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("auditoría no disponible")

    monkeypatch.setattr("apps.core.audit.record", fail)
    with company_context(company_a), pytest.raises(RuntimeError, match="auditoría"):
        change_access(actor=admin_a, membership_id=member.pk, role=Role.ADMIN)
    member.refresh_from_db()
    assert member.role == Role.VIEWER


def test_concurrent_admin_departures(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        assert connection.settings_dict["NAME"].startswith("test_")
        tag = uuid.uuid4().hex[:12]
        company = Company.all_objects.create(name=tag, subdomain=f"members-{tag}")
        members = [
            Membership.objects.create(
                company=company,
                role=Role.ADMIN,
                user=User.objects.create_user(f"{tag}-{i}@example.com"),
            )
            for i in range(2)
        ]
        barrier = threading.Barrier(2, timeout=10)

        def leave(member):
            with company_context(company):
                barrier.wait()
                try:
                    change_access(actor=member.user, membership_id=member.pk, role=None)
                except DomainError as exc:
                    return exc.code
                return "removed"

        first, a = _in_thread(lambda: leave(members[0]))
        second, b = _in_thread(lambda: leave(members[1]))
        _join(first, second)
        assert "error" not in a and "error" not in b, (a, b)
        assert {a["value"], b["value"]} == {"removed", "last_admin"}
        assert Membership.objects.filter(company=company, is_active=True).count() == 1
