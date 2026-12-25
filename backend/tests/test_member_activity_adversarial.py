"""Pruebas de ataque del estado «en línea» de la pantalla Usuarios (D-195, función B).

Dato de actividad de empleados: aislamiento entre empresas, tokens hostiles en la tabla de
refresh, ráfagas concurrentes, exposición fuera de la lista de administradores, auditoría
y bloqueos frente a operaciones contables. Complementa ``test_member_activity.py``.

Sin ``pytestmark = django_db``: las pruebas piden la base por sus fixtures (``db``) y las
de concurrencia usan conexiones reales (``django_db_blocker``), fuera de la transacción de
prueba, con datos confirmados y nombres únicos (como ``accounting/test_concurrency.py``).
"""

import base64
import datetime
import json
import logging
import threading
import time
import uuid

import pytest
from django.db import connection, transaction
from django.urls import URLResolver, get_resolver
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.backends import TokenBackend
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.utils import get_md5_hash_password

from apps.core import activity
from apps.core.models import AuditLog, Company, Membership, Role, SessionCompany, User
from apps.core.tenancy import company_context

from .accounting.conftest import make_ledger
from .accounting.helpers import od_journal, simple_entry
from .accounting.test_concurrency import TIMEOUT, _in_thread, _join
from .conftest import AUTO_BEARER, TenantAPIClient, access_token_for, company_host
from .test_member_activity import ME, T0, URL, _rows, _seen, _session

ACTIVITY_KEYS = (b"last_seen_at", b"has_open_session")


@pytest.fixture
def tracking(settings):
    settings.MEMBER_ACTIVITY_TRACKING = True


@pytest.fixture
def clock(monkeypatch):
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


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def _at(seconds):
    return T0 + datetime.timedelta(seconds=seconds)


# ------------------------------------------------------- un usuario en dos empresas


def test_activity_in_one_company_never_changes_the_membership_of_the_other(
    tracking, clock, member, client_for, company_a, company_b
):
    in_b = Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    on_a, on_b = client_for(member.user, company_a), client_for(member.user, company_b)
    assert on_a.get(ME).status_code == 200
    assert (_seen(member), _seen(in_b)) == (_at(0), None)
    clock(30)
    # La membresía de la B tiene su propio minuto: la escritura de la A no la limita.
    assert on_b.get(ME).status_code == 200
    assert (_seen(member), _seen(in_b)) == (_at(0), _at(30))
    clock(70)
    assert on_a.get(ME).status_code == 200
    assert (_seen(member), _seen(in_b)) == (_at(70), _at(30))
    clock(80)
    assert on_b.get(ME).status_code == 200  # 50 s desde la anterior de la B: no escribe
    assert (_seen(member), _seen(in_b)) == (_at(70), _at(30))


def test_open_session_is_per_company_for_a_member_of_two_companies(
    member, client_for, admin_a, admin_b, company_a, company_b
):
    in_b = Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    list_a, list_b = client_for(admin_a, company_a), client_for(admin_b, company_b)
    token_a = _session(member.user, company_a)
    assert _rows(list_a)[member.pk]["has_open_session"] is True
    assert _rows(list_b)[in_b.pk]["has_open_session"] is False
    token_b = _session(member.user, company_b)
    assert _rows(list_b)[in_b.pk]["has_open_session"] is True
    # Cerrar la sesión de la A no cierra la de la B, ni al revés.
    BlacklistedToken.objects.create(token=OutstandingToken.objects.get(jti=token_a["jti"]))
    assert _rows(list_a)[member.pk]["has_open_session"] is False
    assert _rows(list_b)[in_b.pk]["has_open_session"] is True
    BlacklistedToken.objects.create(token=OutstandingToken.objects.get(jti=token_b["jti"]))
    assert _rows(list_b)[in_b.pk]["has_open_session"] is False


def test_last_seen_of_company_b_never_appears_in_the_list_of_company_a(
    member, api, company_b, client_for, admin_b
):
    in_b = Membership.objects.create(user=member.user, company=company_b, role=Role.VIEWER)
    Membership.objects.filter(pk=in_b.pk).update(last_seen_at=T0)
    assert _rows(api)[member.pk]["last_seen_at"] is None
    assert in_b.pk not in _rows(api)
    assert _rows(client_for(admin_b, company_b))[in_b.pk]["last_seen_at"] is not None


