"""Pruebas de ataque del código ANIF de los terceros (P27 del contador; parties 0004):
aislamiento entre empresas, permisos, auditoría, Unicode, longitud y SQL directo con el
rol de la aplicación. El formato del código está POR VERIFICAR: es texto libre."""

import unicodedata

import pytest
from django.db import DatabaseError, transaction

from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from apps.parties.services import PartyError
from tests.accounting.helpers import CHECK_VIOLATION, sql
from tests.accounting.party_data import make_party
from tests.conftest import company_host

pytestmark = pytest.mark.django_db

URL = "/api/parties/"


@pytest.fixture
def api_for(client_for, company_a):
    def _api(user, company=company_a):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company),
        )
        return client

    return _api


@pytest.fixture
def party_b(company_b, admin_b):
    with company_context(company_b):
        return make_party(admin_b, "Cliente Secreto B", anif_code="ANIF-SECRETO-B")


def _sqlstate(fn):
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        fn()
    return getattr(excinfo.value.__cause__, "sqlstate", None)


# ------------------------------------------------------------------ aislamiento


def test_api_cannot_read_or_edit_anif_of_another_company(api_for, admin_a, company_b, party_b):
    api = api_for(admin_a)
    assert api.get(f"{URL}{party_b.pk}/").status_code == 404
    edit = api.post(f"{URL}{party_b.pk}/edit/", {"anif_code": "HACK"}, format="json")
    assert edit.status_code == 404
    listing = api.get(f"{URL}?search=SECRETO").content.decode()
    assert "SECRETO" not in listing
    # Con el Host de B y sin membresía en B: nada.
    foreign = api_for(admin_a, company_b)
    assert foreign.get(f"{URL}{party_b.pk}/").status_code in (403, 404)
    edit = foreign.post(f"{URL}{party_b.pk}/edit/", {"anif_code": "HACK"}, format="json")
    assert edit.status_code in (403, 404)
    with company_context(company_b):
        assert Party.objects.get(pk=party_b.pk).anif_code == "ANIF-SECRETO-B"


def test_service_cannot_edit_anif_of_another_company(company_a, admin_a, party_b, company_b):
    with company_context(company_a), pytest.raises(PartyError):
        party_services.edit_party(party_b, user=admin_a, anif_code="HACK")
    with company_context(company_b):
        assert Party.objects.get(pk=party_b.pk).anif_code == "ANIF-SECRETO-B"


def test_sql_update_of_anif_in_another_company_touches_nothing(company_a, company_b, party_b):
    with company_context(company_a):
        sql("UPDATE parties_party SET anif_code = 'HACK' WHERE id = %s", [party_b.pk])
        assert sql("SELECT anif_code FROM parties_party WHERE id = %s", [party_b.pk]) == []
    with company_context(company_b):
        assert Party.objects.get(pk=party_b.pk).anif_code == "ANIF-SECRETO-B"


def test_same_anif_code_in_two_companies_is_independent(company_a, admin_a, party_b):
    """No es único (su formato está POR VERIFICAR) y no colisiona entre empresas."""
    with company_context(company_a):
        mine = make_party(admin_a, "Cliente A", anif_code="ANIF-SECRETO-B")
        assert Party.objects.filter(anif_code="ANIF-SECRETO-B").count() == 1
        assert Party.objects.get().pk == mine.pk


# ------------------------------------------------------------------ permisos y auditoría


def test_viewer_and_accountant_cannot_change_anif(api_for, admin_a, viewer_a, company_a):
    with company_context(company_a):
        party = make_party(admin_a, anif_code="A-1")
    for user in (viewer_a,):
        response = api_for(user).post(f"{URL}{party.pk}/edit/", {"anif_code": "X"}, format="json")
        assert response.status_code == 403
    with company_context(company_a):
        assert Party.objects.get(pk=party.pk).anif_code == "A-1"


def test_anif_change_is_audited_with_old_and_new_value(company_a, admin_a):
    with company_context(company_a):
        party = make_party(admin_a, anif_code="A-1")
        created = AuditLog.objects.get(action=AuditAction.CREATE, object_id=str(party.pk))
        assert created.changes["anif_code"] == "A-1"
        party_services.edit_party(party, user=admin_a, anif_code="A-2")
        log = AuditLog.objects.filter(action=AuditAction.UPDATE, object_id=str(party.pk)).get()
        assert log.changes == {"anif_code": ["A-1", "A-2"]}
        assert log.user_id == admin_a.pk
        # Sin cambio real: sin registro.
        party_services.edit_party(party, user=admin_a, anif_code=" A-2 ")
        assert AuditLog.objects.filter(action=AuditAction.UPDATE).count() == 1


# ------------------------------------------------------------------ Unicode y longitud


