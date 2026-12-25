"""Estado «en línea» de la pantalla Usuarios (D-195, función B): última actividad por
membresía (``last_seen_at``) y sesión abierta (``has_open_session``).

Sin ``pytestmark = django_db``: las pruebas piden la base por sus fixtures (``db``) y la de
concurrencia usa conexiones reales (``django_db_blocker``), fuera de la transacción de
prueba."""

import datetime
import threading
import time
import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.core import activity
from apps.core.auth import LoginSerializer
from apps.core.models import Company, Membership, Role, SessionCompany, User
from apps.core.tenancy import company_context

from .accounting.test_concurrency import _in_thread, _join
from .conftest import AUTO_BEARER, TenantAPIClient, access_token_for, company_host
from .test_subdomain_auth import LOGOUT, REFRESH, _cookie_post, _login_refresh, _name

URL = "/api/memberships/"
ME = "/api/me/"
T0 = datetime.datetime(2026, 12, 19, 9, 0, tzinfo=datetime.UTC)


@pytest.fixture
def tracking(settings):
    settings.MEMBER_ACTIVITY_TRACKING = True


@pytest.fixture
def clock(monkeypatch):
    """Reloj simulado de ``last_seen_at`` (no toca el de los tokens)."""
    state = {"now": T0}
    monkeypatch.setattr(activity, "_now", lambda: state["now"])

    def _set(seconds):
        state["now"] = T0 + datetime.timedelta(seconds=seconds)

    return _set


@pytest.fixture
def member(make_user, company_a):
    return Membership.objects.create(
        user=make_user("member@example.com"), company=company_a, role=Role.VIEWER
    )


def _seen(membership):
    return Membership.objects.get(pk=membership.pk).last_seen_at


def _touches(ctx):
    return [q for q in ctx.captured_queries if q["sql"].startswith("UPDATE core_membership")]


def _rows(client):
    return {row["id"]: row for row in client.get(URL).json()["results"]}


def _session(user, company):
    """Refresh registrado como el del login (con sid, cid y auth_time)."""
    return LoginSerializer.get_token(user, company)


# ------------------------------------------------------------------- última actividad


def test_one_write_per_minute_with_simulated_clock(tracking, clock, member, client_for, company_a):
    client = client_for(member.user, company_a)
    with CaptureQueriesContext(connection) as ctx:
        assert client.get(ME).status_code == 200
    assert len(_touches(ctx)) == 1
    assert _seen(member) == T0
    for seconds in (1, 30, 59):
        clock(seconds)
        with CaptureQueriesContext(connection) as ctx:
            assert client.get(ME).status_code == 200
        # Ni siquiera se consulta: se compara con el valor que cargó la autenticación.
        assert _touches(ctx) == []
        assert _seen(member) == T0
    clock(60)
    assert client.get(ME).status_code == 200
    assert _seen(member) == T0 + datetime.timedelta(seconds=60)
    clock(61)
    assert client.get(ME).status_code == 200
    assert _seen(member) == T0 + datetime.timedelta(seconds=60)


def test_conditional_update_writes_once_for_simultaneous_requests(member):
    now = timezone.now()
    assert activity.touch_last_seen(member.pk, now) is True
    # Otra petición que cargó el valor antiguo: la base vuelve a comprobar los 60 s.
    assert activity.touch_last_seen(member.pk, now + datetime.timedelta(seconds=10)) is False
    assert _seen(member) == now


def test_inactive_membership_is_not_touched(member):
    Membership.objects.filter(pk=member.pk).update(is_active=False)
    assert activity.touch_last_seen(member.pk) is False
    assert _seen(member) is None


def test_disabled_tracking_does_not_write(member, client_for, company_a):
    # Por defecto en las pruebas (config/settings/test.py).
    assert client_for(member.user, company_a).get(ME).status_code == 200
    assert _seen(member) is None


@pytest.mark.parametrize("header", [None, "Bearer no-es-un-token"])
def test_not_updated_on_401(tracking, member, company_a, header):
    client = APIClient(HTTP_HOST=company_host(company_a))
    if header:
        client.credentials(HTTP_AUTHORIZATION=header)
    assert client.get(ME).status_code == 401
    assert _seen(member) is None


def test_not_updated_on_403(tracking, member, client_for, company_a):
    client = client_for(member.user, company_a)
    assert client.get(URL).status_code == 403  # solo administradores
    assert _seen(member) is None
    Membership.objects.filter(pk=member.pk).update(is_active=False)
    assert client.get(ME).status_code == 403  # sin acceso a la empresa
    assert _seen(member) is None


def test_not_updated_on_429(tracking, member, client_for, company_a, monkeypatch):
    from rest_framework.exceptions import Throttled

    from apps.core.views import MeView

    def throttled(self, request):
        raise Throttled(wait=10)

    monkeypatch.setattr(MeView, "check_throttles", throttled)
    assert client_for(member.user, company_a).get(ME).status_code == 429
    assert _seen(member) is None


