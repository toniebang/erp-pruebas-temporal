"""Caducidad y purga de las claves de idempotencia.

La base fija ``created_at = now()`` y ``expires_at = now() + 24 h`` al insertar
(``core_idempotencykey_insert_guard``): el rol de la aplicación no puede crear una clave
caducada ni fechada en el pasado. Para probar la caducidad, el rol DUEÑO fabrica las
claves desactivando ese trigger dentro de su propia transacción (solo el dueño puede;
``test_app_role_cannot_disable_the_insert_guard`` lo comprueba).

Las claves fabricadas tienen que estar confirmadas (otra conexión), así que este módulo
sigue el esquema de test_concurrency.py: empresa propia confirmada por módulo, pruebas
sin la transacción de pytest-django, y limpieza al final de cada prueba (el dueño borra
todas las claves de la empresa) para no alterar los recuentos de otros módulos.

DATOS QUE QUEDAN CONFIRMADOS en la base de pruebas: la empresa y el usuario del fixture
``env`` (con su plan de cuentas, su diario y los asientos que crean las pruebas) y las
empresas y usuarios que crean algunas pruebas con ``_new_company``. No se borran: los
asientos son inmutables y la base impide borrarlos (y con ellos la empresa). Llevan un
nombre y un correo aleatorios, y la base de pruebas se recrea en cada ejecución salvo con
``--reuse-db``. Revisado (función 2b-2b): ninguna prueba depende de recuentos globales
exactos; los recuentos de otros módulos se hacen dentro de ``company_context`` de una
empresa propia de la prueba, y la RLS forzada excluye las filas de las demás empresas.
"""

import copy
import datetime
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError, connection, connections, transaction
from django.db.backends.postgresql.base import DatabaseWrapper
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting import services
from apps.accounting.models import JournalEntry
from apps.core import idempotency
from apps.core.models import Company, IdempotencyKey, Membership, Role, User
from apps.core.tenancy import company_context
from tests.conftest import access_token_for, company_host

from .conftest import LEDGER
from .helpers import CHECK_VIOLATION, DOCUMENT, INSUFFICIENT_PRIVILEGE, od_journal

ENDPOINT = "POST /api/accounting/entries/"
TABLE = "core_idempotencykey"
HOURS = datetime.timedelta(hours=1)


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


@contextmanager
def _owner():
    """Conexión propia con el rol dueño a la base de pruebas (autocommit). Nunca a la base
    real: el dueño puede desactivar triggers y borrar claves."""
    from tests.conftest import _REAL_DB_NAME

    settings_dict = {
        **copy.deepcopy(connections["default"].settings_dict),
        **settings.TEST_OWNER_DB_CREDENTIALS,
    }
    name = settings_dict["NAME"]
    assert name.startswith("test_") and name != _REAL_DB_NAME, name
    conn = DatabaseWrapper(settings_dict, alias="idempotency_owner")
    try:
        yield conn
    finally:
        conn.close()


def _owner_transaction(company_id, statements):
    """Ejecuta ``statements`` (SQL, parámetros) como dueño en una transacción, con la
    empresa activa (la RLS forzada aplica también al dueño). Devuelve el último resultado."""
    with _owner() as conn, conn.cursor() as cursor:
        cursor.execute("BEGIN")
        try:
            # Sin esperas indefinidas si alguna transacción de la aplicación usa la tabla.
            cursor.execute("SET LOCAL lock_timeout = '5s'")
            cursor.execute("SELECT set_config('app.company_id', %s, true)", [str(company_id)])
            result = None
            for sql, params in statements:
                cursor.execute(sql, params)
                if cursor.description:
                    result = cursor.fetchall()
            cursor.execute("COMMIT")
        except BaseException:
            cursor.execute("ROLLBACK")
            raise
        return result


def forge_key(company_id, user_id, *, key, created, expires, request_hash="a" * 64,
              body='{"fabricada": true}', endpoint=ENDPOINT):  # fmt: skip
    """Clave completada con fechas arbitrarias, fabricada por el dueño. Devuelve su id."""
    return _owner_transaction(
        company_id,
        [
            (f"ALTER TABLE {TABLE} DISABLE TRIGGER core_idempotencykey_insert_guard", None),
            (
                f"INSERT INTO {TABLE} (company_id, user_id, endpoint, key, request_hash, "  # noqa: S608
                "response_status, response_body, created_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, 201, %s, %s, %s) RETURNING id",
                [company_id, user_id, endpoint, key, request_hash, body, created, expires],
            ),
            ("SET CONSTRAINTS ALL IMMEDIATE", None),
            (f"ALTER TABLE {TABLE} ENABLE TRIGGER core_idempotencykey_insert_guard", None),
        ],
    )[0][0]