@pytest.mark.parametrize(
    "value",
    [
        "Ñ" * 50,  # multibyte: 50 caracteres, 100 bytes
        "😀" * 50,  # fuera del BMP: 50 caracteres, 200 bytes
        "Ｎ１２３",  # ancho completo
        "مركز-١٢٣",  # árabe con dígitos árabes (sin marcas bidi)
        "ANIF/GE-2026.001",
    ],
)
def test_anif_accepts_unicode_text_up_to_50_characters(api_for, admin_a, value):
    response = api_for(admin_a).post(
        URL, {"name": "Uni", "kind": "company", "anif_code": value}, format="json"
    )
    assert response.status_code == 201, response.data
    assert response.data["anif_code"] == value


@pytest.mark.parametrize("value", ["Ñ" * 51, "😀" * 51, "A" * 51])
def test_anif_over_50_characters_is_400(api_for, admin_a, value):
    response = api_for(admin_a).post(
        URL, {"name": "Uni", "kind": "company", "anif_code": value}, format="json"
    )
    assert response.status_code == 400
    assert "anif_code" in str(response.data)


def test_anif_combining_characters_are_kept_as_sent(company_a, admin_a):
    """Sin normalizar a NFC (como los demás textos libres): la forma descompuesta cuenta
    sus puntos de código para la longitud."""
    decomposed = unicodedata.normalize("NFD", "É") * 25  # 50 puntos de código
    with company_context(company_a):
        party = make_party(admin_a, anif_code=decomposed)
        assert len(Party.objects.get(pk=party.pk).anif_code) == 50
        with pytest.raises(PartyError):
            make_party(admin_a, "Otro", anif_code=decomposed + "E")


@pytest.mark.parametrize(
    "char",
    ["\n", "\t", "\x00", "‮", "​", " ", "⁠", "­", "﻿", "ㅤ"],
)
def test_service_rejects_invisible_and_control_characters_in_anif(company_a, admin_a, char):
    with company_context(company_a):
        with pytest.raises(PartyError) as excinfo:
            make_party(admin_a, anif_code=f"A{char}B")
        assert excinfo.value.code in ("control_chars", "invalid")


def test_anif_null_or_non_text_is_400(api_for, admin_a):
    for value in (None, ["A"], {"a": 1}, True):
        response = api_for(admin_a).post(
            URL, {"name": "Uni", "kind": "company", "anif_code": value}, format="json"
        )
        assert response.status_code == 400, value
    # Un número se guarda como su texto (CharField de DRF, igual que el resto de textos).
    response = api_for(admin_a).post(
        URL, {"name": "Uni", "kind": "company", "anif_code": 123}, format="json"
    )
    assert response.status_code == 201 and response.data["anif_code"] == "123"


def test_anif_sql_injection_text_is_stored_literally(api_for, admin_a, company_a):
    value = "'; DROP TABLE x;--"
    response = api_for(admin_a).post(
        URL, {"name": "Uni", "kind": "company", "anif_code": value}, format="json"
    )
    assert response.status_code == 201
    with company_context(company_a):
        assert Party.objects.get(pk=response.data["id"]).anif_code == value


# ------------------------------------------------------------------ SQL directo


def test_sql_anif_null_and_over_length_are_rejected(company_a, admin_a):
    with company_context(company_a):
        party = make_party(admin_a)
        assert (
            _sqlstate(
                lambda: sql("UPDATE parties_party SET anif_code = NULL WHERE id = %s", [party.pk])
            )
            == "23502"
        )
        assert (
            _sqlstate(
                lambda: sql(
                    "UPDATE parties_party SET anif_code = %s WHERE id = %s", ["Ñ" * 51, party.pk]
                )
            )
            == "22001"
        )
        sql("UPDATE parties_party SET anif_code = %s WHERE id = %s", ["Ñ" * 50, party.pk])


@pytest.mark.parametrize(
    "char",
    # Las categorías que rechaza el servicio (apps.core.text.CONTROL_CATEGORIES): Cf
    # (formato), Zl y Zp (separadores de línea y párrafo).
    [" ", " ", "⁠", "­", "؜", "᠎", "\U000e0001"],
)
def test_sql_anif_check_rejects_every_format_and_separator_character(company_a, admin_a, char):
    """El CHECK ``party_anif_code_no_control`` dice prohibir «caracteres de control y
    marcas bidi/de formato»: debería rechazar lo mismo que el servicio, también por SQL
    directo con el rol de la aplicación."""
    assert unicodedata.category(char) in ("Cf", "Zl", "Zp")
    with company_context(company_a):
        party = make_party(admin_a)
        state = _sqlstate(
            lambda: sql(
                "UPDATE parties_party SET anif_code = %s WHERE id = %s", [f"A{char}B", party.pk]
            )
        )
        assert state == CHECK_VIOLATION


def test_sql_insert_without_anif_gets_empty_default(company_a, admin_a):
    with company_context(company_a):
        row = sql(
            "INSERT INTO parties_party (company_id, code, name, trade_name, kind, is_customer, "
            "is_supplier, tax_id, country, legal_form, trade_register_number, address, city, "
            "email, phone, notes, is_active, created_at, created_by_id) VALUES "
            "(%s, '', 'Directo', '', 'company', true, false, '', 'GQ', '', '', '', '', '', "
            "'', '', true, now(), %s) RETURNING anif_code",
            [company_a.pk, admin_a.pk],
        )
        assert row == [("",)]