# ------------------------------------------------------------ reloj que retrocede


def test_last_seen_in_the_future_after_a_clock_rollback_recovers(
    tracking, clock, member, client_for, company_a
):
    """Si el reloj del servidor estuvo adelantado (p. ej. un día) y se corrige, el valor
    guardado queda en el futuro: la actividad no puede quedarse congelada ahí (el miembro
    figuraría «en línea» para siempre)."""
    Membership.objects.filter(pk=member.pk).update(last_seen_at=_at(86_400))
    client = client_for(member.user, company_a)
    assert client.get(ME).status_code == 200
    assert _seen(member) == _at(0)


def test_conditional_update_also_repairs_a_far_future_value(member):
    now = timezone.now()
    Membership.objects.filter(pk=member.pk).update(last_seen_at=now + datetime.timedelta(days=1))
    assert activity.touch_last_seen(member.pk, now) is True
    assert _seen(member) == now
    Membership.objects.filter(pk=member.pk).update(
        last_seen_at=now + datetime.timedelta(seconds=60)
    )
    assert activity.touch_last_seen(member.pk, now) is False  # límite: 60 s exactos no


def test_small_skew_in_the_future_does_not_cause_extra_writes(
    tracking, clock, member, client_for, company_a
):
    # Un valor unos segundos por delante (relojes de dos servidores) sigue limitando.
    Membership.objects.filter(pk=member.pk).update(last_seen_at=_at(30))
    assert client_for(member.user, company_a).get(ME).status_code == 200
    assert _seen(member) == _at(30)


# ------------------------------------------------------------- token de otra empresa


def test_token_of_a_on_the_host_of_b_without_membership_in_b_writes_nothing(
    tracking, member, company_a, company_b, admin_b
):
    foreign = APIClient(HTTP_HOST=company_host(company_b))
    foreign.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token_for(member.user, company_a)}")
    for url in (ME, URL):
        response = foreign.get(url)
        assert response.status_code == 401
        assert not any(key in response.content for key in ACTIVITY_KEYS)
    assert _seen(member) is None
    assert Membership.objects.get(user=admin_b).last_seen_at is None


def test_admin_token_of_a_cannot_read_the_activity_of_b(
    tracking, admin_a, company_a, company_b, admin_b
):
    Membership.objects.filter(user=admin_b).update(last_seen_at=T0)
    foreign = APIClient(HTTP_HOST=company_host(company_b))
    foreign.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token_for(admin_a, company_a)}")
    response = foreign.get(URL)
    assert response.status_code == 401
    assert b"admin.b@example.com" not in response.content
    assert Membership.objects.get(user=admin_a, company=company_a).last_seen_at is None


def test_token_issued_for_b_to_a_non_member_of_b_is_403_and_writes_nothing(
    tracking, member, company_b, admin_b
):
    # Token bien firmado con cid de la B, para un usuario sin membresía en la B.
    client = APIClient(HTTP_HOST=company_host(company_b))
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token_for(member.user, company_b)}")
    assert client.get(ME).status_code == 403
    assert client.get(URL).status_code == 403
    assert _seen(member) is None
    assert Membership.objects.get(user=admin_b).last_seen_at is None


# ------------------------------------------------------- tokens hostiles en outstanding


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


HEADER = b'{"alg":"HS256","typ":"JWT"}'
MARKER = "HOSTIL-7f3a"
SIGNATURE = base64.urlsafe_b64encode(b"firma-no-comprobada-de-32-bytes!").rstrip(b"=").decode()


def _jwt(payload: bytes, header: bytes = HEADER) -> str:
    # Firma en base64url válido (si no, el decodificador lo descartaría antes de leer el
    # campo hostil); no se comprueba al listar.
    return f"{_b64(header)}.{_b64(payload)}.{SIGNATURE}"


