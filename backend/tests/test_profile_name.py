"""Cambio del propio nombre desde el perfil (D-293)."""

import pytest

from apps.core.models import AccessEvent, AuditLog, Membership, Role
from apps.core.tenancy import company_context

pytestmark = pytest.mark.django_db
URL = "/api/me/name/"


@pytest.fixture
def viewer(make_user, client_for, company_a):
    user = make_user("lector@example.com")
    Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
    client = client_for(user, company_a)
    client.person = user
    return client


def _logs(company):
    with company_context(company):
        return [r.changes for r in AuditLog.objects.order_by("pk") if "full_name" in r.changes]


def test_anyone_changes_their_own_name_and_it_is_audited(viewer, company_a):
    before = viewer.person.full_name
    response = viewer.patch(URL, {"full_name": "  María  Ndong "}, format="json")
    assert (response.status_code, response.json()) == (200, {"full_name": "María  Ndong"})
    assert viewer.get("/api/me/").json()["full_name"] == "María  Ndong"
    assert _logs(company_a) == [
        {"full_name": [before, "María  Ndong"], "user": viewer.person.pk},
    ]
    event = AccessEvent.objects.first()
    assert event.actor_id == event.user_id == viewer.person.pk


def test_the_same_name_leaves_no_trace(viewer, company_a):
    for _ in range(2):
        assert viewer.patch(URL, {"full_name": "Eva"}, format="json").status_code == 200
    assert len(_logs(company_a)) == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"full_name": ""},
        {"full_name": "   "},
        {"full_name": "a" * 201},
        {"full_name": "Eva\u202e"},
        {"full_name": "\u3164"},
        {"full_name": None},
        # Solo el nombre: ni otra persona, ni el correo, ni permisos.
        {"full_name": "Eva", "email": "otra@example.com"},
        {"full_name": "Eva", "id": 1},
        {"full_name": "Eva", "is_staff": True},
    ],
)
def test_bad_names_and_other_fields_are_rejected(viewer, body, company_a):
    before = viewer.person.full_name
    assert viewer.patch(URL, body, format="json").status_code == 400
    viewer.person.refresh_from_db()
    assert viewer.person.full_name == before
    assert _logs(company_a) == []


def test_it_needs_a_session_and_access_to_the_company(client_for, viewer, company_a, company_b):
    assert (
        client_for(None, company_a).patch(URL, {"full_name": "Eva"}, format="json").status_code
        == 401
    )
    outsider = client_for(viewer.person, company_b)
    assert outsider.patch(URL, {"full_name": "Eva"}, format="json").status_code == 403


def test_changes_are_limited(viewer, settings):
    settings.PROFILE_NAME_THROTTLE_RATE = "2/hour"
    codes = [
        viewer.patch(URL, {"full_name": f"Nombre {i}"}, format="json").status_code for i in range(3)
    ]
    assert codes == [200, 200, 429]


def test_a_former_member_keeps_the_name_the_company_knew(
    make_user, client_for, company_a, company_b, admin_a
):
    """Cambiarse el nombre en otra empresa no reescribe el historial de la que se dejó."""
    user = make_user("ana@example.com", full_name="Ana Nguema")
    old = Membership.objects.create(user=user, company=company_a, role=Role.ACCOUNTANT)
    Membership.objects.create(user=user, company=company_b, role=Role.VIEWER)
    assert client_for(user, company_a).patch(URL, {"full_name": "Ana N."}, format="json").data
    old.is_active = False
    old.save(update_fields=["is_active"])
    there = client_for(user, company_b)
    for name in ("Pedro Obiang", "Pedro O."):
        assert there.patch(URL, {"full_name": name}, format="json").status_code == 200

    admin = client_for(admin_a, company_a)
    people = admin.get("/api/audit-log/people/").json()["results"]
    assert {"id": user.pk, "full_name": "Ana N.", "email": None} in people
    assert b"Pedro" not in admin.get("/api/audit-log/").content
    count = {
        term: admin.get("/api/audit-log/", {"search": term}).json()["count"]
        for term in ("pedro", "ana n")
    }
    assert count["pedro"] == 0 < count["ana n"]

    # Si vuelve, se la ve con el nombre de ahora.
    old.is_active = True
    old.save(update_fields=["is_active"])
    people = admin.get("/api/audit-log/people/").json()["results"]
    assert {"id": user.pk, "full_name": "Pedro O.", "email": user.email} in people