def expired_key(ctx, user=None, **kwargs):
    now = timezone.now()
    return forge_key(
        ctx.company.pk,
        (user or ctx.user).pk,
        created=now - 30 * HOURS,
        expires=now - 6 * HOURS,
        **kwargs,
    )


def _wipe(company_id):
    """El dueño borra todas las claves de la empresa (también las vigentes)."""
    _owner_transaction(
        company_id,
        [
            (f"ALTER TABLE {TABLE} DISABLE TRIGGER core_idempotencykey_guard", None),
            (f"DELETE FROM {TABLE}", None),  # noqa: S608
            (f"ALTER TABLE {TABLE} ENABLE TRIGGER core_idempotencykey_guard", None),
        ],
    )


def _new_company(tag_prefix, with_ledger=False):
    tag = uuid.uuid4().hex[:10]
    company = Company.all_objects.create(name=f"{tag_prefix} {tag}")
    user = User.objects.create_user(f"{tag_prefix.lower()}-{tag}@example.com", "x")
    Membership.objects.create(user=user, company=company, role=Role.ADMIN)
    ledger, od = {}, None
    if with_ledger:
        with company_context(company):
            ledger = {
                code: services.create_account(code=code, name=name, user=user)
                for code, name in LEDGER.items()
            }
            od = od_journal()
    return SimpleNamespace(company=company, user=user, ledger=ledger, od=od)


@pytest.fixture(scope="module")
def env(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        return _new_company("Caducidad", with_ledger=True)


@pytest.fixture
def ctx(env, django_db_blocker):
    """Sin transacción de pytest-django; al terminar, ninguna clave queda en la empresa."""
    with django_db_blocker.unblock():
        try:
            yield env
        finally:
            _wipe(env.company.pk)


def _keys(ctx):
    with company_context(ctx.company):
        return list(IdempotencyKey.objects.order_by("id"))


def _body(ctx, description):
    return {
        "journal": ctx.od.pk,
        "document_reference": DOCUMENT,
        "date": "2026-03-02",
        "description": description,
        "lines": [
            {"account": ctx.ledger["601"].pk, "debit": "500"},
            {"account": ctx.ledger["571"].pk, "credit": "500"},
        ],
    }


def _post(ctx, body, key):
    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {access_token_for(ctx.user, ctx.company)}",
        HTTP_HOST=company_host(ctx.company),
        HTTP_IDEMPOTENCY_KEY=key,
    )
    return client.post("/api/accounting/entries/", body, format="json")


def _entries(ctx, description):
    with company_context(ctx.company):
        return JournalEntry.objects.filter(description=description).count()


# --------------------------------------------------------------------- caducidad


def test_expired_key_can_be_reused_with_any_content(ctx):
    key = uuid.uuid4().hex
    old = expired_key(ctx, key=key)
    description = f"Reutiliza {key[:8]}"
    response = _post(ctx, _body(ctx, description), key)
    assert response.status_code == 201
    assert "Idempotent-Replayed" not in response
    rows = _keys(ctx)
    assert len(rows) == 1
    assert rows[0].pk != old
    assert rows[0].expires_at - rows[0].created_at == idempotency.KEY_TTL
    assert _entries(ctx, description) == 1


def test_expired_key_with_same_content_is_not_replayed_and_creates_a_new_entry(ctx):
    """Documentado: un reintento pasadas 24 h crea un asiento nuevo."""
    key = uuid.uuid4().hex
    description = f"Tarde {key[:8]}"
    body = _body(ctx, description)
    assert _post(ctx, body, key).status_code == 201
    _wipe(ctx.company.pk)  # simula que la clave de la primera ya caducó y se purgó...
    expired_key(ctx, key=key, request_hash=idempotency.request_hash(body))  # ...o no
    again = _post(ctx, body, key)
    assert again.status_code == 201
    assert "Idempotent-Replayed" not in again
    assert again.json() != {"fabricada": True}
    assert _entries(ctx, description) == 2


