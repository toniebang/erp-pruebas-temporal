"""Registro de cambios de usuarios y accesos por cualquier vía (D-268)."""

import pytest
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.test import Client

from apps.core import password_reset
from apps.core.access_log import access_change
from apps.core.dashboard_access import set_dashboard_access
from apps.core.memberships import change_access
from apps.core.models import AccessEvent, AuditLog, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db
ADMIN = "admin.interno.test"


@pytest.fixture
def member(make_user, company_a):
    user = make_user("bea@example.com")
    return Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)


@pytest.fixture
def unmarked(admin_a, admin_b, member):
    """Como en producción: sin la marca que ponen las pruebas en la conexión (test.py)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.access_audited', '', true)")


def _company_log(company):
    with company_context(company):
        return list(
            AuditLog.objects.filter(object_type__in=["core.User", "core.Membership"]).order_by("pk")
        )


def _sql(statement, params):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


# ------------------------------------------------------------------------ SQL directo


def test_direct_role_change_reaches_both_logs(unmarked, member, company_a, company_b):
    before = AccessEvent.objects.count()
    _sql("UPDATE core_membership SET role = 'admin' WHERE id = %s", [member.pk])
    event = AccessEvent.objects.first()
    assert AccessEvent.objects.count() == before + 1
    assert (event.object_type, event.object_id, event.action) == (
        "core.Membership",
        member.pk,
        "update",
    )
    assert event.user_id == member.user_id and event.company_id == company_a.pk
    assert event.changes == {"role": ["viewer", "admin"]}
    assert event.source == "sql" and event.actor_id is None and event.db_role
    (row,) = _company_log(company_a)
    assert row.user is None and row.action == "update" and row.object_id == str(member.pk)
    assert row.changes == {
        "user": member.user_id,
        "role": ["viewer", "admin"],
        "source": "sql",
    }
    assert _company_log(company_b) == []


def test_account_changes_reach_only_companies_with_active_access(
    unmarked, member, company_a, company_b
):
    other = Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    User.objects.filter(pk=member.user_id).update(email="nueva@example.com")
    assert _company_log(company_a)[-1].changes == {
        "email": ["bea@example.com", "nueva@example.com"],
        "source": "sql",
    }
    assert _company_log(company_b)[-1].object_type == "core.User"
    Membership.objects.filter(pk=other.pk).update(is_active=False)
    seen = len(_company_log(company_b))
    User.objects.filter(pk=member.user_id).update(is_active=False)
    assert _company_log(company_a)[-1].changes["is_active"] == [True, False]
    assert len(_company_log(company_b)) == seen


def test_the_password_hash_is_never_copied(unmarked, member, company_a):
    hashed = make_password("Otra-contraseña-456")
    _sql("UPDATE core_user SET password = %s WHERE id = %s", [hashed, member.user_id])
    assert AccessEvent.objects.first().changes == {"password": "changed"}
    assert _company_log(company_a)[-1].changes == {"password": "changed", "source": "sql"}
    created = User.objects.create_user("carla@example.com", PASSWORD)
    changes = AccessEvent.objects.get(user_id=created.pk).changes
    assert changes["email"] == "carla@example.com" and "password" not in changes


def test_internal_permissions_stay_out_of_the_company_log(unmarked, member, company_a):
    User.objects.filter(pk=member.user_id).update(is_staff=True)
    assert AccessEvent.objects.first().changes == {"is_staff": [False, True]}
    assert _company_log(company_a) == []


def test_routine_writes_are_not_logged(unmarked, member):
    before = AccessEvent.objects.count()
    now = member.created_at
    User.objects.filter(pk=member.user_id).update(last_login=now)
    Membership.objects.filter(pk=member.pk).update(last_seen_at=now, last_login_at=now)
    member.save()  # todas las columnas, ninguna cambia
    assert AccessEvent.objects.count() == before


def test_moving_a_membership_shows_in_both_companies(unmarked, member, company_a, company_b):
    _sql("UPDATE core_membership SET company_id = %s WHERE id = %s", [company_b.pk, member.pk])
    event = AccessEvent.objects.first()
    assert event.changes == {"company_id": [company_a.pk, company_b.pk]}
    for company in (company_a, company_b):
        # Sin decir a cada una cuál es la otra.
        assert _company_log(company)[-1].changes == {"user": member.user_id, "source": "sql"}


def test_deleting_a_membership_leaves_its_trace(unmarked, member, company_a):
    pk, user_id = member.pk, member.user_id
    member.delete()
    event = AccessEvent.objects.first()
    assert (event.action, event.object_id, event.user_id) == ("delete", pk, user_id)
    row = _company_log(company_a)[-1]
    assert row.action == "delete" and row.changes["role"] == "viewer"


def test_the_active_company_is_kept(unmarked, member, company_a, company_b):
    with company_context(company_b):
        User.objects.filter(pk=member.user_id).update(full_name="Bea")
        assert AuditLog.objects.filter(company_id=company_a.pk).count() == 0  # sigue en B
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('app.company_id', true)")
            assert cursor.fetchone()[0] == str(company_b.pk)


# ------------------------------------------------------------------------ inalterable


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO core_accessevent (created_at, object_type, object_id, action, user_id, "
        "changes, source, db_role) VALUES (now(), 'x', 1, 'update', 1, '{}', 'app', 'x')",
        "UPDATE core_accessevent SET source = 'x'",
        "DELETE FROM core_accessevent",
        "TRUNCATE core_accessevent",
        "ALTER TABLE core_user DISABLE TRIGGER core_user_access_audit",
    ],
)
def test_the_application_cannot_forge_or_erase_events(member, statement):
    with pytest.raises(DatabaseError), transaction.atomic():
        _sql(statement, [])


# ------------------------------------------------------------------------- servicios


def test_services_do_not_repeat_their_own_audit(unmarked, member, admin_a, company_a):
    with company_context(company_a):
        change_access(actor=admin_a, membership_id=member.pk, role=Role.ACCOUNTANT)
    event = AccessEvent.objects.first()
    assert event.source == "app" and event.actor_id == admin_a.pk
    (row,) = _company_log(company_a)
    assert row.user == admin_a and "source" not in row.changes
    # La marca no se queda puesta: un cambio posterior sí llega a la empresa.
    Membership.objects.filter(pk=member.pk).update(role=Role.VIEWER)
    assert _company_log(company_a)[-1].changes["source"] == "sql"


def test_a_failed_change_leaves_nothing_marked(unmarked, member, company_a):
    with pytest.raises(RuntimeError), access_change("app", audited=True):
        raise RuntimeError
    Membership.objects.filter(pk=member.pk).update(role=Role.ACCOUNTANT)
    assert AccessEvent.objects.first().source == "sql"
    assert len(_company_log(company_a)) == 1


def test_password_reset_is_audited_once(unmarked, member, company_a):
    token = password_reset.make_token(member)
    password_reset.reset_password(
        company=company_a, token=token, password="Otra-contraseña-456", language="es"
    )
    assert AccessEvent.objects.first().source == "app"
    (row,) = _company_log(company_a)
    assert row.changes["password"] == "reset"


def test_password_change_reaches_the_other_companies(unmarked, member, company_a, company_b):
    Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    seen = len(_company_log(company_b))
    password_reset.reset_password(
        company=company_a,
        token=password_reset.make_token(member),
        password="Otra-contraseña-456",
        language="es",
    )
    (row,) = _company_log(company_a)
    assert row.changes["password"] == "reset"
    (other,) = _company_log(company_b)[seen:]
    assert other.changes == {"password": "changed", "source": "app"}  # sin nombrar a A


def test_a_reassigned_membership_names_both_people(unmarked, member, make_user, company_a):
    other = make_user("dora@example.com")
    _sql("UPDATE core_membership SET user_id = %s WHERE id = %s", [other.pk, member.pk])
    assert _company_log(company_a)[-1].changes["user"] == [member.user_id, other.pk]


def test_dashboard_access_is_audited_once(unmarked, member, admin_a, company_a):
    with company_context(company_a):
        set_dashboard_access(actor=admin_a, membership_id=member.pk, can_view_dashboard=True)
    assert len(_company_log(company_a)) == 1
    assert AccessEvent.objects.first().actor_id == admin_a.pk


def test_create_company_logs_the_first_admin(unmarked, member):
    call_command("create_company", "Nueva", subdomain="nueva-sl", admin_email=member.user.email)
    created = Membership.objects.get(user=member.user, company__subdomain="nueva-sl")
    # Sin el administrador temporal con el que conftest abre los ejercicios.
    log = _company_log(created.company)
    (row,) = [r for r in log if r.object_id == str(created.pk)]
    assert row.action == "create" and row.changes["source"] == "command"
    assert row.changes["role"] == "admin" and row.changes["user"] == member.user_id


def test_renewing_the_hash_at_login_is_not_a_password_change(unmarked, member, company_a, settings):
    settings.PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.PBKDF2PasswordHasher",
        "django.contrib.auth.hashers.MD5PasswordHasher",
    ]
    user = member.user
    assert not user.check_password("otra")
    assert user.check_password(PASSWORD)
    user.refresh_from_db()
    assert user.password.startswith("pbkdf2_") and user.check_password(PASSWORD)
    assert AccessEvent.objects.first().source == "rehash"
    assert _company_log(company_a) == []


# --------------------------------------------------------------------- admin de Django


@pytest.fixture
def staff_client(db):
    staff = User.objects.create_superuser("soporte@ohadaerp.test", PASSWORD)
    client = Client(HTTP_HOST=ADMIN)
    client.force_login(staff)
    client.staff = staff
    return client


@pytest.mark.urls("tests.urls_admin")
def test_django_admin_changes_name_the_staff_only_internally(
    staff_client, unmarked, member, company_a
):
    user = member.user
    url = f"/admin/core/user/{user.pk}/change/"
    form = staff_client.get(url).context["adminform"].form
    data = {k: "" if v is None else v for k, v in form.initial.items() if k != "password"}
    for name in ("last_login", "date_joined"):
        value = form.initial.get(name)
        data.pop(name, None)
        data[f"{name}_0"] = value.strftime("%Y-%m-%d") if value else ""
        data[f"{name}_1"] = value.strftime("%H:%M:%S") if value else ""
    data = {k: v for k, v in data.items() if v is not False}
    data["email"] = "corregido@example.com"
    response = staff_client.post(url, data)
    assert response.status_code == 302, response.context["errors"]
    event = AccessEvent.objects.first()
    assert event.source == "admin" and event.actor_id == staff_client.staff.pk
    row = _company_log(company_a)[-1]
    assert row.user is None  # la empresa ve el origen, no a la persona de soporte
    assert row.changes == {
        "email": ["bea@example.com", "corregido@example.com"],
        "source": "admin",
    }


@pytest.mark.urls("tests.urls_admin")
def test_django_admin_password_change_is_logged(staff_client, unmarked, member, company_a):
    response = staff_client.post(
        f"/admin/core/user/{member.user_id}/password/",
        {
            "password1": "Otra-contraseña-456",
            "password2": "Otra-contraseña-456",
            "usable_password": "true",
        },
    )
    assert response.status_code == 302
    event = AccessEvent.objects.first()
    assert event.source == "admin" and event.actor_id == staff_client.staff.pk
    assert _company_log(company_a)[-1].changes == {"password": "changed", "source": "admin"}


@pytest.mark.urls("tests.urls_admin")
def test_django_admin_shows_the_log_read_only(staff_client, member):
    assert staff_client.get("/admin/core/accessevent/").status_code == 200
    event = AccessEvent.objects.first()
    assert staff_client.get(f"/admin/core/accessevent/{event.pk}/change/").status_code == 200
    assert staff_client.get("/admin/core/accessevent/add/").status_code == 403
    assert staff_client.post(f"/admin/core/accessevent/{event.pk}/delete/").status_code == 403
