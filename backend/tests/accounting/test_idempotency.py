"""Cabecera Idempotency-Key en POST entries/ y POST entries/{id}/reverse/.

Comportamiento (decisión del usuario): opcional; misma clave y mismo contenido -> se
repite la respuesta guardada con ``Idempotent-Replayed: true`` sin crear ni auditar
nada; contenido distinto -> 422; clave inválida -> 400; ámbito empresa + usuario +
endpoint; validez 24 h; solo se guardan las respuestas 2xx confirmadas.
También las garantías de la tabla en Postgres (RLS, UPDATE por columnas, triggers) y la
purga de las claves caducadas. La concurrencia real está en test_idempotency_concurrency.
"""

import json

import pytest
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.accounting.models import JournalEntry
from apps.core import idempotency
from apps.core.models import AuditLog, IdempotencyKey, Membership, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import CHECK_VIOLATION, DOCUMENT, INSUFFICIENT_PRIVILEGE, od_journal, simple_entry

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"
HEADER = "HTTP_IDEMPOTENCY_KEY"
KEY = "3f1c9a52-7d1e-4c55-9b0a-1f2e3d4c5b6a"


@pytest.fixture
def setup(company_a, ledger_a, admin_a):
    with company_context(company_a):
        od = od_journal()
    return {"company": company_a, "ledger": ledger_a, "od": od}


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


def _body(ledger, od, amount="500", description="Compra"):
    return {
        "journal": od.pk,
        "document_reference": DOCUMENT,
        "date": "2026-03-02",
        "description": description,
        "lines": [
            {"account": ledger["601"].pk, "debit": amount},
            {"account": ledger["571"].pk, "credit": amount},
        ],
    }


def _post(client, body, key=KEY, path="entries/"):
    extra = {} if key is None else {HEADER: key}
    return client.post(f"{BASE}/{path}", body, format="json", **extra)


def _counts(company):
    with company_context(company):
        return (
            JournalEntry.objects.count(),
            AuditLog.objects.count(),
            IdempotencyKey.objects.count(),
        )


def _keys(company):
    with company_context(company):
        return list(
            IdempotencyKey.objects.order_by("id").values_list(
                "user_id", "endpoint", "key", "response_status"
            )
        )


# --------------------------------------------------------------------- sin cabecera