def test_key_valid_until_the_last_second_is_replayed(ctx):
    key = uuid.uuid4().hex
    now = timezone.now()
    body = _body(ctx, f"Casi {key[:8]}")
    forge_key(
        ctx.company.pk,
        ctx.user.pk,
        key=key,
        created=now - idempotency.KEY_TTL + datetime.timedelta(minutes=1),
        expires=now + datetime.timedelta(minutes=1),
        request_hash=idempotency.request_hash(body),
    )
    response = _post(ctx, body, key)
    assert response["Idempotent-Replayed"] == "true"
    assert response.json() == {"fabricada": True}


# --------------------------------------------------------------------- purga


def test_purge_removes_only_expired_keys_of_every_company(ctx):
    other = _new_company("Caducidad otra")
    try:
        expired_key(ctx, key="vieja")
        valid = forge_key(
            ctx.company.pk,
            ctx.user.pk,
            key="nueva",
            created=timezone.now(),
            expires=timezone.now() + idempotency.KEY_TTL,
        )
        expired_key(other, key="vieja")
        call_command("purge_expired_cache")
        assert [k.pk for k in _keys(ctx)] == [valid]
        assert _keys(other) == []
    finally:
        _wipe(other.company.pk)


def test_purge_returns_the_number_deleted_and_is_idempotent(ctx):
    for n in range(3):
        expired_key(ctx, key=f"k{n}")
    assert idempotency.purge_expired() >= 3
    assert _keys(ctx) == []
    assert idempotency.purge_expired() == 0


def test_purge_works_in_batches(ctx):
    for n in range(5):
        expired_key(ctx, key=f"lote{n}")
    assert idempotency.purge_expired(batch_size=2) >= 5
    assert _keys(ctx) == []


def test_purge_keeps_a_key_that_expires_soon(ctx):
    now = timezone.now()
    almost = forge_key(
        ctx.company.pk,
        ctx.user.pk,
        key="casi",
        created=now - idempotency.KEY_TTL + datetime.timedelta(minutes=1),
        expires=now + datetime.timedelta(minutes=1),
    )
    idempotency.purge_expired()
    assert [k.pk for k in _keys(ctx)] == [almost]


def test_purge_includes_inactive_companies(ctx):
    other = _new_company("Caducidad inactiva")
    try:
        expired_key(other, key="vieja")
        with company_context(other.company):
            Company.objects.update(is_active=False)
        idempotency.purge_expired()
        assert _keys(other) == []
    finally:
        _wipe(other.company.pk)


# --------------------------------------------------------------------- garantías


def _app_sql_error(ctx, sql, params=None):
    with (
        pytest.raises(DatabaseError) as excinfo,
        company_context(ctx.company),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(sql, params)
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def test_bulk_delete_mixing_expired_and_valid_keys_deletes_nothing(ctx):
    expired_key(ctx, key="vieja")
    forge_key(
        ctx.company.pk,
        ctx.user.pk,
        key="nueva",
        created=timezone.now(),
        expires=timezone.now() + idempotency.KEY_TTL,
    )
    assert _app_sql_error(ctx, f"DELETE FROM {TABLE}") == CHECK_VIOLATION  # noqa: S608
    assert len(_keys(ctx)) == 2


def test_app_role_can_delete_an_expired_key(ctx):
    expired_key(ctx, key="vieja")
    with company_context(ctx.company), connection.cursor() as cursor:
        cursor.execute(f"DELETE FROM {TABLE}")  # noqa: S608
        assert cursor.rowcount == 1


def test_app_role_cannot_disable_the_insert_guard(ctx):
    state = _app_sql_error(
        ctx, f"ALTER TABLE {TABLE} DISABLE TRIGGER core_idempotencykey_insert_guard"
    )
    assert state == INSUFFICIENT_PRIVILEGE


def test_app_role_cannot_backdate_a_key(ctx):
    """El rol de la aplicación envía fechas en el pasado: la base las sustituye."""
    with company_context(ctx.company), connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {TABLE} (company_id, user_id, endpoint, key, request_hash, "  # noqa: S608
            "created_at, expires_at) VALUES (%s, %s, 'POST /x/', 'antigua', repeat('a', 64), "
            "now() - interval '30 hours', now() - interval '6 hours') "
            "RETURNING created_at = now(), expires_at = now() + interval '24 hours'",
            [ctx.company.pk, ctx.user.pk],
        )
        assert cursor.fetchone() == (True, True)
        cursor.execute(f"UPDATE {TABLE} SET response_status = 201, response_body = '{{}}'")  # noqa: S608
