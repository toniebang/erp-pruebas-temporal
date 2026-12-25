"""Acceso al dashboard y actividad: arreglos de la revisión de seguridad (función C).

- M2: la actividad solo recorre los últimos ``ACTIVITY_WINDOW_DAYS`` días, con el tiempo
  máximo por sentencia de los informes y 503 como ellos si se supera.
- B2: el email del autor solo si sigue siendo miembro activo de la empresa.
- B3: rol, estado y acceso al dashboard de solo lectura en el admin de Django.
- B5 (cursor de la lista blanca): en ``test_dashboard_access_attacks.py``.
"""

import datetime

import pytest
from django.conf import settings as django_settings
from django.contrib.admin.sites import site
from django.db import connection
from django.test import Client, RequestFactory
from django.utils import timezone

from apps.core import dashboard_activity
from apps.core.admin import MembershipInline
from apps.core.dashboard_activity import ACTIVITY_WINDOW_DAYS
from apps.core.models import Company, Membership, Role, User

from .test_dashboard_access_attacks import _log

pytestmark = pytest.mark.django_db

ACTIVITY = "/api/dashboard/activity/"


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def ana(make_user, company_a):
    return Membership.objects.create(
        user=make_user("ana@example.com", full_name="Ana"), company=company_a, role=Role.ACCOUNTANT
    )


# ------------------------------------------------------------------- M2: ventana y tiempo


def test_activity_window_skips_old_audit_rows(api, company_a, ana):
    now = timezone.now()
    recent = _log(
        company_a,
        ana.user,
        "accounting.Account",
        "create",
        {"code": "1"},
        created_at=now - datetime.timedelta(days=ACTIVITY_WINDOW_DAYS - 1),
    )
    _log(
        company_a,
        ana.user,
        "accounting.Account",
        "create",
        {"code": "2"},
        created_at=now - datetime.timedelta(days=ACTIVITY_WINDOW_DAYS + 1),
    )
    body = api.get(ACTIVITY).json()
    assert [r["id"] for r in body["results"]] == [recent]
    assert body["next_before"] is None


def test_cursor_older_than_the_window_gives_an_empty_page(api, company_a, ana):
    old = _log(
        company_a,
        ana.user,
        "accounting.Account",
        "create",
        {"code": "1"},
        created_at=timezone.now() - datetime.timedelta(days=ACTIVITY_WINDOW_DAYS + 5),
    )
    response = api.get(ACTIVITY, {"before": old})
    assert response.status_code == 200
    assert response.json() == {"results": [], "next_before": None}


def test_activity_runs_with_the_report_statement_timeout(api, monkeypatch, ana):
    seen = []
    original = dashboard_activity.recent_activity

    def spy(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SHOW statement_timeout")
            seen.append(cursor.fetchone()[0])
        return original(**kwargs)

    monkeypatch.setattr(dashboard_activity, "recent_activity", spy)
    assert api.get(ACTIVITY).status_code == 200
    assert seen == [django_settings.REPORT_STATEMENT_TIMEOUT]


def test_activity_timeout_gives_503_like_the_reports(api, settings, monkeypatch, ana):
    settings.REPORT_STATEMENT_TIMEOUT = "50ms"

    def slow(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_sleep(2)")

    monkeypatch.setattr(dashboard_activity, "recent_activity", slow)
    response = api.get(ACTIVITY)
    assert response.status_code == 503
    assert response.json() == {"detail": dashboard_activity.ACTIVITY_TIMEOUT_MESSAGE}
    assert response["Retry-After"] == "60"
    # La transacción de quien llama sigue usable y con el tiempo general.
    with connection.cursor() as cursor:
        cursor.execute("SHOW statement_timeout")
        assert cursor.fetchone()[0] == django_settings.DB_STATEMENT_TIMEOUT
    settings.REPORT_STATEMENT_TIMEOUT = "15s"
    monkeypatch.undo()
    assert api.get(ACTIVITY).status_code == 200


# ------------------------------------------------------------------- B2: email


def _author(api, row_id):
    rows = api.get(ACTIVITY).json()["results"]
    return next(r["user"] for r in rows if r["id"] == row_id)


def test_email_only_while_active_member(api, company_a, company_b, ana, make_user):
    row = _log(company_a, ana.user, "accounting.Account", "create", {"code": "1"})
    assert _author(api, row) == {"id": ana.user_id, "full_name": "Ana", "email": "ana@example.com"}
    ana.is_active = False
    ana.save(update_fields=["is_active"])
    # Ser miembro activo de OTRA empresa no cuenta.
    Membership.objects.create(user=ana.user, company=company_b, role=Role.ADMIN)
    assert _author(api, row) == {"id": ana.user_id, "full_name": "Ana", "email": None}
    response = api.get(ACTIVITY)
    assert b"ana@example.com" not in response.content


def test_former_member_without_name_has_neither(api, company_a, make_user):
    user = make_user("sin.nombre@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.VIEWER, is_active=False)
    row = _log(company_a, user, "accounting.Account", "create", {"code": "1"})
    assert _author(api, row) == {"id": user.pk, "full_name": "", "email": None}


def test_user_without_membership_row_has_no_email(api, company_a, make_user):
    user = make_user("nunca@example.com", full_name="Nunca")
    row = _log(company_a, user, "accounting.Account", "create", {"code": "1"})
    assert _author(api, row)["email"] is None


# ------------------------------------------------------------------- B3: admin de Django


def test_membership_inline_is_read_only_for_access_fields():
    request = RequestFactory().get("/admin/core/company/1/change/")
    request.user = User(is_staff=True, is_superuser=True)
    inline = MembershipInline(Company, site)
    readonly = set(inline.get_readonly_fields(request))
    assert {"user", "role", "is_active", "can_view_dashboard"} <= readonly
    assert inline.has_change_permission(request) is False
    assert inline.has_add_permission(request) is False
    assert inline.has_delete_permission(request) is False


@pytest.mark.urls("tests.urls_admin")
def test_admin_change_page_has_no_inputs_for_access_fields(company_a, admin_a):
    superuser = User.objects.create_superuser("jefe@example.com", "x" * 16)
    client = Client(HTTP_HOST="admin.interno.test")
    client.force_login(superuser)
    response = client.get(f"/admin/core/company/{company_a.pk}/change/")
    assert response.status_code == 200
    content = response.content.decode()
    assert "memberships-0-id" in content or "membership_set-0-id" in content
    assert admin_a.email in content
    for field in ("user", "role", "is_active", "can_view_dashboard"):
        assert f'-0-{field}"' not in content