def _claims(user, company_claim, **extra):
    return {
        "token_type": "refresh",
        "user_id": str(user.pk),
        "jti": uuid.uuid4().hex,
        "exp": int(time.time()) + 3600,
        "cid": company_claim,
        "auth_time": int(time.time()),
        api_settings.REVOKE_TOKEN_CLAIM: get_md5_hash_password(user.password),
        "marker": MARKER,
        **extra,
    }


def _store(user, token: str, company=None):
    """Guarda ``token`` como refresh registrado. Con ``company``, además, con su fila de
    ``SessionCompany`` (el peor caso: el token llega al decodificador de la lista)."""
    stored = OutstandingToken.objects.create(
        user=user,
        jti=uuid.uuid4().hex,
        token=token,
        expires_at=timezone.now() + datetime.timedelta(hours=1),
    )
    if company is not None:
        SessionCompany.objects.create(outstanding=stored, company=company)
    return stored


def _signed(claims, backend=token_backend):
    """Firmado con la clave y el algoritmo del refresh (o con otro ``backend``)."""
    return backend.encode(claims)


def _hostile_tokens(user, company_a, company_b):
    def crafted(**change):
        return _jwt(json.dumps(_claims(user, company_a.pk, **change)).encode())

    deep = b"[" * 100_000 + b"]" * 100_000
    return {
        "payload no JSON": _jwt(b'{"cid": ' + str(company_a.pk).encode() + b", HOSTIL"),
        "payload JSON que no es objeto": _jwt(json.dumps([company_a.pk]).encode()),
        "payload anidado 100000 niveles": _jwt(deep),
        "cabecera anidada 100000 niveles": _jwt(b"{}", header=deep),
        "payload UTF-8 inválido": _jwt(b"\xff\xfe\xfd"),
        "cid texto": crafted(cid=str(company_a.pk)),
        "cid lista": crafted(cid=[company_a.pk]),
        "cid objeto": crafted(cid={"id": company_a.pk}),
        "cid decimal": crafted(cid=float(company_a.pk)),
        "cid nulo": crafted(cid=None),
        "cid entero gigante": crafted(cid=10**40),
        "cid NaN": _jwt(json.dumps(_claims(user, 0)).replace('"cid": 0', '"cid": NaN').encode()),
        "auth_time texto": crafted(auth_time=str(int(time.time()))),
        "auth_time decimal": crafted(auth_time=time.time()),
        "huella de contraseña ajena": crafted(**{api_settings.REVOKE_TOKEN_CLAIM: "x"}),
        "base64 roto": "eyJ!!!.@@@.###",
        "solo puntos": "..",
        "vacío": "",
        "texto sin puntos": MARKER * 10,
        # 2 MB, empresa B: ni rompe la lista ni cuenta en la A.
        "token enorme de la B": _jwt(
            json.dumps(_claims(user, company_b.pk, padding="A" * 2_000_000)).encode()
        ),
    }