def test_only_the_host_company_membership_is_updated(
    tracking, member, client_for, company_a, company_b
):
    other = Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    # Token de la empresa A en la dirección de la B (el usuario es miembro de las dos):
    # 401, nada cambia.
    foreign = APIClient(HTTP_HOST=company_host(company_b))
    foreign.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token_for(member.user, company_a)}")
    assert foreign.get(ME).status_code == 401
    assert _seen(member) is None and _seen(other) is None
    # En la dirección de la B con su token: solo la membresía de la B.
    assert client_for(member.user, company_b).get(ME).status_code == 200
    assert _seen(other) is not None
    assert _seen(member) is None


def test_login_and_refresh_do_not_count_as_activity(tracking, member, company_a):
    host = company_host(company_a)
    raw = _login_refresh(host, member.user.email)
    response = _cookie_post(REFRESH, host, raw)
    assert response.status_code == 200, response.content
    assert _seen(member) is None
    # La siguiente petición real a la API sí cuenta.
    client = APIClient(HTTP_HOST=host)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
    assert client.get(ME).status_code == 200
    assert _seen(member) is not None


def test_issuing_an_invoice_still_works_and_counts(tracking, client_for, company_a, admin_a):
    from .invoicing.helpers import build_scene, draft

    with company_context(company_a):
        invoice = draft(build_scene(company_a, admin_a))
    client = client_for(admin_a, company_a)
    response = client.post(
        f"/api/invoicing/invoices/{invoice.pk}/issue/", {"expected_version": 1}, format="json"
    )
    assert response.status_code == 200, response.data
    assert response.data["number"]
    assert Membership.objects.get(user=admin_a, company=company_a).last_seen_at is not None


def test_failed_write_does_not_change_the_response(
    tracking, member, client_for, company_a, monkeypatch
):
    from django.db import DatabaseError

    def broken(*args, **kwargs):
        raise DatabaseError("caída")

    monkeypatch.setattr(activity, "touch_last_seen", broken)
    response = client_for(member.user, company_a).get(ME)
    assert response.status_code == 200
    assert response.json()["email"] == member.user.email


def test_write_is_outside_the_request_transaction_and_never_waits(
    django_db_setup, django_db_blocker, settings
):
    """La escritura va después de la transacción de la vista (autocommit) y, si otra
    transacción tiene bloqueada la membresía (login, refresh, baja), no espera: la salta.
    La petición responde enseguida (sin llegar al lock_timeout de 5 s)."""
    settings.MEMBER_ACTIVITY_TRACKING = True
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        tag = uuid.uuid4().hex[:12]
        company = Company.all_objects.create(name=tag, subdomain=f"activity-{tag}")
        user = User.objects.create_user(f"{tag}@example.com")
        membership = Membership.objects.create(user=user, company=company, role=Role.VIEWER)
        locked, release = threading.Event(), threading.Event()

        def hold_lock():
            from django.db import transaction

            with transaction.atomic():
                list(Membership.objects.select_for_update().filter(pk=membership.pk))
                locked.set()
                release.wait(15)

        holder, outcome = _in_thread(hold_lock)
        assert locked.wait(10)
        autocommit = []
        original = activity.touch_last_seen

        def spy(*args, **kwargs):
            autocommit.append(connection.get_autocommit())
            return original(*args, **kwargs)

        activity.touch_last_seen = spy
        try:
            client = TenantAPIClient(user, HTTP_HOST=company_host(company))
            client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
            started = time.monotonic()
            assert client.get(ME).status_code == 200
            elapsed = time.monotonic() - started
            assert elapsed < 2, elapsed
            assert autocommit == [True]
            assert Membership.objects.get(pk=membership.pk).last_seen_at is None  # saltada
        finally:
            activity.touch_last_seen = original
            release.set()
            _join(holder)
        assert "error" not in outcome, outcome
        assert client.get(ME).status_code == 200
        assert Membership.objects.get(pk=membership.pk).last_seen_at is not None


# --------------------------------------------------------------------- sesión abierta


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def test_list_fields_and_server_time(api, member):
    Membership.objects.filter(pk=member.pk).update(last_seen_at=T0)
    before = timezone.now()
    body = api.get(URL).json()
    after = timezone.now()
    server_time = parse_datetime(body["server_time"])
    assert before - datetime.timedelta(seconds=1) <= server_time <= after
    row = {r["id"]: r for r in body["results"]}[member.pk]
    assert parse_datetime(row["last_seen_at"]) == T0
    assert row["has_open_session"] is False
    admin_row = next(r for r in body["results"] if r["id"] != member.pk)
    assert admin_row["last_seen_at"] is None  # seguimiento desactivado en las pruebas


