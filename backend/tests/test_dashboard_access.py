"""Dashboard de Inicio (función C, sesión C2): permiso por membresía y actividad.

- PATCH /api/memberships/<id>/dashboard-access/: solo administradores, con auditoría.
- El permiso se pierde al retirar el acceso y se revisa al cambiar el rol.
- GET /api/dashboard/activity/: solo administradores (P-C1); actividad de los DEMÁS
  usuarios, sin acciones propias, sin cambios de accesos y sin datos sensibles.
"""

import pytest

from apps.core.dashboard_activity import ACTIVITY_PAGE_SIZE
from apps.core.memberships import change_access
from apps.core.models import AuditAction, AuditLog, Membership, Role
from apps.core.tenancy import company_context

from .accounting.helpers import line, malabo_today, post

pytestmark = pytest.mark.django_db

ACTIVITY = "/api/dashboard/activity/"


def access_url(membership_id):
    return f"/api/memberships/{membership_id}/dashboard-access/"


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def member(make_user, company_a):
    return Membership.objects.create(
        user=make_user("member@example.com", full_name="Ana Pérez"),
        company=company_a,
        role=Role.ACCOUNTANT,
    )


# ------------------------------------------------------------------- permiso


def test_admin_grants_and_revokes_with_audit(api, admin_a, company_a, member):
    response = api.patch(access_url(member.pk), {"can_view_dashboard": True}, format="json")
    assert response.status_code == 200, response.content
    assert response.json()["can_view_dashboard"] is True
    member.refresh_from_db()
    assert member.can_view_dashboard is True
    response = api.patch(access_url(member.pk), {"can_view_dashboard": False}, format="json")
    assert response.json()["can_view_dashboard"] is False
    with company_context(company_a):
        logs = list(
            AuditLog.objects.filter(
                object_type="core.Membership", object_id=str(member.pk)
            ).order_by("id")
        )
    assert [log.changes for log in logs] == [
        {"can_view_dashboard": [False, True], "user": member.user_id},
        {"can_view_dashboard": [True, False], "user": member.user_id},
    ]
    assert all(log.user_id == admin_a.pk and log.action == AuditAction.UPDATE for log in logs)
    # Sin cambio: no deja otro registro.
    api.patch(access_url(member.pk), {"can_view_dashboard": False}, format="json")
    with company_context(company_a):
        assert AuditLog.objects.filter(object_type="core.Membership").count() == 2


def test_member_list_shows_the_flag(api, member):
    Membership.objects.filter(pk=member.pk).update(can_view_dashboard=True)
    rows = {r["id"]: r for r in api.get("/api/memberships/").json()["results"]}
    assert rows[member.pk]["can_view_dashboard"] is True


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_only_admins_change_access(role, client_for, company_a, member, make_user):
    user = make_user(f"other-{role}@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    client = client_for(user, company_a)
    response = client.patch(access_url(member.pk), {"can_view_dashboard": True}, format="json")
    assert response.status_code == 403
    member.refresh_from_db()
    assert member.can_view_dashboard is False


def test_admin_target_is_rejected(api, admin_a, company_a):
    own = Membership.objects.get(user=admin_a, company=company_a)
    response = api.patch(access_url(own.pk), {"can_view_dashboard": True}, format="json")
    assert response.status_code == 400
    assert response.json()["code"] == "admin_always_has_dashboard"


def test_membership_of_another_company_is_404(api, make_user, company_b):
    other = Membership.objects.create(
        user=make_user("b@example.com"), company=company_b, role=Role.VIEWER
    )
    response = api.patch(access_url(other.pk), {"can_view_dashboard": True}, format="json")
    assert response.status_code == 404
    other.refresh_from_db()
    assert other.can_view_dashboard is False
    assert (
        api.patch(access_url(2**63), {"can_view_dashboard": True}, format="json").status_code == 404
    )


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"can_view_dashboard": "true"},
        {"can_view_dashboard": 1},
        {"can_view_dashboard": True, "role": "admin"},
    ],
)
def test_strict_body(api, member, body):
    assert api.patch(access_url(member.pk), body, format="json").status_code == 400
    member.refresh_from_db()
    assert member.can_view_dashboard is False and member.role == Role.ACCOUNTANT


def test_other_methods_are_403(api, member):
    assert api.get(access_url(member.pk)).status_code == 403
    assert api.post(access_url(member.pk), {}, format="json").status_code == 403
    assert api.delete(access_url(member.pk)).status_code == 403