def test_hostile_tokens_do_not_break_the_list_nor_count_nor_leak(
    api, member, make_user, company_a, company_b
):
    witness = Membership.objects.create(
        user=make_user("witness@example.com"), company=company_a, role=Role.VIEWER
    )
    _session(witness.user, company_a)
    for token in _hostile_tokens(member.user, company_a, company_b).values():
        _store(member.user, token, company_a)
    started = time.monotonic()
    response = api.get(URL)
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.content[:300]
    assert elapsed < 5, elapsed
    rows = {row["id"]: row for row in response.json()["results"]}
    assert rows[member.pk]["has_open_session"] is False
    assert rows[witness.pk]["has_open_session"] is True  # la página sigue siendo correcta
    assert MARKER.encode() not in response.content
    assert SIGNATURE.encode() not in response.content
    assert set(rows[member.pk]) == {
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


def test_each_hostile_token_alone_is_ignored(api, member, company_a, company_b):
    """Uno a uno (un fallo en uno no queda tapado por los demás)."""
    for label, token in _hostile_tokens(member.user, company_a, company_b).items():
        stored = _store(member.user, token, company_a)
        response = api.get(URL)
        assert response.status_code == 200, label
        row = {r["id"]: r for r in response.json()["results"]}[member.pk]
        assert row["has_open_session"] is False, label
        stored.delete()


def test_crafted_control_token_counts_only_when_signed(api, member, company_a):
    # Control: los mismos claims FIRMADOS con la clave del refresh sí cuentan; así cada
    # caso hostil anterior falla por su campo hostil o por la firma (revisión B1), y no
    # por otra cosa. Sin firmar (firma inventada) no cuentan.
    claims = _claims(member.user, company_a.pk)
    unsigned = _store(member.user, _jwt(json.dumps(claims).encode()), company_a)
    assert _rows(api)[member.pk]["has_open_session"] is False
    unsigned.delete()
    _store(member.user, _signed(claims), company_a)
    assert _rows(api)[member.pk]["has_open_session"] is True


def test_huge_valid_token_of_the_company_still_counts(api, member, company_a):
    big = _claims(member.user, company_a.pk, padding="A" * 2_000_000)
    _store(member.user, _signed(big), company_a)
    assert _rows(api)[member.pk]["has_open_session"] is True


def test_signature_is_verified_like_the_refresh(api, member, company_a):
    """Revisión B1: misma clave y algoritmo que el refresh. ``alg: none``, otro algoritmo
    con la misma clave, otra clave (p. ej. la anterior tras rotarla) o un access en lugar
    de un refresh no cuentan, aunque tengan fila de empresa y claims correctos."""
    claims = _claims(member.user, company_a.pk)
    key = api_settings.SIGNING_KEY
    cases = {
        "alg none": _jwt(json.dumps(claims).encode(), header=b'{"alg":"none","typ":"JWT"}')[
            : -len(SIGNATURE)
        ],
        "HS512 con la misma clave": _signed(claims, TokenBackend("HS512", key)),
        "clave rotada": _signed(claims, TokenBackend("HS256", "clave-anterior-" + "x" * 40)),
        "access": _signed({**claims, "token_type": "access"}),
        "caducado": _signed({**claims, "exp": int(time.time()) - 10}),
    }
    for label, token in cases.items():
        stored = _store(member.user, token, company_a)
        assert _rows(api)[member.pk]["has_open_session"] is False, label
        stored.delete()


def test_session_row_of_another_company_does_not_count(api, member, company_a, company_b):
    """La fila de empresa filtra en SQL y el claim cid firmado se comprueba además: un
    refresh de la B no cuenta en la A aunque se le pusiera la fila de la A, ni un
    refresh de la A con la fila de la B."""
    _store(member.user, _signed(_claims(member.user, company_b.pk)), company_a)
    _store(member.user, _signed(_claims(member.user, company_a.pk)), company_b)
    _store(member.user, _signed(_claims(member.user, company_a.pk)))  # sin fila (anterior)
    assert _rows(api)[member.pk]["has_open_session"] is False


# ------------------------------------------------------- solo administradores, en la lista


def _api_paths(pk):
    def walk(patterns, prefix):
        for pattern in patterns:
            route = str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                yield from walk(pattern.url_patterns, prefix + route)
                continue
            path = (prefix + route).replace("^", "").replace("$", "")
            path = path.replace("<int:pk>", str(pk)).replace("(?P<pk>[^/.]+)", str(pk))
            if "<" in path or "(" in path:
                path = path.split("(", 1)[0]  # p. ej. adjuntos: se prueba la ruta padre
            yield "/" + path

    return sorted(set(walk(get_resolver().url_patterns, "")))


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER, Role.ADMIN])
def test_no_view_exposes_activity_except_the_admin_member_list(
    role, make_user, company_a, client_for, admin_a, member
):
    user = make_user(f"probe-{role}@example.com")
    Membership.objects.create(user=user, company=company_a, role=role)
    Membership.objects.filter(company=company_a).update(last_seen_at=T0)
    for someone in (user, admin_a, member.user):
        _session(someone, company_a)
    client = client_for(user, company_a)
    statuses = {}
    for path in _api_paths(member.pk):
        if role == Role.ADMIN and path == URL:
            continue
        response = client.get(path)
        statuses[path] = response.status_code
        leaked = [key for key in ACTIVITY_KEYS if key in response.content]
        assert not leaked, (path, response.status_code, leaked)
    assert statuses[ME] == 200
    assert statuses[URL if role != Role.ADMIN else ME] in (200, 403)
    if role != Role.ADMIN:
        assert statuses[URL] == 403
    # Escrituras sobre la membresía: el PATCH solo lo hace el administrador y responde
    # con MemberSerializer (sin actividad).
    patched = client.patch(f"{URL}{member.pk}/", {"role": Role.ACCOUNTANT}, format="json")
    assert patched.status_code == (200 if role == Role.ADMIN else 403)
    assert not any(key in patched.content for key in ACTIVITY_KEYS)
    deleted = client.delete(f"{URL}{member.pk}/")
    assert deleted.status_code == (204 if role == Role.ADMIN else 403)
    assert not any(key in deleted.content for key in ACTIVITY_KEYS)


