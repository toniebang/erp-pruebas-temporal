"""Pruebas adversariales de Idempotency-Key (complementan test_idempotency.py).

Contenido de la petición: la huella es el SHA-256 del JSON canónico de ``request.data``
(claves ordenadas a todos los niveles, sin espacios, escapes resueltos). Por eso:
- el orden de las claves (también dentro de las líneas), los espacios y los escapes
  ``\\uXXXX`` no cambian la huella: es la misma petición;
- el orden de las LÍNEAS sí la cambia (una lista es ordenada): petición distinta, 422;
- ``"100"`` y ``"100.00"`` son textos distintos: petición distinta, 422. Es la opción
  conservadora (como Stripe): la clave identifica el cuerpo tal como se envió, sin
  interpretar los importes. El cliente debe repetir exactamente el mismo cuerpo;
- un importe como número (``100``) lo rechaza el serializador (400): no se guarda nada.

Alcance: membresía perdida, otra empresa activa (Host de otra empresa). Errores 500 a mitad.
Purga y garantías de la tabla frente a SQL directo del rol de la aplicación.
"""

import datetime
import json

import pytest
from django.db import DatabaseError, connection, transaction
from django.http import QueryDict

from apps.accounting import services
from apps.accounting.models import JournalEntry
from apps.core import idempotency
from apps.core.models import AuditLog, IdempotencyKey, Membership, Role
from apps.core.tenancy import company_context

from .helpers import CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE, od_journal
from .test_idempotency import BASE, HEADER, KEY, _body, _client, _counts, _keys, _post

pytestmark = pytest.mark.django_db

ENTRIES = f"{BASE}/entries/"


@pytest.fixture
def setup(company_a, ledger_a, admin_a):
    with company_context(company_a):
        od = od_journal()
    return {"company": company_a, "ledger": ledger_a, "od": od}


@pytest.fixture
def client(setup, admin_a, client_for):
    return _client(client_for, admin_a, setup["company"])


def _raw_post(client, raw: str, key=KEY, path=ENTRIES, **extra):
    if key is not None:
        extra[HEADER] = key
    return client.post(path, raw, content_type="application/json", **extra)


# --------------------------------------------------------------------- huella del contenido


def test_fingerprint_ignores_key_order_inside_lines(setup, client):
    body = _body(setup["ledger"], setup["od"])
    first = _post(client, body)
    assert first.status_code == 201
    reordered = dict(body)
    reordered["lines"] = [dict(reversed(list(line.items()))) for line in body["lines"]]
    again = _post(client, reordered)
    assert again.status_code == 201
    assert again["Idempotent-Replayed"] == "true"
    assert again.content == first.content
    assert _counts(setup["company"])[0] == 1


def test_fingerprint_ignores_whitespace_and_unicode_escapes(setup, client):
    body = _body(setup["ledger"], setup["od"], description="Compra de café")
    first = _raw_post(client, json.dumps(body, ensure_ascii=False))
    assert first.status_code == 201
    escaped = json.dumps(body, ensure_ascii=True, indent=7)  # "café" y saltos de línea
    assert "\\u00e9" in escaped
    again = _raw_post(client, escaped)
    assert again["Idempotent-Replayed"] == "true"
    assert again.content == first.content


def test_line_order_is_part_of_the_request(setup, client):
    """Las líneas son una lista ordenada: con otro orden es otra petición (422)."""
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body).status_code == 201
    swapped = dict(body, lines=list(reversed(body["lines"])))
    response = _post(client, swapped)
    assert response.status_code == 422
    assert _counts(setup["company"])[0] == 1


@pytest.mark.parametrize("second_amount", ["100.00", "100.0", "0100"])
def test_same_amount_written_differently_is_another_request(setup, client, second_amount):
    """Decisión documentada: la huella no normaliza importes; "100" y "100.00" son dos
    cuerpos distintos -> 422 y no se crea un segundo asiento."""
    assert _post(client, _body(setup["ledger"], setup["od"], amount="100")).status_code == 201
    before = _counts(setup["company"])
    response = _post(client, _body(setup["ledger"], setup["od"], amount=second_amount))
    assert response.status_code == 422
    assert _counts(setup["company"]) == before