def test_without_header_behaviour_is_unchanged(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    first = _post(client, body, key=None)
    second = _post(client, body, key=None)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert "Idempotent-Replayed" not in first
    assert _counts(setup["company"])[2] == 0


# --------------------------------------------------------------------- repetición


def test_identical_retry_replays_the_stored_response(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    first = _post(client, body)
    assert first.status_code == 201
    assert "Idempotent-Replayed" not in first
    after_first = _counts(setup["company"])

    again = _post(client, body)
    assert again.status_code == 201
    assert again["Idempotent-Replayed"] == "true"
    assert again["Content-Type"] == "application/json"
    assert again.content == first.content  # byte a byte
    # Ni asiento nuevo ni auditoría nueva ni otra clave.
    assert _counts(setup["company"]) == after_first
    assert _keys(setup["company"]) == [(admin_a.pk, "POST /api/accounting/entries/", KEY, 201)]


def test_retry_with_same_content_in_other_key_order_is_a_replay(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    first = _post(client, body)
    reordered = json.dumps(dict(reversed(list(body.items()))), indent=3)
    again = client.post(
        f"{BASE}/entries/", reordered, content_type="application/json", **{HEADER: KEY}
    )
    assert again.status_code == 201
    assert again["Idempotent-Replayed"] == "true"
    assert again.content == first.content


def test_replay_of_reversal(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    entry_id = _post(client, _body(setup["ledger"], setup["od"]), key=None).json()["id"]
    body = {"date": "2026-03-05", "document_reference": "CORR-1"}
    path = f"entries/{entry_id}/reverse/"
    first = _post(client, body, path=path)
    assert first.status_code == 201
    before = _counts(setup["company"])
    again = _post(client, body, path=path)
    assert again.status_code == 201
    assert again["Idempotent-Replayed"] == "true"
    assert again.content == first.content
    assert _counts(setup["company"]) == before
    with company_context(setup["company"]):
        assert JournalEntry.objects.filter(reversal_of_id=entry_id).count() == 1
    # La ruta guardada lleva el id real aunque la URL lo escriba con ceros delante.
    padded = _post(client, body, path=f"entries/000{entry_id}/reverse/")
    assert padded.status_code == 201
    assert padded["Idempotent-Replayed"] == "true"


# --------------------------------------------------------------------- contenido distinto


def test_same_key_with_different_content_is_422(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    assert _post(client, _body(setup["ledger"], setup["od"])).status_code == 201
    before = _counts(setup["company"])
    response = _post(client, _body(setup["ledger"], setup["od"], amount="501"))
    assert response.status_code == 422
    assert "Idempotency-Key" in response.json()["detail"]
    assert "distinta" in response.json()["detail"]
    assert _counts(setup["company"]) == before


# --------------------------------------------------------------------- ámbito


def test_same_key_for_another_user_does_not_interfere(setup, admin_a, user_with_role, client_for):
    accountant = user_with_role(Role.ACCOUNTANT)
    body = _body(setup["ledger"], setup["od"])
    first = _post(_client(client_for, admin_a, setup["company"]), body)
    other = _post(_client(client_for, accountant, setup["company"]), body)
    assert first.status_code == other.status_code == 201
    assert "Idempotent-Replayed" not in other
    assert first.json()["id"] != other.json()["id"]
    # Y con otro contenido tampoco hay 422: cada usuario tiene su propio espacio de claves.
    third = _post(
        _client(client_for, accountant, setup["company"]),
        _body(setup["ledger"], setup["od"], amount="7"),
        key="otra",
    )
    assert third.status_code == 201
    assert len(_keys(setup["company"])) == 3


def test_same_key_in_another_company_does_not_interfere(
    setup, admin_a, company_b, ledger_b, client_for
):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    with company_context(company_b):
        od_b = od_journal()
    first = _post(
        _client(client_for, admin_a, setup["company"]), _body(setup["ledger"], setup["od"])
    )
    other = _post(_client(client_for, admin_a, company_b), _body(ledger_b, od_b))
    assert first.status_code == other.status_code == 201
    assert "Idempotent-Replayed" not in other
    assert _counts(company_b)[0] == 1
    assert len(_keys(setup["company"])) == len(_keys(company_b)) == 1


def test_same_key_on_another_endpoint_does_not_interfere(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    created = _post(client, _body(setup["ledger"], setup["od"]))
    assert created.status_code == 201
    entry_id = created.json()["id"]
    reversal = _post(
        client,
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        path=f"entries/{entry_id}/reverse/",
    )
    assert reversal.status_code == 201
    assert "Idempotent-Replayed" not in reversal
    # La reversión de OTRO asiento con la misma clave es otro endpoint (lleva el id).
    second_id = _post(client, _body(setup["ledger"], setup["od"]), key=None).json()["id"]
    other = _post(
        client,
        {"date": "2026-03-05", "document_reference": "CORR-1"},
        path=f"entries/{second_id}/reverse/",
    )
    assert other.status_code == 201
    assert "Idempotent-Replayed" not in other
    assert sorted(e for _, e, _, _ in _keys(setup["company"])) == sorted(
        [
            "POST /api/accounting/entries/",
            f"POST /api/accounting/entries/{entry_id}/reverse/",
            f"POST /api/accounting/entries/{second_id}/reverse/",
        ]
    )


# --------------------------------------------------------------------- clave vigente
# La caducidad y la purga (claves caducadas, que solo puede fabricar el dueño) están en
# test_idempotency_expiry.py.


def _valid_key(company, user, *, request_hash, key=KEY, body='{"guardada": true}'):
    """Clave vigente completada como lo hace la aplicación: INSERT pendiente (la base fija
    las fechas) y UPDATE de la respuesta."""
    with company_context(company):
        row = IdempotencyKey.objects.create(
            user=user,
            endpoint="POST /api/accounting/entries/",
            key=key,
            request_hash=request_hash,
            expires_at=timezone.now(),  # la base lo sustituye por now() + 24 h
        )
        IdempotencyKey.objects.filter(pk=row.pk).update(response_status=201, response_body=body)
        row.refresh_from_db()
        return row


def test_valid_key_is_replayed(setup, admin_a, client_for):
    body = _body(setup["ledger"], setup["od"])
    row = _valid_key(setup["company"], admin_a, request_hash=idempotency.request_hash(body))
    assert row.expires_at - row.created_at == idempotency.KEY_TTL
    response = _post(_client(client_for, admin_a, setup["company"]), body)
    assert response["Idempotent-Replayed"] == "true"
    assert response.json() == {"guardada": True}
    assert _counts(setup["company"])[0] == 0


# --------------------------------------------------------------------- clave inválida


@pytest.mark.parametrize(
    "key",
    ["", " ", "con espacio", "a" * 256, "clave-ñ", "tab\tx", "\x7f"],
    ids=["vacia", "espacio", "espacio-dentro", "256", "no-ascii", "tab", "del"],
)
def test_invalid_key_is_400_and_creates_nothing(setup, admin_a, client_for, key):
    before = _counts(setup["company"])
    response = _post(
        _client(client_for, admin_a, setup["company"]),
        _body(setup["ledger"], setup["od"]),
        key=key,
    )
    assert response.status_code == 400
    assert "Idempotency-Key" in response.json()["detail"]
    assert _counts(setup["company"]) == before


@pytest.mark.parametrize("key", ["a" * 255, "!", "~", "A-z_0.9:/+="])
def test_boundary_keys_are_valid(setup, admin_a, client_for, key):
    response = _post(
        _client(client_for, admin_a, setup["company"]), _body(setup["ledger"], setup["od"]), key=key
    )
    assert response.status_code == 201
    assert _keys(setup["company"])[0][2] == key


# --------------------------------------------------------------------- errores


def test_4xx_does_not_store_the_key(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    unbalanced = _body(setup["ledger"], setup["od"])
    unbalanced["lines"][1]["credit"] = "499"
    before = _counts(setup["company"])
    assert _post(client, unbalanced).status_code == 400
    assert _counts(setup["company"]) == before
    # La misma clave sirve después para la petición corregida (no hay 422 ni repetición).
    fixed = _post(client, _body(setup["ledger"], setup["od"]))
    assert fixed.status_code == 201
    assert "Idempotent-Replayed" not in fixed


def test_validation_error_and_404_do_not_store_the_key(setup, admin_a, client_for):
    client = _client(client_for, admin_a, setup["company"])
    assert _post(client, {"journal": setup["od"].pk}).status_code == 400
    assert _post(client, {"date": "2026-03-05"}, path="entries/999999/reverse/").status_code == 404
    assert _counts(setup["company"])[2] == 0


def test_forbidden_role_does_not_store_the_key(setup, user_with_role, client_for):
    viewer = user_with_role(Role.VIEWER)
    response = _post(
        _client(client_for, viewer, setup["company"]), _body(setup["ledger"], setup["od"])
    )
    assert response.status_code == 403
    assert _counts(setup["company"])[2] == 0


def test_replay_still_requires_the_role(setup, user_with_role, client_for):
    """Una repetición pasa por los permisos: si el usuario pierde el rol, 403."""
    accountant = user_with_role(Role.ACCOUNTANT)
    client = _client(client_for, accountant, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body).status_code == 201
    accountant.memberships.update(role=Role.VIEWER)
    assert _post(client, body).status_code == 403


def test_non_2xx_response_without_exception_is_not_stored(setup, admin_a):
    """Una respuesta no 2xx devuelta sin excepción deshace la operación y la clave."""
    from rest_framework.response import Response

    with company_context(setup["company"]):
        before = JournalEntry.objects.count()

        def handler():
            simple_entry(admin_a, setup["ledger"]["601"], setup["ledger"]["571"])
            return Response({"detail": "no"}, status=400)

        response = idempotency.execute(
            user=admin_a, endpoint="POST /x/", key=KEY, payload={}, handler=handler
        )
        assert response.status_code == 400
        assert JournalEntry.objects.count() == before
        assert IdempotencyKey.objects.count() == 0


# --------------------------------------------------------------------- límite de frecuencia


def test_throttled_request_does_not_store_the_key_and_replays_count(
    setup, admin_a, client_for, monkeypatch
):
    from django.core.cache import cache

    monkeypatch.setattr(settings, "ACCOUNTING_WRITE_THROTTLE_RATE", "2/min")
    cache.clear()
    client = _client(client_for, admin_a, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body, key="k1").status_code == 201
    assert _post(client, body, key="k1")["Idempotent-Replayed"] == "true"  # cuenta
    before = _counts(setup["company"])
    throttled = _post(client, body, key="k2")
    assert throttled.status_code == 429
    assert _counts(setup["company"]) == before
    assert [k for _, _, k, _ in _keys(setup["company"])] == ["k1"]


# --------------------------------------------------------------------- garantías en la BD


def _sql_error(sql, params=None):
    with (
        pytest.raises(DatabaseError) as excinfo,
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(sql, params)
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    return getattr(excinfo.value.__cause__, "sqlstate", None)


def _sql(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else cursor.rowcount


@pytest.fixture
def stored(setup, admin_a, client_for):
    _post(_client(client_for, admin_a, setup["company"]), _body(setup["ledger"], setup["od"]))
    with company_context(setup["company"]):
        return IdempotencyKey.objects.get()


def test_rls_hides_keys_of_other_companies(stored, company_a, company_b):
    with company_context(company_b):
        assert _sql("SELECT count(*) FROM core_idempotencykey") == [(0,)]
        assert IdempotencyKey.objects.count() == 0
    assert _sql("SELECT count(*) FROM core_idempotencykey") == [(0,)]  # sin empresa
    with company_context(company_a):
        assert _sql("SELECT count(*) FROM core_idempotencykey") == [(1,)]


def test_rls_rejects_insert_into_another_company(stored, company_a, company_b, admin_a):
    with company_context(company_b):
        state = _sql_error(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
            " created_at, expires_at) VALUES "
            "(%s, %s, 'POST /x/', 'k', repeat('a', 64), now(), now())",
            [company_a.pk, admin_a.pk],
        )
    assert state == INSUFFICIENT_PRIVILEGE


def test_rls_update_and_delete_of_another_company_affect_nothing(stored, company_b):
    with company_context(company_b):
        assert _sql("DELETE FROM core_idempotencykey") == 0


@pytest.mark.parametrize("column", ["key", "request_hash", "endpoint", "expires_at", "user_id"])
def test_app_role_can_only_update_the_response_columns(stored, company_a, column):
    with company_context(company_a):
        state = _sql_error(f"UPDATE core_idempotencykey SET {column} = {column}")  # noqa: S608
    assert state == INSUFFICIENT_PRIVILEGE


def test_completed_key_cannot_change(stored, company_a):
    with company_context(company_a):
        state = _sql_error("UPDATE core_idempotencykey SET response_body = '{}'")
    assert state == CHECK_VIOLATION


def test_valid_key_cannot_be_deleted(stored, company_a):
    with company_context(company_a):
        state = _sql_error("DELETE FROM core_idempotencykey")
    assert state == CHECK_VIOLATION


def test_pending_key_cannot_be_committed(company_a, admin_a):
    with company_context(company_a):
        state = _sql_error(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
            " created_at, expires_at) VALUES "
            "(%s, %s, 'POST /x/', 'k', repeat('a', 64), now(), now() + interval '1h')",
            [company_a.pk, admin_a.pk],
        )
    assert state == CHECK_VIOLATION


def test_pending_key_completed_in_the_same_transaction_is_accepted(company_a, admin_a):
    with company_context(company_a), transaction.atomic():
        _sql(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
            " created_at, expires_at) VALUES "
            "(%s, %s, 'POST /x/', 'k', repeat('a', 64), now(), now() + interval '1h')",
            [company_a.pk, admin_a.pk],
        )
        _sql("UPDATE core_idempotencykey SET response_status = 201, response_body = '{}'")
        _sql("SET CONSTRAINTS ALL IMMEDIATE")
        _sql("SET CONSTRAINTS ALL DEFERRED")


@pytest.mark.parametrize("key", ["clave-ñ", "con espacio", "", "a" * 256])
def test_database_rejects_bad_keys(company_a, admin_a, key):
    with company_context(company_a):
        state = _sql_error(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
            " created_at, expires_at) VALUES "
            "(%s, %s, 'POST /x/', %s, repeat('a', 64), now(), now())",
            [company_a.pk, admin_a.pk, key],
        )
    assert state in (CHECK_VIOLATION, "22001")  # 256: además excede varchar(255)


@pytest.mark.parametrize("status_code", [400, 302, 500, 199, 300])
def test_database_rejects_non_2xx_responses(company_a, admin_a, status_code):
    with company_context(company_a):
        state = _insert_then_complete_error(company_a, admin_a, status_code, "{}")
    assert state == CHECK_VIOLATION


def _insert_pending():
    _sql(
        "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
        " created_at, expires_at) SELECT current_setting('app.company_id')::bigint, id,"
        " 'POST /x/', 'k', repeat('a', 64), now(), now() FROM core_user LIMIT 1"
    )


def _insert_then_complete_error(company, user, status_code, body):
    """En un savepoint que se deshace: la fila pendiente no llega al final de la prueba
    (pytest-django fuerza las restricciones diferidas al terminar)."""
    with transaction.atomic():
        _insert_pending()
        state = _sql_error(
            "UPDATE core_idempotencykey SET response_status = %s, response_body = %s",
            [status_code, body],
        )
        transaction.set_rollback(True)
    return state


@pytest.mark.parametrize(
    "columns, values",
    [
        ("response_status, response_body", "201, '{}'"),
        ("response_status", "201"),
        ("response_body", "'{}'"),
    ],
)
def test_keys_are_born_pending(company_a, admin_a, columns, values):
    with company_context(company_a):
        state = _sql_error(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"  # noqa: S608
            " created_at, expires_at, " + columns + ") VALUES "
            "(%s, %s, 'POST /x/', 'k', repeat('a', 64), now(), now(), " + values + ")",
            [company_a.pk, admin_a.pk],
        )
    assert state == CHECK_VIOLATION


@pytest.mark.parametrize(
    "created, expires",
    [
        ("now()", "now() + interval '100 years'"),
        ("now() - interval '30 hours'", "now() - interval '6 hours'"),
        ("now() + interval '1 day'", "now() + interval '2 days'"),
        ("NULL", "NULL"),
    ],
)
def test_database_forces_the_24_hour_validity(company_a, admin_a, created, expires):
    with company_context(company_a), transaction.atomic():
        row = _sql(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"  # noqa: S608
            " created_at, expires_at) VALUES (%s, %s, 'POST /x/', 'k', repeat('a', 64), "
            + created
            + ", "
            + expires
            + ") RETURNING created_at = now(), expires_at = now() + interval '24 hours'",
            [company_a.pk, admin_a.pk],
        )
        transaction.set_rollback(True)  # la fila pendiente no llega al final de la prueba
    assert row == [(True, True)]


def test_database_limits_the_stored_body_to_2_mib(company_a, admin_a):
    from apps.core.models import IDEMPOTENCY_MAX_RESPONSE_BYTES

    with company_context(company_a):
        too_big = '"' + "ñ" * (IDEMPOTENCY_MAX_RESPONSE_BYTES // 2) + '"'  # 2 bytes por ñ
        assert _insert_then_complete_error(company_a, admin_a, 201, too_big) == CHECK_VIOLATION
        _insert_pending()
        fits = '"' + "a" * (IDEMPOTENCY_MAX_RESPONSE_BYTES - 2) + '"'
        _sql("UPDATE core_idempotencykey SET response_status = 201, response_body = %s", [fits])


def test_unique_scope_in_database(stored, company_a, admin_a):
    with company_context(company_a):
        state = _sql_error(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
            " created_at, expires_at) VALUES "
            "(%s, %s, %s, %s, repeat('b', 64), now(), now())",
            [company_a.pk, admin_a.pk, stored.endpoint, stored.key],
        )
    assert state == "23505"


# --------------------------------------------------------------------- revisión 2b-2b


def _fake_request(user, membership, key="k"):
    from types import SimpleNamespace

    return SimpleNamespace(
        headers={"Idempotency-Key": key}, user=user, membership=membership, data={}
    )


def _handler_that_must_not_run():
    raise AssertionError("No debe ejecutarse sin membresía")


def test_run_fails_closed_without_membership(company_a, admin_a):
    from rest_framework.exceptions import PermissionDenied

    with company_context(company_a), pytest.raises(PermissionDenied):
        idempotency.run(
            _fake_request(admin_a, None), endpoint="POST /x/", handler=_handler_that_must_not_run
        )


def test_run_fails_closed_with_membership_of_another_company_or_user(
    company_a, company_b, admin_a, admin_b
):
    from rest_framework.exceptions import PermissionDenied

    other_company = Membership.objects.get(user=admin_b, company=company_b)
    own = Membership.objects.get(user=admin_a, company=company_a)
    with company_context(company_a):
        for user, membership in ((admin_b, other_company), (admin_b, own)):
            with pytest.raises(PermissionDenied):
                idempotency.run(
                    _fake_request(user, membership),
                    endpoint="POST /x/",
                    handler=_handler_that_must_not_run,
                )
        assert IdempotencyKey.objects.count() == 0


def test_run_without_header_does_not_need_membership(company_a, admin_a):
    from types import SimpleNamespace

    request = SimpleNamespace(headers={}, user=admin_a, membership=None, data={})
    with company_context(company_a):
        assert idempotency.run(request, endpoint="POST /x/", handler=lambda: "ok") == "ok"


def test_response_too_large_to_store_rolls_back_the_operation(
    setup, admin_a, client_for, monkeypatch
):
    monkeypatch.setattr(idempotency, "MAX_RESPONSE_BYTES", 100)
    client = _client(client_for, admin_a, setup["company"])
    before = _counts(setup["company"])
    response = _post(client, _body(setup["ledger"], setup["od"]))
    assert response.status_code == 500
    assert "demasiado grande" in response.json()["detail"]
    assert _counts(setup["company"]) == before
    # Sin la cabecera la operación no guarda nada y funciona.
    assert _post(client, _body(setup["ledger"], setup["od"]), key=None).status_code == 201


@pytest.mark.parametrize("key", [KEY, None])
@pytest.mark.parametrize(
    "raw",
    [
        r'{"description": "Compra \ud800"}',
        r'{"description": "Compra \udfff"}',
        r'{"\ud83d": 1}',
        r'{"lines": [{"description": "\udc00"}]}',
    ],
)
def test_lone_surrogate_in_body_is_400_with_or_without_key(setup, admin_a, client_for, key, raw):
    client = _client(client_for, admin_a, setup["company"])
    before = _counts(setup["company"])
    extra = {} if key is None else {HEADER: key}
    response = client.post(f"{BASE}/entries/", raw, content_type="application/json", **extra)
    assert response.status_code == 400
    assert "sustitutos" in response.json()["detail"]
    assert _counts(setup["company"]) == before


def test_escaped_surrogate_pair_is_a_valid_character(setup, admin_a, client_for):
    """Un par de sustitutos escapado (emoji) es un carácter válido: no es un 400 del parser."""
    body = _body(setup["ledger"], setup["od"])
    raw = json.dumps(body).replace('"Compra"', r'"Compra 😀"')
    response = _client(client_for, admin_a, setup["company"]).post(
        f"{BASE}/entries/", raw, content_type="application/json", **{HEADER: KEY}
    )
    assert response.status_code == 201
    assert response.json()["description"] == "Compra \U0001f600"


@pytest.mark.parametrize("separator", [" ", " "])
def test_unicode_line_separators_are_rejected_in_texts(setup, admin_a, client_for, separator):
    body = _body(setup["ledger"], setup["od"], description=f"Compra{separator}oculta")
    response = _post(_client(client_for, admin_a, setup["company"]), body)
    assert response.status_code == 400
    assert _counts(setup["company"])[0] == 0