def test_open_session_after_login_and_closed_after_logout(api, member, company_a):
    host = company_host(company_a)
    raw = _login_refresh(host, member.user.email)
    assert _rows(api)[member.pk]["has_open_session"] is True
    assert _cookie_post(LOGOUT, host, raw).status_code == 204
    assert _rows(api)[member.pk]["has_open_session"] is False


def test_session_of_another_company_does_not_count(api, member, company_b, admin_b, client_for):
    other = Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    _session(member.user, company_b)
    assert _rows(api)[member.pk]["has_open_session"] is False
    assert _rows(client_for(admin_b, company_b))[other.pk]["has_open_session"] is True


def test_expired_blacklisted_and_legacy_tokens_do_not_count(api, member, company_a):
    token = _session(member.user, company_a)
    stored = OutstandingToken.objects.get(jti=token["jti"])
    OutstandingToken.objects.filter(pk=stored.pk).update(
        expires_at=timezone.now() - datetime.timedelta(seconds=1)
    )
    assert _rows(api)[member.pk]["has_open_session"] is False
    token = _session(member.user, company_a)
    BlacklistedToken.objects.create(token=OutstandingToken.objects.get(jti=token["jti"]))
    assert _rows(api)[member.pk]["has_open_session"] is False
    # Refresh sin cid (anterior a D-111) o ilegible: no sirve en ningún Host.
    legacy = _session(member.user, company_a)
    del legacy["cid"]
    OutstandingToken.objects.filter(jti=legacy["jti"]).update(token=str(legacy))
    OutstandingToken.objects.create(
        user=member.user,
        jti=uuid.uuid4().hex,
        token="no-es-un-jwt",
        expires_at=timezone.now() + datetime.timedelta(hours=1),
    )
    assert _rows(api)[member.pk]["has_open_session"] is False


def test_session_past_max_age_password_change_or_inactive_user(api, member, company_a, settings):
    _session(member.user, company_a)
    assert _rows(api)[member.pk]["has_open_session"] is True
    settings.JWT_SESSION_MAX_AGE = datetime.timedelta(seconds=-1)
    assert _rows(api)[member.pk]["has_open_session"] is False
    settings.JWT_SESSION_MAX_AGE = datetime.timedelta(hours=24)
    member.user.set_password("Otra-contraseña-segura-456")
    member.user.save()
    assert _rows(api)[member.pk]["has_open_session"] is False
    _session(member.user, company_a)
    assert _rows(api)[member.pk]["has_open_session"] is True
    User.objects.filter(pk=member.user_id).update(is_active=False)
    assert _rows(api)[member.pk]["has_open_session"] is False


def test_removed_access_stops_counting_even_if_reactivated(api, member, company_a):
    _session(member.user, company_a)
    assert _rows(api)[member.pk]["has_open_session"] is True
    assert api.delete(f"{URL}{member.pk}/").status_code == 204
    assert member.pk not in _rows(api)
    Membership.objects.filter(pk=member.pk).update(is_active=True)
    assert _rows(api)[member.pk]["has_open_session"] is False


def test_list_has_no_n_plus_one(api, company_a, make_user):
    def add(count):
        for _ in range(count):
            user = make_user(f"{uuid.uuid4().hex[:10]}@example.com")
            Membership.objects.create(user=user, company=company_a, role=Role.VIEWER)
            _session(user, company_a)
            _session(user, company_a)

    def queries():
        with CaptureQueriesContext(connection) as ctx:
            response = api.get(URL)
        assert response.status_code == 200
        rows = [r for r in response.json()["results"] if r["role"] == Role.VIEWER]
        assert rows and all(r["has_open_session"] for r in rows)
        return len(ctx.captured_queries)

    add(2)
    few = queries()
    add(12)
    assert queries() == few


# ------------------------------------------------------------------ solo administradores


def test_activity_fields_only_in_the_admin_list(api, member, client_for, company_a):
    Membership.objects.filter(pk=member.pk).update(last_seen_at=T0)
    client = client_for(member.user, company_a)
    assert client.get(URL).status_code == 403
    me = client.get(ME).json()
    assert "last_seen_at" not in me and "has_open_session" not in me
    patched = api.patch(f"{URL}{member.pk}/", {"role": "accountant"}, format="json").json()
    assert "last_seen_at" not in patched and "has_open_session" not in patched


def test_admins_of_another_company_do_not_see_it(member, client_for, admin_b, company_b):
    Membership.objects.filter(pk=member.pk).update(last_seen_at=T0)
    _session(member.user, member.company)
    rows = _rows(client_for(admin_b, company_b))
    assert member.pk not in rows
    assert all(row["last_seen_at"] is None for row in rows.values())


# ------------------------------------------- empresa de cada sesión (revisión B2 y B3)


