"""Pruebas de ataque del acceso al dashboard y de la columna de actividad (función C).
Complementa ``test_dashboard_access.py``.

- Actividad: lista blanca (tipos y acciones), sin acciones del sistema ni propias, sin
  datos sensibles de ``changes`` aunque los traiga el registro, referencias en JSON
  ocultas; paginación por cursor con fechas desordenadas respecto al id y con registros
  nuevos llegando entre páginas.
- PATCH de acceso: miembros inactivos, ids hostiles, auditoría exacta.
- Concurrencia real (hilos con su conexión, datos confirmados): concesiones simultáneas
  dejan un solo registro de auditoría; una concesión frente a un ascenso a administrador
  nunca deja un administrador con la marca; una concesión frente a la pérdida del rol de
  administrador del actor no se aplica.
"""

import datetime
import json
import threading
import uuid

import pytest
from django.db import connection
from django.utils import timezone

from apps.core.dashboard_access import set_dashboard_access
from apps.core.dashboard_activity import ACTIVITY_PAGE_SIZE
from apps.core.exceptions import DomainError, NotAuthorizedError
from apps.core.memberships import change_access
from apps.core.models import AuditLog, Company, Membership, Role, User
from apps.core.tenancy import company_context

from .accounting.test_concurrency import TIMEOUT, _in_thread, _join

ACTIVITY = "/api/dashboard/activity/"


def access_url(membership_id):
    return f"/api/memberships/{membership_id}/dashboard-access/"


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


@pytest.fixture
def ana(db, make_user, company_a):
    return Membership.objects.create(
        user=make_user("ana@example.com", full_name="Ana"), company=company_a, role=Role.ACCOUNTANT
    )


def _log(company, user, object_type, action, changes=None, object_id="1", created_at=None):
    """Registro de auditoría por SQL directo (para fijar ``created_at``)."""
    with company_context(company), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO core_auditlog "
            "(company_id, user_id, action, object_type, object_id, changes, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb, COALESCE(%s, now())) RETURNING id",
            [
                company.pk,
                None if user is None else user.pk,
                action,
                object_type,
                object_id,
                json.dumps(changes or {}),
                created_at,
            ],
        )
        return cursor.fetchone()[0]


# ------------------------------------------------------------------- actividad


@pytest.mark.django_db
def test_activity_whitelist_excludes_other_types_actions_and_system_rows(
    api, company_a, ana, admin_a
):
    user = ana.user
    shown = _log(company_a, user, "accounting.JournalEntry", "create", {"number": "OD-1"})
    for object_type, action in [
        ("core.Membership", "update"),
        ("core.Invitation", "create"),
        ("core.Company", "update"),
        ("accounting.JournalEntry", "delete"),
        ("accounting.JournalEntry", "export"),
        ("core.Company", "export"),
        ("accounting.FiscalYear", "update"),
        ("invoicing.Invoice", "reverse"),
        ("accounting.Account", "load_template"),
        ("evil.Model", "create"),
    ]:
        _log(company_a, user, object_type, action, {"number": "SECRETO"})
    _log(company_a, None, "accounting.JournalEntry", "create", {"number": "SISTEMA"})
    _log(company_a, admin_a, "accounting.JournalEntry", "create", {"number": "PROPIO"})
    response = api.get(ACTIVITY)
    assert response.status_code == 200
    assert [r["id"] for r in response.json()["results"]] == [shown]
    for word in (b"SECRETO", b"SISTEMA", b"PROPIO"):
        assert word not in response.content