def test_viewer_and_accountant_cannot_list_with_query_tricks(user_with_role, client_for, company_a):
    for role in (Role.ACCOUNTANT, Role.VIEWER):
        client = client_for(user_with_role(role), company_a)
        for suffix in ("", "?page=1", "?format=json", "?fields=last_seen_at", "?page=0"):
            response = client.get(f"{URL}{suffix}")
            assert response.status_code in (400, 403, 404), (role, suffix)
            assert not any(key in response.content for key in ACTIVITY_KEYS), (role, suffix)


@pytest.fixture
def user_with_role(make_user, company_a):
    def _make(role):
        user = make_user(f"{role}.{uuid.uuid4().hex[:6]}@example.com")
        Membership.objects.create(user=user, company=company_a, role=role)
        return user

    return _make


# ------------------------------------------------------------ ni auditoría ni logs


def _all_audit(company):
    with company_context(company):
        return list(AuditLog.objects.values("action", "object_type", "changes"))


def test_activity_writes_never_reach_the_audit_log_nor_the_logs(
    tracking, clock, member, api, company_a, company_b, caplog
):
    before_a, before_b = _all_audit(company_a), _all_audit(company_b)
    client = TenantAPIClient(member.user, HTTP_HOST=company_host(company_a))
    client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
    with caplog.at_level(logging.DEBUG):
        for seconds in (0, 60, 120, 180):
            clock(seconds)
            assert client.get(ME).status_code == 200
            assert api.get(URL).status_code == 200
    assert _seen(member) == _at(180)
    assert _all_audit(company_a) == before_a
    assert _all_audit(company_b) == before_b
    activity_logs = [
        r
        for r in caplog.records
        if "last_seen" in r.getMessage() or "core_membership" in r.getMessage()
    ]
    assert activity_logs == []
    # Un cambio real de la membresía sí se audita, sin la actividad dentro.
    assert (
        api.patch(f"{URL}{member.pk}/", {"role": Role.ACCOUNTANT}, format="json").status_code == 200
    )
    after = _all_audit(company_a)
    assert len(after) == len(before_a) + 1
    assert all("last_seen" not in json.dumps(row["changes"]) for row in after)


# --------------------------------------------------------------------- concurrencia


def _committed_member(role=Role.ADMIN):
    tag = uuid.uuid4().hex[:12]
    company = Company.all_objects.create(name=f"Actividad {tag}", subdomain=f"act-{tag}")
    user = User.objects.create_user(f"act-{tag}@example.com", "x")
    membership = Membership.objects.create(user=user, company=company, role=role)
    return company, user, membership


@pytest.mark.exclusive
def test_burst_of_50_concurrent_requests_writes_at_most_once(
    django_db_setup, django_db_blocker, settings
):
    settings.MEMBER_ACTIVITY_TRACKING = True
    n = 50
    with django_db_blocker.unblock():
        company, user, membership = _committed_member(Role.VIEWER)
        barrier = threading.Barrier(n, timeout=TIMEOUT)
        lock = threading.Lock()
        calls, writes = [], []
        original = activity.touch_last_seen

        def spy(*args, **kwargs):
            wrote = original(*args, **kwargs)
            with lock:
                calls.append(1)
                if wrote:
                    writes.append(1)
            return wrote

        def one_request():
            client = TenantAPIClient(user, HTTP_HOST=company_host(company))
            client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
            barrier.wait()
            return client.get(ME).status_code

        activity.touch_last_seen = spy
        try:
            started = [_in_thread(one_request) for _ in range(n)]
            _join(*(thread for thread, _ in started))
        finally:
            activity.touch_last_seen = original
        errors = [outcome["error"] for _, outcome in started if "error" in outcome]
        assert errors == []
        assert [outcome["value"] for _, outcome in started] == [200] * n
        assert len(writes) == 1, (len(calls), len(writes))
        assert Membership.objects.get(pk=membership.pk).last_seen_at is not None