def test_login_and_rotation_record_the_session_company(member, company_a):
    host = company_host(company_a)
    raw = _login_refresh(host, member.user.email)
    jti = token_backend.decode(raw, verify=False)["jti"]
    assert SessionCompany.objects.get(outstanding__jti=jti).company_id == company_a.pk
    response = _cookie_post(REFRESH, host, raw)
    assert response.status_code == 200, response.content
    successor = response.cookies[_name()].value
    new_jti = token_backend.decode(successor, verify=False)["jti"]
    assert new_jti != jti
    assert SessionCompany.objects.get(outstanding__jti=new_jti).company_id == company_a.pk


def test_open_session_survives_rotation(api, member, company_a):
    host = company_host(company_a)
    raw = _login_refresh(host, member.user.email)
    assert _cookie_post(REFRESH, host, raw).status_code == 200
    # El token original queda en la lista negra; cuenta el sucesor, con su fila.
    assert _rows(api)[member.pk]["has_open_session"] is True


def test_refresh_without_session_company_row_does_not_count(api, member, company_a):
    """Refresh emitidos antes de SessionCompany (sin fila): no cuentan (caducan en un día
    como mucho; decisión documentada en apps.core.activity)."""
    token = _session(member.user, company_a)
    SessionCompany.objects.filter(outstanding__jti=token["jti"]).delete()
    assert _rows(api)[member.pk]["has_open_session"] is False


def test_tokens_of_other_companies_are_not_read(api, member, company_a, company_b, monkeypatch):
    Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    for _ in range(5):
        _session(member.user, company_b)
    decoded = []
    original = activity.decode_refresh

    def spy(raw):
        decoded.append(raw)
        return original(raw)

    monkeypatch.setattr(activity, "decode_refresh", spy)
    assert _rows(api)[member.pk]["has_open_session"] is False
    assert decoded == []  # filtrados en SQL: ni se leen ni se decodifican
    _session(member.user, company_a)
    assert _rows(api)[member.pk]["has_open_session"] is True
    assert len(decoded) == 1


# ------------------------------------------------------ baja: última actividad (B5)


def test_removal_clears_last_seen_and_it_does_not_reappear(api, member):
    Membership.objects.filter(pk=member.pk).update(last_seen_at=T0)
    assert api.delete(f"{URL}{member.pk}/").status_code == 204
    assert _seen(member) is None
    Membership.objects.filter(pk=member.pk).update(is_active=True)
    assert _rows(api)[member.pk]["last_seen_at"] is None


def test_removal_does_not_put_activity_in_the_audit(api, member, company_a):
    from apps.core.models import AuditLog

    Membership.objects.filter(pk=member.pk).update(last_seen_at=T0)
    assert api.delete(f"{URL}{member.pk}/").status_code == 204
    with company_context(company_a):
        row = AuditLog.objects.filter(object_id=str(member.pk)).latest("pk")
    assert "last_seen_at" not in row.changes


# ------------------------------- vistas fuera de ATOMIC_REQUESTS: informes y CSV (B4)

REPORTS = "/api/accounting/reports"
PERIOD = "date_from=2026-01-01&date_to=2026-03-31"


@pytest.mark.parametrize(
    "url",
    [
        f"{REPORTS}/trial-balance/?{PERIOD}",
        f"{REPORTS}/trial-balance/export/?{PERIOD}",
    ],
    ids=["informe", "exportacion-csv"],
)
def test_report_views_write_in_autocommit_outside_the_view_transaction(
    url, django_db_setup, django_db_blocker, settings
):
    """Los informes y sus exportaciones no van en ATOMIC_REQUESTS (non_atomic_requests):
    su transacción es la de company_context. La escritura de la actividad va igualmente
    después, en autocommit, fuera de cualquier transacción de la vista."""
    from .accounting.conftest import make_ledger

    settings.MEMBER_ACTIVITY_TRACKING = True
    with django_db_blocker.unblock():
        assert connection.get_autocommit()
        tag = uuid.uuid4().hex[:12]
        company = Company.all_objects.create(name=tag, subdomain=f"report-{tag}")
        user = User.objects.create_user(f"report-{tag}@example.com")
        membership = Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        make_ledger(company, user)
        seen = []
        original = activity.touch_last_seen

        def spy(*args, **kwargs):
            seen.append((connection.get_autocommit(), connection.in_atomic_block))
            return original(*args, **kwargs)

        activity.touch_last_seen = spy
        try:
            client = TenantAPIClient(user, HTTP_HOST=company_host(company))
            client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
            response = client.get(url)
            assert response.status_code == 200, response.content[:300]
        finally:
            activity.touch_last_seen = original
        assert seen == [(True, False)]
        assert Membership.objects.get(pk=membership.pk).last_seen_at is not None