@pytest.mark.django_db
def test_activity_never_exposes_sensitive_changes(api, company_a, ana):
    sensitive = {
        "number": "FV-2026-000012",
        "total": "987654321",
        "lines": [{"debit": "555444333"}],
        "customer_email": "cliente.secreto@example.com",
        "notes": "observacion interna",
        "password": "hunter2",
        "tax_id": "NIF-PRIVADO",
    }
    _log(company_a, ana.user, "invoicing.Invoice", "issue", sensitive, object_id="12")
    response = api.get(ACTIVITY)
    row = response.json()["results"][0]
    assert row["reference"] == "FV-2026-000012"
    assert row["object_id"] == 12
    for word in (b"987654321", b"555444333", b"cliente.secreto", b"interna", b"hunter2", b"NIF"):
        assert word not in response.content
    assert set(row) == {
        "id",
        "user",
        "action",
        "object_type",
        "object_id",
        "reference",
        "status",
        "created_at",
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "object_type, action, changes, object_id, reference, object_id_out",
    [
        # Modificación con [anterior, nuevo]: no se muestra.
        ("invoicing.Invoice", "update", {"number": ["A", "B"]}, "3", None, 3),
        ("accounting.Account", "update", {"code": ["601", "602"]}, "4", None, 4),
        # Número que es un objeto JSON: tampoco.
        ("invoicing.Invoice", "create", {"number": {"x": 1}}, "5", None, 5),
        # Borrador sin número.
        ("invoicing.PurchaseInvoice", "create", {}, "6", None, 6),
        # id no numérico.
        ("parties.Party", "create", {"code": "C001"}, "abc", "C001", None),
        ("accounting.FiscalYear", "create", {"start_date": "2026-01-01"}, "7", None, 7),
        ("accounting.AccountingPeriod", "update", {"start_date": "2026-03-01"}, "8", "2026-03", 8),
    ],
)
def test_activity_reference_edge_cases(
    api, company_a, ana, object_type, action, changes, object_id, reference, object_id_out
):
    _log(company_a, ana.user, object_type, action, changes, object_id=object_id)
    row = api.get(ACTIVITY).json()["results"][0]
    assert row["reference"] == reference
    assert row["object_id"] == object_id_out


@pytest.mark.django_db
def test_period_status_is_only_the_new_status(api, company_a, ana):
    _log(
        company_a,
        ana.user,
        "accounting.AccountingPeriod",
        "update",
        {"status": ["open", "closed"], "start_date": "2026-02-01"},
    )
    _log(company_a, ana.user, "accounting.JournalEntry", "create", {"status": ["x", "closed"]})
    rows = api.get(ACTIVITY).json()["results"]
    assert [r["status"] for r in rows] == [None, "closed"]