@pytest.mark.exclusive
def test_long_accounting_transaction_does_not_block_the_activity_write(
    django_db_setup, django_db_blocker, settings
):
    """Una contabilización larga (empresa FOR SHARE y FOR NO KEY UPDATE, contador, cuentas)
    del mismo usuario sigue abierta: su petición a la API responde enseguida y la
    actividad SE ESCRIBE (la membresía no está bloqueada por la operación contable)."""
    settings.MEMBER_ACTIVITY_TRACKING = True
    with django_db_blocker.unblock():
        company, user, membership = _committed_member()
        ledger = make_ledger(company, user)
        posted, release = threading.Event(), threading.Event()

        def long_posting():
            with transaction.atomic(), company_context(company):
                simple_entry(user, ledger["601"], ledger["571"], date=datetime.date(2026, 3, 2))
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT id FROM core_company WHERE id = %s FOR NO KEY UPDATE", [company.pk]
                    )
                posted.set()
                assert release.wait(TIMEOUT)

        holder, outcome = _in_thread(long_posting)
        try:
            assert posted.wait(TIMEOUT)
            client = TenantAPIClient(user, HTTP_HOST=company_host(company))
            client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
            started = time.monotonic()
            assert client.get(ME).status_code == 200
            elapsed = time.monotonic() - started
            assert elapsed < 2, elapsed
            assert Membership.objects.get(pk=membership.pk).last_seen_at is not None
        finally:
            release.set()
            _join(holder)
        assert "error" not in outcome, outcome


@pytest.mark.exclusive
def test_pending_activity_write_does_not_block_an_accounting_post(
    django_db_setup, django_db_blocker, settings
):
    """Al revés: una escritura de actividad que tiene la fila de la membresía bloqueada
    (simulada sin confirmar) no hace esperar a un asiento por la API del mismo usuario;
    la actividad de esa petición se salta (SKIP LOCKED) y el asiento se registra."""
    settings.MEMBER_ACTIVITY_TRACKING = True
    with django_db_blocker.unblock():
        company, user, membership = _committed_member()
        ledger = make_ledger(company, user)
        with company_context(company):
            journal_id = od_journal().pk
        locked, release = threading.Event(), threading.Event()

        def pending_touch():
            with transaction.atomic():
                assert activity.touch_last_seen(membership.pk, timezone.now()) is True
                locked.set()
                assert release.wait(TIMEOUT)
                raise RuntimeError("deshacer")  # la escritura simulada no se confirma

        holder, outcome = _in_thread(pending_touch)
        try:
            assert locked.wait(TIMEOUT)
            client = TenantAPIClient(user, HTTP_HOST=company_host(company))
            client.credentials(HTTP_AUTHORIZATION=AUTO_BEARER)
            body = {
                "journal": journal_id,
                "document_reference": "ACT-0001",
                "date": "2026-03-02",
                "description": "Asiento con la membresía bloqueada",
                "lines": [
                    {"account": ledger["601"].pk, "debit": "500"},
                    {"account": ledger["571"].pk, "credit": "500"},
                ],
            }
            started = time.monotonic()
            response = client.post("/api/accounting/entries/", body, format="json")
            elapsed = time.monotonic() - started
            assert response.status_code == 201, response.content
            assert elapsed < 3, elapsed
            assert Membership.objects.get(pk=membership.pk).last_seen_at is None  # saltada
        finally:
            release.set()
            _join(holder)
        assert isinstance(outcome.get("error"), RuntimeError)