def test_amount_as_number_is_rejected_and_the_key_stays_free(setup, client):
    body = _body(setup["ledger"], setup["od"])
    body["lines"][0]["debit"] = 500
    body["lines"][1]["credit"] = 500
    response = _post(client, body)
    assert response.status_code == 400
    assert "texto" in json.dumps(response.json(), ensure_ascii=False)
    assert _counts(setup["company"]) == (0, _counts(setup["company"])[1], 0)
    # La misma clave sirve después con el cuerpo correcto (no 422, no repetición).
    fixed = _post(client, _body(setup["ledger"], setup["od"], amount="500"))
    assert fixed.status_code == 201
    assert "Idempotent-Replayed" not in fixed


def test_empty_json_object_and_absent_body_have_the_same_fingerprint():
    assert idempotency.request_hash({}) == idempotency.request_hash(QueryDict())


@pytest.mark.parametrize("path_kind", ["create", "reverse"])
@pytest.mark.parametrize("raw", ["", "{}"], ids=["sin-cuerpo", "objeto-vacio"])
def test_empty_body_is_400_and_does_not_store_the_key(setup, client, path_kind, raw):
    if path_kind == "create":
        path = ENTRIES
    else:
        entry_id = _post(client, _body(setup["ledger"], setup["od"]), key=None).json()["id"]
        path = f"{ENTRIES}{entry_id}/reverse/"
    before = _counts(setup["company"])
    response = _raw_post(client, raw, path=path)
    assert response.status_code == 400
    assert _counts(setup["company"]) == before


def test_malformed_json_is_400_before_claiming_the_key(setup, client):
    response = _raw_post(client, '{"journal": ')
    assert response.status_code == 400
    assert _counts(setup["company"])[2] == 0


def test_top_level_list_body_is_400_and_does_not_store_the_key(setup, client):
    response = _raw_post(client, json.dumps([_body(setup["ledger"], setup["od"])]))
    assert response.status_code == 400
    assert _counts(setup["company"])[2] == 0


# --------------------------------------------------------------------- formato de la clave


def test_repeated_header_joined_by_a_proxy_is_rejected(setup, client):
    """Una cabecera repetida llega unida por ", " (RFC 9110 5.3): lleva un espacio, 400."""
    response = _post(client, _body(setup["ledger"], setup["od"]), key=f"{KEY}, {KEY}")
    assert response.status_code == 400
    assert _counts(setup["company"])[2] == 0


def test_repeated_header_joined_without_space_is_a_different_key(setup, client):
    """Unida sin espacio ("a,a") es una clave válida, pero distinta de "a": no repite la
    respuesta de "a" (documenta el comportamiento: el cliente no debe repetir la cabecera)."""
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body, key="a").status_code == 201
    joined = _post(client, body, key="a,a")
    assert joined.status_code == 201
    assert "Idempotent-Replayed" not in joined
    assert _counts(setup["company"])[0] == 2


def test_keys_are_case_sensitive(setup, client):
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body, key="ABC").status_code == 201
    other = _post(client, body, key="abc")
    assert "Idempotent-Replayed" not in other
    assert _counts(setup["company"])[0] == 2


@pytest.mark.parametrize("key", ["a" * 254 + "ñ", " clave", "clave\x00", "é" * 128, "​clave"])
def test_non_ascii_or_invisible_keys_within_255_chars_are_rejected(setup, client, key):
    before = _counts(setup["company"])
    response = _post(client, _body(setup["ledger"], setup["od"]), key=key)
    assert response.status_code == 400
    assert _counts(setup["company"]) == before


def test_key_of_255_chars_is_replayed_and_256_never_reaches_the_table(setup, client):
    body = _body(setup["ledger"], setup["od"])
    key = "x" * 255
    first = _post(client, body, key=key)
    assert _post(client, body, key=key)["Idempotent-Replayed"] == "true"
    assert _post(client, body, key=key + "x").status_code == 400
    assert first.status_code == 201
    assert len(_keys(setup["company"])) == 1


# --------------------------------------------------------------------- alcance


def test_replay_after_losing_the_membership_is_denied(setup, user_with_role, client_for):
    accountant = user_with_role(Role.ACCOUNTANT)
    client = _client(client_for, accountant, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body).status_code == 201
    Membership.objects.filter(user=accountant).delete()
    response = _post(client, body)
    assert response.status_code == 403
    assert "Idempotent-Replayed" not in response
    assert "id" not in response.json()