@pytest.mark.django_db
def test_cursor_pagination_follows_created_at_not_id(api, company_a, ana):
    """Registros cuyo orden de fecha no coincide con el de id (relojes, cargas): las
    páginas siguen (-created_at, -id), sin repetir ni saltar ninguno."""
    base = timezone.now() - datetime.timedelta(days=1)
    total = ACTIVITY_PAGE_SIZE * 2 + 3
    expected = []
    for i in range(total):
        # Fechas en zigzag y varios empates exactos (i // 3).
        at = base + datetime.timedelta(seconds=((i * 7) % 11) * 10 + (i // 3) % 2)
        row_id = _log(
            company_a, ana.user, "accounting.Account", "create", {"code": str(i)}, created_at=at
        )
        expected.append((at, row_id))
    expected.sort(reverse=True)
    seen, before = [], None
    for _ in range(10):
        params = {} if before is None else {"before": before}
        page = api.get(ACTIVITY, params).json()
        seen += [r["id"] for r in page["results"]]
        before = page["next_before"]
        if before is None:
            break
    assert seen == [row_id for _, row_id in expected]


@pytest.mark.django_db
def test_new_rows_between_pages_are_neither_repeated_nor_skipped(api, company_a, ana):
    first_ids = [
        _log(company_a, ana.user, "accounting.Account", "create", {"code": str(i)})
        for i in range(ACTIVITY_PAGE_SIZE + 4)
    ]
    first = api.get(ACTIVITY).json()
    # Llegan registros nuevos (más recientes) mientras el usuario lee.
    later = timezone.now() + datetime.timedelta(minutes=5)
    for i in range(3):
        changes = {"code": f"n{i}"}
        _log(company_a, ana.user, "accounting.Account", "create", changes, created_at=later)
    second = api.get(ACTIVITY, {"before": first["next_before"]}).json()
    ids = [r["id"] for r in first["results"] + second["results"]]
    assert sorted(ids) == sorted(first_ids)
    assert len(ids) == len(set(ids))
    assert second["next_before"] is None


@pytest.mark.django_db
def test_cursor_pointing_to_a_hidden_row_is_400(api, company_a, ana, admin_a):
    """B5: el cursor tiene que ser un registro que la lista podría devolver. Uno propio,
    del sistema o fuera de la lista blanca da 400 (no sirve para sondear la auditoría)."""
    _log(company_a, ana.user, "accounting.Account", "create", {"code": "1"})
    own = _log(company_a, admin_a, "accounting.Account", "create", {"code": "2"})
    system = _log(company_a, None, "accounting.Account", "create", {"code": "3"})
    other_type = _log(company_a, ana.user, "core.Membership", "update", {"role": ["a", "b"]})
    other_action = _log(company_a, ana.user, "accounting.FiscalYear", "update")
    for cursor in (own, system, other_type, other_action):
        response = api.get(ACTIVITY, {"before": cursor})
        assert response.status_code == 400, cursor
        assert response.json()["before"] == ["Cursor no válido."]


@pytest.mark.django_db
@pytest.mark.parametrize("before", ["-1", "1.5", "1e3", "", " 1", "9" * 30, "1&before=2"])
def test_hostile_cursors_are_400(api, before):
    assert api.get(ACTIVITY + "?before=" + before).status_code == 400


@pytest.mark.django_db
def test_repeated_cursor_param_is_rejected(api, company_a, ana):
    a = _log(company_a, ana.user, "accounting.Account", "create", {"code": "1"})
    response = api.get(f"{ACTIVITY}?before={a}&before={a}")
    assert response.status_code == 400


@pytest.mark.django_db
def test_admin_of_two_companies_sees_only_the_active_one(
    client_for, company_a, company_b, admin_a, ana, make_user
):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    user_b = make_user("solo.b@example.com")
    Membership.objects.create(user=user_b, company=company_b, role=Role.ACCOUNTANT)
    in_b = _log(company_b, user_b, "accounting.Account", "create", {"code": "B-SECRETO"})
    in_a = _log(company_a, ana.user, "accounting.Account", "create", {"code": "A1"})
    response_a = client_for(admin_a, company_a).get(ACTIVITY)
    assert [r["id"] for r in response_a.json()["results"]] == [in_a]
    assert b"B-SECRETO" not in response_a.content
    assert client_for(admin_a, company_a).get(ACTIVITY, {"before": in_b}).status_code == 400
    response_b = client_for(admin_a, company_b).get(ACTIVITY)
    assert [r["id"] for r in response_b.json()["results"]] == [in_b]


# ------------------------------------------------------------------- PATCH


@pytest.mark.django_db
def test_patch_to_inactive_member_is_404_without_audit(api, company_a, ana):
    Membership.objects.filter(pk=ana.pk).update(is_active=False)
    response = api.patch(access_url(ana.pk), {"can_view_dashboard": True}, format="json")
    assert response.status_code == 404
    ana.refresh_from_db()
    assert ana.can_view_dashboard is False
    with company_context(company_a):
        assert not AuditLog.objects.filter(object_type="core.Membership").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("body", [None, [], "true", {"can_view_dashboard": None}])
def test_patch_hostile_bodies_are_400(api, ana, body):
    response = api.patch(access_url(ana.pk), body, format="json")
    assert response.status_code == 400
    ana.refresh_from_db()
    assert ana.can_view_dashboard is False


@pytest.mark.django_db
def test_patch_response_and_audit_carry_no_figures_or_email(api, company_a, ana):
    response = api.patch(access_url(ana.pk), {"can_view_dashboard": True}, format="json")
    assert response.status_code == 200
    with company_context(company_a):
        log = AuditLog.objects.get(object_type="core.Membership")
    assert "ana@example.com" not in json.dumps(log.changes)


# ------------------------------------------------------------- concurrencia


@pytest.fixture
def committed(django_db_setup, django_db_blocker):
    """Empresa con dos administradores y un contador, CONFIRMADA (las pruebas de
    concurrencia usan conexiones reales). Nombres únicos: no se borra."""
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        company = Company.all_objects.create(name=f"Dashboard {tag}")
        admin = User.objects.create_user(f"dash-admin-{tag}@example.com", "x")
        admin2 = User.objects.create_user(f"dash-admin2-{tag}@example.com", "x")
        member_user = User.objects.create_user(f"dash-member-{tag}@example.com", "x")
        Membership.objects.create(user=admin, company=company, role=Role.ADMIN)
        Membership.objects.create(user=admin2, company=company, role=Role.ADMIN)
        member = Membership.objects.create(user=member_user, company=company, role=Role.VIEWER)
    return company, admin, admin2, member


def _grant(company, actor, member_id, value=True):
    def run():
        with company_context(company):
            return set_dashboard_access(
                actor=actor, membership_id=member_id, can_view_dashboard=value
            ).can_view_dashboard

    return run


def _audit(company, member_id):
    with company_context(company):
        return list(
            AuditLog.objects.filter(object_type="core.Membership", object_id=str(member_id))
            .order_by("id")
            .values_list("changes", flat=True)
        )


def test_concurrent_grants_leave_one_audit_row(committed, django_db_blocker):
    company, admin, admin2, member = committed
    n = 6
    barrier = threading.Barrier(n)
    with django_db_blocker.unblock():

        def worker(actor):
            run = _grant(company, actor, member.pk)

            def go():
                barrier.wait(TIMEOUT)
                return run()

            return go

        started = [_in_thread(worker(admin if i % 2 else admin2)) for i in range(n)]
        _join(*(t for t, _ in started))
        assert [o.get("error") for _, o in started] == [None] * n
        assert all(o["value"] is True for _, o in started)
        member.refresh_from_db()
        assert member.can_view_dashboard is True
        changes = [c for c in _audit(company, member.pk) if "can_view_dashboard" in c]
        assert changes == [{"can_view_dashboard": [False, True], "user": member.user_id}]


def test_grant_racing_promotion_to_admin_never_leaves_an_admin_with_the_flag(
    committed, django_db_blocker
):
    company, admin, admin2, member = committed
    for _ in range(5):
        barrier = threading.Barrier(2)
        with django_db_blocker.unblock():
            Membership.objects.filter(pk=member.pk).update(
                role=Role.VIEWER, can_view_dashboard=False
            )
            grant = _grant(company, admin, member.pk)

            def promote(barrier=barrier):
                barrier.wait(TIMEOUT)
                with company_context(company):
                    change_access(actor=admin2, membership_id=member.pk, role=Role.ADMIN)

            def racing_grant(barrier=barrier, grant=grant):
                barrier.wait(TIMEOUT)
                return grant()

            (t1, r1), (t2, r2) = _in_thread(racing_grant), _in_thread(promote)
            _join(t1, t2)
            assert "error" not in r2, r2
            # La concesión, si llega tarde, se rechaza (ya es administrador).
            if "error" in r1:
                assert isinstance(r1["error"], DomainError), r1
            member.refresh_from_db()
            assert member.role == Role.ADMIN
            assert member.can_view_dashboard is False


def test_grant_racing_actor_demotion_is_not_applied_after_demotion(committed, django_db_blocker):
    """Si el actor deja de ser administrador antes de que la concesión tome los bloqueos,
    la concesión falla (403); si llegó antes, queda hecha y auditada. Nunca a medias."""
    company, admin, admin2, member = committed
    for _ in range(5):
        barrier = threading.Barrier(2)
        with django_db_blocker.unblock():
            Membership.objects.filter(pk=member.pk).update(can_view_dashboard=False)
            Membership.objects.filter(user=admin, company=company).update(role=Role.ADMIN)
            before = len(_audit(company, member.pk))
            grant = _grant(company, admin, member.pk)

            def demote(barrier=barrier):
                barrier.wait(TIMEOUT)
                with company_context(company):
                    actor_membership = Membership.objects.get(user=admin, company=company)
                    change_access(actor=admin2, membership_id=actor_membership.pk, role=Role.VIEWER)

            def racing_grant(barrier=barrier, grant=grant):
                barrier.wait(TIMEOUT)
                return grant()

            (t1, r1), (t2, r2) = _in_thread(racing_grant), _in_thread(demote)
            _join(t1, t2)
            assert "error" not in r2, r2
            member.refresh_from_db()
            grants = [c for c in _audit(company, member.pk)[before:] if "can_view_dashboard" in c]
            if "error" in r1:
                assert isinstance(r1["error"], NotAuthorizedError), r1
                assert member.can_view_dashboard is False and grants == []
            else:
                assert member.can_view_dashboard is True and len(grants) == 1