def test_access_lost_when_removed_and_reviewed_on_role_change(admin_a, company_a, member):
    Membership.objects.filter(pk=member.pk).update(can_view_dashboard=True)
    with company_context(company_a):
        change_access(actor=admin_a, membership_id=member.pk, role=Role.VIEWER)
    member.refresh_from_db()
    assert member.can_view_dashboard is True  # entre contador y consulta se conserva
    with company_context(company_a):
        change_access(actor=admin_a, membership_id=member.pk, role=Role.ADMIN)
    member.refresh_from_db()
    assert member.can_view_dashboard is False
    with company_context(company_a):
        change_access(actor=admin_a, membership_id=member.pk, role=Role.ACCOUNTANT)
    member.refresh_from_db()
    assert member.role == Role.ACCOUNTANT and member.can_view_dashboard is False  # sin acceso
    Membership.objects.filter(pk=member.pk).update(can_view_dashboard=True)
    with company_context(company_a):
        change_access(actor=admin_a, membership_id=member.pk, role=None)
        log = AuditLog.objects.filter(object_type="core.Membership").latest("id")
    member.refresh_from_db()
    assert member.is_active is False and member.can_view_dashboard is False
    assert log.changes["can_view_dashboard"] == [True, False]


# ------------------------------------------------------------------- actividad


def _accounts(company, user):
    from apps.accounting import services

    with company_context(company):
        return (
            services.create_account(code="5211", name="Banco", user=user),
            services.create_account(code="7011", name="Ventas", user=user),
        )


def test_activity_shows_others_without_own_actions_or_sensitive_data(
    api, admin_a, company_a, member, make_user
):
    bank, sales = _accounts(company_a, member.user)  # 2 altas de cuentas de Ana
    with company_context(company_a):
        today = malabo_today()
        entry = post(
            member.user,
            [line(bank, debit="987654"), line(sales, credit="987654")],
            date=today,
            description="Concepto interno muy confidencial",
        )
        post(admin_a, [line(bank, debit="5"), line(sales, credit="5")], date=today)  # propio
    # Otro administrador cambia el rol de Ana: es un cambio de accesos, no sale.
    other_admin = make_user("admin2.a@example.com")
    Membership.objects.create(user=other_admin, company=company_a, role=Role.ADMIN)
    with company_context(company_a):
        change_access(actor=other_admin, membership_id=member.pk, role=Role.VIEWER)
    response = api.get(ACTIVITY)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["next_before"] is None
    rows = body["results"]
    assert [r["object_type"] for r in rows] == ["journal_entry", "account", "account"]
    first = rows[0]
    assert first == {
        "id": first["id"],
        "user": {"id": member.user_id, "full_name": "Ana Pérez", "email": "member@example.com"},
        "action": "create",
        "object_type": "journal_entry",
        "object_id": entry.pk,
        "reference": entry.number,
        "status": None,
        "created_at": first["created_at"],
    }
    assert {r["reference"] for r in rows[1:]} == {"5211", "7011"}
    content = response.content
    assert b"987654" not in content
    assert b"confidencial" not in content
    assert b"admin2.a@example.com" not in content
    assert all(r["user"]["id"] != admin_a.pk for r in rows)


def test_activity_pagination_by_cursor(api, company_a, member):
    from apps.accounting import services

    total = ACTIVITY_PAGE_SIZE + 5
    with company_context(company_a):
        for i in range(total):
            services.create_account(code=f"60{i:02d}", name=f"Cuenta {i}", user=member.user)
    first = api.get(ACTIVITY).json()
    assert len(first["results"]) == ACTIVITY_PAGE_SIZE
    assert first["next_before"] == first["results"][-1]["id"]
    second = api.get(ACTIVITY, {"before": first["next_before"]}).json()
    assert len(second["results"]) == 5
    assert second["next_before"] is None
    ids = [r["id"] for r in first["results"] + second["results"]]
    assert len(set(ids)) == total
    assert ids == sorted(ids, reverse=True)


def test_activity_rejects_bad_cursor(api, company_b, audit_rows):
    _, row_b = audit_rows
    assert api.get(ACTIVITY, {"before": row_b.pk}).status_code == 400  # de otra empresa
    assert api.get(ACTIVITY, {"before": "abc"}).status_code == 400
    assert api.get(ACTIVITY, {"before": "0"}).status_code == 400
    assert api.get(ACTIVITY, {"page": "2"}).status_code == 400


def test_activity_isolated_by_company(api, client_for, company_b, admin_b, make_user):
    user_b = make_user("contable.b@example.com")
    Membership.objects.create(user=user_b, company=company_b, role=Role.ACCOUNTANT)
    _accounts(company_b, user_b)
    assert api.get(ACTIVITY).json()["results"] == []
    assert len(client_for(admin_b, company_b).get(ACTIVITY).json()["results"]) == 2


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_activity_only_for_admins(role, client_for, company_a, member):
    member.role = role
    member.can_view_dashboard = True
    member.save()
    assert client_for(member.user, company_a).get(ACTIVITY).status_code == 403