def test_replay_after_membership_deactivated_is_denied(setup, user_with_role, client_for):
    accountant = user_with_role(Role.ACCOUNTANT)
    client = _client(client_for, accountant, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    assert _post(client, body).status_code == 201
    Membership.objects.filter(user=accountant).update(is_active=False)
    response = _post(client, body)
    assert response.status_code == 403
    assert "Idempotent-Replayed" not in response


def test_reversal_replay_after_losing_the_role_is_denied(setup, user_with_role, client_for):
    accountant = user_with_role(Role.ACCOUNTANT)
    client = _client(client_for, accountant, setup["company"])
    entry_id = _post(client, _body(setup["ledger"], setup["od"]), key=None).json()["id"]
    path = f"entries/{entry_id}/reverse/"
    body = {"date": "2026-03-05", "document_reference": "CORR-1"}
    assert _post(client, body, path=path).status_code == 201
    accountant.memberships.update(role=Role.VIEWER)
    response = _post(client, body, path=path)
    assert response.status_code == 403
    assert "Idempotent-Replayed" not in response


def test_same_key_and_body_with_another_company_host_never_replays_the_first_company(
    setup, admin_a, company_b, ledger_b, client_for
):
    """El cliente cambia de Host (empresa) y repite la petición: no se devuelve la respuesta de
    la empresa A (que filtraría datos de A en el contexto de B)."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    with company_context(company_b):
        od_journal()
    body = _body(setup["ledger"], setup["od"])  # ids de la empresa A
    first = _post(_client(client_for, admin_a, setup["company"]), body)
    assert first.status_code == 201
    in_b = _post(_client(client_for, admin_a, company_b), body)
    assert "Idempotent-Replayed" not in in_b
    assert in_b.status_code in (400, 404)
    assert in_b.content != first.content
    assert _counts(company_b)[0] == 0
    assert _keys(company_b) == []


def test_reversal_of_another_company_entry_with_a_used_key_is_404(
    setup, admin_a, company_b, ledger_b, admin_b, client_for
):
    """La clave usada en la reversión de un asiento de A no sirve para obtener nada desde B
    con el mismo id de asiento."""
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    client_a = _client(client_for, admin_a, setup["company"])
    entry_id = _post(client_a, _body(setup["ledger"], setup["od"]), key=None).json()["id"]
    body = {"date": "2026-03-05", "document_reference": "CORR-1"}
    path = f"entries/{entry_id}/reverse/"
    assert _post(client_a, body, path=path).status_code == 201
    response = _post(_client(client_for, admin_a, company_b), body, path=path)
    assert response.status_code == 404
    assert "Idempotent-Replayed" not in response


# --------------------------------------------------------------------- errores a mitad


def test_server_error_after_creating_the_entry_rolls_back_entry_audit_and_key(
    setup, admin_a, client_for, monkeypatch
):
    """Un 500 a mitad (después de crear el asiento) no deja asiento, auditoría ni clave;
    el reintento con la misma clave ejecuta de nuevo (no repite un 500)."""
    original = services.create_entry

    def crash(**kwargs):
        original(**kwargs)
        raise RuntimeError("fallo simulado")

    client = _client(client_for, admin_a, setup["company"])
    body = _body(setup["ledger"], setup["od"])
    before = _counts(setup["company"])
    monkeypatch.setattr(services, "create_entry", crash)
    failed = _post(client, body)
    assert failed.status_code == 500
    assert "fallo simulado" not in failed.content.decode()
    assert _counts(setup["company"]) == before
    monkeypatch.setattr(services, "create_entry", original)
    retry = _post(client, body)
    assert retry.status_code == 201
    assert "Idempotent-Replayed" not in retry
    assert _counts(setup["company"])[0] == before[0] + 1


def test_database_error_inside_handler_rolls_back_the_key(setup, admin_a, client_for, monkeypatch):
    def broken(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1/0")

    client = _client(client_for, admin_a, setup["company"])
    monkeypatch.setattr(services, "create_entry", broken)
    response = _post(client, _body(setup["ledger"], setup["od"]))
    assert response.status_code >= 400
    assert _counts(setup["company"])[2] == 0


def test_request_in_progress_is_409_with_retry_after_and_creates_nothing(
    setup, client, monkeypatch
):
    def busy(*args, **kwargs):
        raise idempotency.IdempotencyRequestInProgress()

    monkeypatch.setattr(idempotency, "_claim", busy)
    before = _counts(setup["company"])
    response = _post(client, _body(setup["ledger"], setup["od"]))
    assert response.status_code == 409
    assert int(response["Retry-After"]) > 0
    assert "en curso" in response.json()["detail"]
    assert _counts(setup["company"]) == before


def test_replay_body_is_the_same_json_even_if_first_response_was_indented(setup, client):
    """Con ``Accept: application/json; indent=4`` la primera respuesta va con sangría; la
    repetición devuelve el JSON guardado (compacto). El contenido JSON es el mismo."""
    body = _body(setup["ledger"], setup["od"])
    first = client.post(
        ENTRIES, body, format="json", HTTP_ACCEPT="application/json; indent=4", **{HEADER: KEY}
    )
    assert first.status_code == 201
    again = _post(client, body)
    assert again["Idempotent-Replayed"] == "true"
    assert json.loads(again.content) == json.loads(first.content)


# --------------------------------------------------------------------- purga y SQL directo


def _sql_error(sql, params=None):
    with (
        pytest.raises(DatabaseError) as excinfo,
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(sql, params)
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    return getattr(excinfo.value.__cause__, "sqlstate", None)


@pytest.fixture
def valid_key(setup, client):
    _post(client, _body(setup["ledger"], setup["od"]))
    with company_context(setup["company"]):
        return IdempotencyKey.objects.get()


def test_app_role_cannot_truncate_the_keys(valid_key, company_a):
    with company_context(company_a):
        assert _sql_error("TRUNCATE core_idempotencykey") == INSUFFICIENT_PRIVILEGE


def test_app_role_cannot_disable_the_guard_trigger(valid_key, company_a):
    with company_context(company_a):
        state = _sql_error(
            "ALTER TABLE core_idempotencykey DISABLE TRIGGER core_idempotencykey_guard"
        )
    assert state == INSUFFICIENT_PRIVILEGE


def test_app_role_cannot_skip_triggers_with_session_replication_role(valid_key, company_a):
    with company_context(company_a):
        state = _sql_error("SET LOCAL session_replication_role = replica")
    assert state == INSUFFICIENT_PRIVILEGE


def test_orm_delete_of_a_valid_key_is_rejected(valid_key, company_a):
    with company_context(company_a), pytest.raises(DatabaseError), transaction.atomic():
        IdempotencyKey.objects.filter(pk=valid_key.pk).delete()
    with company_context(company_a):
        assert IdempotencyKey.objects.filter(pk=valid_key.pk).exists()


def test_database_rejects_keys_valid_for_more_than_24_hours(company_a, admin_a):
    """Antes (xfail) el rol de la aplicación podía insertar una clave completada que
    caducaba dentro de 100 años. Ahora la fila nace pendiente (una completada se rechaza)
    y la base fija la validez a 24 h, sea cual sea el valor enviado."""
    with company_context(company_a):
        state = _sql_error(
            "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key, request_hash,"
            " response_status, response_body, created_at, expires_at) VALUES "
            "(%s, %s, 'POST /x/', 'eterna', repeat('a', 64), 201, '{}', now(), "
            "now() + interval '100 years')",
            [company_a.pk, admin_a.pk],
        )
        assert state == CHECK_VIOLATION
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO core_idempotencykey (company_id, user_id, endpoint, key,"
                " request_hash, created_at, expires_at) VALUES "
                "(%s, %s, 'POST /x/', 'eterna', repeat('a', 64), now(), "
                "now() + interval '100 years') RETURNING expires_at - created_at",
                [company_a.pk, admin_a.pk],
            )
            assert cursor.fetchone()[0] == datetime.timedelta(hours=24)
            transaction.set_rollback(True)


def test_entry_and_audit_counts_unchanged_by_replays_of_reversal_with_padded_ids(setup, client):
    """Repeticiones con la ruta escrita de formas distintas no crean nada ni auditan."""
    entry_id = _post(client, _body(setup["ledger"], setup["od"]), key=None).json()["id"]
    body = {"date": "2026-03-05", "document_reference": "CORR-1"}
    assert _post(client, body, path=f"entries/{entry_id}/reverse/").status_code == 201
    with company_context(setup["company"]):
        entries, audits = JournalEntry.objects.count(), AuditLog.objects.count()
    for path in (f"entries/{entry_id}/reverse/", f"entries/0{entry_id}/reverse/"):
        assert _post(client, body, path=path)["Idempotent-Replayed"] == "true"
    with company_context(setup["company"]):
        assert (JournalEntry.objects.count(), AuditLog.objects.count()) == (entries, audits)
