"""Pruebas adversariales de terceros (función 5): unicidad con variantes de mayúsculas,
espacios y caracteres parecidos, textos con caracteres invisibles, países, entrada
estricta de la API, matriz de roles, búsqueda con comodines, paginación y aislamiento.

No repite lo que ya cubren ``test_parties_api.py``, ``test_parties_services.py`` y
``test_parties_database.py``."""

from unittest import mock

import pytest

from apps.core.models import AuditLog, Membership, Role
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from apps.parties.services import PartyError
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
def api(api_for, admin_a):
    return api_for(admin_a)


def _create(user, name="Tercero", **fields):
    fields.setdefault("kind", "company")
    return party_services.create_party(user=user, name=name, **fields)


# ------------------------------------------------------------------ unicidad del código


@pytest.mark.parametrize("variant", ["cli-1", " CLI-1 ", "\tcli-1\n", "Cli-1"])
def test_code_uniqueness_ignores_case_and_surrounding_whitespace(company_a, admin_a, variant):
    with company_context(company_a):
        _create(admin_a, code="CLI-1")
        with pytest.raises(PartyError, match="código"):
            _create(admin_a, "Otro", code=variant)
        assert Party.objects.filter(code="CLI-1").count() == 1


@pytest.mark.parametrize(
    "lookalike",
    [
        "СLI1",  # C cirílica
        "ＣＬＩ１",  # ancho completo
        "CLI１",  # dígito de ancho completo
        "CLI​1",  # espacio de ancho cero
        "CLİ1",  # I con punto (turco)
        "cliı",  # i sin punto
    ],
)
def test_code_rejects_unicode_lookalikes(company_a, admin_a, lookalike):
    """Un código no ASCII se rechaza: no puede convivir con CLI1 aparentando ser el
    mismo ni colarse por la normalización a mayúsculas."""
    with company_context(company_a):
        _create(admin_a, code="CLI1")
        with pytest.raises(PartyError):
            _create(admin_a, "Parecido", code=lookalike)


@pytest.mark.parametrize("blank", ["", "   ", "　", "\t"])
def test_blank_codes_never_collide(company_a, admin_a, blank):
    with company_context(company_a):
        first = _create(admin_a, "Uno", code=blank)
        second = _create(admin_a, "Dos", code=blank)
        assert first.code == second.code == ""


def test_code_length_limit_is_after_strip(company_a, admin_a):
    with company_context(company_a):
        assert _create(admin_a, code="  " + "A" * 20 + "  ").code == "A" * 20
        with pytest.raises(PartyError, match="20"):
            _create(admin_a, "Largo", code="A" * 21)


# ------------------------------------------------------------------ unicidad del NIF


@pytest.mark.parametrize(
    "variant",
    ["ab-123", " AB-123 ", "AB - 123", "a b - 1 2 3", "AB -123", "ab\n-123"],
)
def test_tax_id_uniqueness_ignores_case_and_any_whitespace(company_a, admin_a, variant):
    with company_context(company_a):
        _create(admin_a, tax_id="AB-123")
        with pytest.raises(PartyError, match="NIF"):
            _create(admin_a, "Otro", tax_id=variant)


@pytest.mark.parametrize(
    "lookalike",
    ["АВ-123", "ＡＢ-123", "AB‐123", "AB-12３", "AB​-123", "AB­-123", "AB-123\x7f"],
)
def test_tax_id_rejects_non_ascii_or_invisible_lookalikes(company_a, admin_a, lookalike):
    with company_context(company_a):
        _create(admin_a, tax_id="AB-123")
        with pytest.raises(PartyError, match="NIF"):
            _create(admin_a, "Parecido", tax_id=lookalike)
        assert Party.objects.count() == 1


def test_tax_id_ss_is_not_folded(company_a, admin_a):
    """ "ß".upper() == "SS": el NIF no puede llevar ß (no ASCII) y "STRASSE" no colisiona
    con nada parecido."""
    with company_context(company_a):
        _create(admin_a, tax_id="STRASSE")
        with pytest.raises(PartyError):
            _create(admin_a, "Otro", tax_id="straße")


def test_tax_id_empty_and_whitespace_only_are_unset_and_repeatable(company_a, admin_a):
    with company_context(company_a):
        parties = [_create(admin_a, f"T{n}", tax_id=v) for n, v in enumerate(["", " ", "\t "])]
        assert {p.tax_id for p in parties} == {""}


def test_tax_id_length_counts_after_removing_spaces(company_a, admin_a):
    with company_context(company_a):
        spaced = " ".join("A" * 50)  # 99 caracteres, 50 sin espacios
        assert _create(admin_a, tax_id=spaced).tax_id == "A" * 50
        with pytest.raises(PartyError, match="50"):
            _create(admin_a, "Largo", tax_id="A" * 51)


def test_api_tax_id_null_is_400_not_blank(api, company_a):
    response = api.post(URL, {"name": "X", "kind": "company", "tax_id": None}, format="json")
    assert response.status_code == 400
    with company_context(company_a):
        assert not Party.objects.exists()


def test_api_very_long_values_are_400_not_500(api, company_a):
    for field in ("name", "tax_id", "code", "address", "notes", "email", "country"):
        body = {"name": "X", "kind": "company", field: "A" * 10_000}
        response = api.post(URL, body, format="json")
        assert response.status_code == 400, (field, response.status_code)
    with company_context(company_a):
        assert not Party.objects.exists()


def test_edit_to_a_case_variant_of_another_tax_id_is_rejected(company_a, admin_a):
    with company_context(company_a):
        _create(admin_a, "Uno", tax_id="N-1")
        other = _create(admin_a, "Dos", tax_id="N-2")
        with pytest.raises(PartyError, match="NIF"):
            party_services.edit_party(other, user=admin_a, tax_id=" n-1 ")
        other.refresh_from_db()
        assert other.tax_id == "N-2"


def test_edit_own_tax_id_case_variant_is_a_no_op_without_audit(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a, tax_id="N-1", code="C1")
        before = AuditLog.objects.count()
        party_services.edit_party(party, user=admin_a, tax_id="n-1", code=" c1 ")
        assert AuditLog.objects.count() == before


def test_api_race_on_tax_id_is_409_from_the_unique_constraint(api, company_a, admin_a):
    """Si la comprobación previa no ve al otro (carrera), la restricción única de la base
    responde 409 y no queda ningún duplicado."""
    with company_context(company_a):
        _create(admin_a, "Primero", tax_id="DUP-1")
    with mock.patch.object(party_services, "_check_unique"):
        response = api.post(
            URL, {"name": "Segundo", "kind": "company", "tax_id": "dup-1"}, format="json"
        )
    assert response.status_code == 409
    with company_context(company_a):
        assert Party.objects.filter(tax_id="DUP-1").count() == 1


# ------------------------------------------------------------------ textos


CONTROL_OR_BIDI = [
    "‮",  # RIGHT-TO-LEFT OVERRIDE
    "⁦",  # LEFT-TO-RIGHT ISOLATE
    "‏",  # RIGHT-TO-LEFT MARK
    "‍",  # ZERO WIDTH JOINER
    "﻿",  # BOM
    " ",  # separador de línea
    " ",  # separador de párrafo
    "\x00",
    "\x1b",
    "\r",
]


@pytest.mark.parametrize("char", CONTROL_OR_BIDI)
@pytest.mark.parametrize("field", ["name", "trade_name", "address", "city", "notes", "phone"])
def test_service_rejects_control_and_bidi_chars_inside_text(company_a, admin_a, field, char):
    fields = {"name": "Nombre", field: f"Calle{char}Mayor"}
    with company_context(company_a), pytest.raises(PartyError, match="control"):
        party_services.create_party(user=admin_a, kind="company", **fields)


@pytest.mark.parametrize("char", ["‮", " ", "\x00", "​"])
def test_api_rejects_control_chars_in_every_text_field(api, company_a, char):
    fields = ["name", "trade_name", "legal_form", "trade_register_number", "address", "city"]
    for field in [*fields, "phone", "notes", "email", "code", "country", "tax_id"]:
        body = {"name": "Nombre", "kind": "company", field: f"A{char}B"}
        response = api.post(URL, body, format="json")
        assert response.status_code == 400, (field, char)
    with company_context(company_a):
        assert not Party.objects.exists()


def test_edit_rejects_bidi_in_address_and_keeps_old_value(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a, address="Calle 1")
        with pytest.raises(PartyError):
            party_services.edit_party(party, user=admin_a, address="Calle ‮1")
        party.refresh_from_db()
        assert party.address == "Calle 1"


@pytest.mark.parametrize("blank", [" ", "　", " ", "   "])
def test_whitespace_only_name_is_rejected(company_a, admin_a, blank):
    with company_context(company_a), pytest.raises(PartyError, match="obligatorio"):
        _create(admin_a, name=blank)


# Antes DEFECTO BAJA (xfail): rellenos que se ven en blanco (letras Lo, símbolos So,
# marcas Mn) pasaban el servicio y el CHECK. Corregido en apps/core/text.py.
@pytest.mark.parametrize(
    "invisible",
    ["ㅤ", "⠀", "ᅟ", "ᅠ", "ﾠ", "᠎", "󠄀"],
)
def test_visually_blank_name_is_rejected(company_a, admin_a, invisible):
    with company_context(company_a), pytest.raises(PartyError, match="obligatorio"):
        _create(admin_a, name=f" {invisible * 3} ")
    with company_context(company_a), pytest.raises(PartyError, match="invisibles"):
        _create(admin_a, name=f"Nombre{invisible}")


def test_name_is_stripped_and_stored_exactly(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a, name="  Ñandú & Hijos, S.A.  ")
        party.refresh_from_db()
        assert party.name == "Ñandú & Hijos, S.A."


# ------------------------------------------------------------------ países


@pytest.mark.parametrize(
    "country", ["UK", "EU", "XK", "ZZ", "G", "GNQ", "", "  ", "Ｇ Ｑ", "gQ1", "Gq​"]
)
def test_invalid_country_codes_are_rejected(company_a, admin_a, country):
    with company_context(company_a), pytest.raises(PartyError, match="país|ISO"):
        _create(admin_a, country=country)


@pytest.mark.parametrize(("given", "stored"), [("cm", "CM"), (" ga ", "GA"), ("Es", "ES")])
def test_country_is_normalized(company_a, admin_a, given, stored):
    with company_context(company_a):
        assert _create(admin_a, country=given).country == stored


@pytest.mark.parametrize("value", [None, 12, ["GQ"]])
def test_country_and_code_reject_non_strings(company_a, admin_a, value):
    with company_context(company_a):
        for field in ("country", "code", "tax_id", "name"):
            fields = {"name": "X", field: value}
            with pytest.raises(PartyError):
                party_services.create_party(user=admin_a, kind="company", **fields)


# ------------------------------------------------------------------ API: estricta


@pytest.mark.parametrize(
    "body",
    [
        {"id": 999},
        {"company": 1},
        {"created_at": "2020-01-01T00:00:00Z"},
        {"created_by": 1},
        {"created_by_email": "x@example.com"},
        {"is_active": False},
        {"city": "Bata", "is_active": True},
        {"city": None},
        {"is_customer": "true"},
        {"is_customer": 1},
        {"is_supplier": None},
        {"kind": None},
        {"kind": "COMPANY"},
    ],
)
def test_edit_rejects_immutable_unknown_or_badly_typed_fields(api, company_a, admin_a, body):
    with company_context(company_a):
        party = _create(admin_a, city="Malabo")
        before = AuditLog.objects.count()
    response = api.post(f"{URL}{party.pk}/edit/", body, format="json")
    assert response.status_code == 400, response.data
    with company_context(company_a):
        fresh = Party.objects.get(pk=party.pk)
        assert (fresh.city, fresh.is_active, fresh.company_id) == ("Malabo", True, company_a.pk)
        assert AuditLog.objects.count() == before


@pytest.mark.parametrize("body", [[], "texto", 1, None, [{"name": "X"}]])
def test_create_and_edit_reject_non_object_bodies(api, company_a, admin_a, body):
    with company_context(company_a):
        party = _create(admin_a)
    assert api.post(URL, body, format="json").status_code == 400
    assert api.post(f"{URL}{party.pk}/edit/", body, format="json").status_code == 400


def test_edit_with_query_params_is_400(api, company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
    response = api.post(f"{URL}{party.pk}/edit/?city=Bata", {"city": "Bata"}, format="json")
    assert response.status_code == 400


@pytest.mark.parametrize("pid", ["0", "-1", "abc", "1.0", "99999999999999999999999"])
def test_detail_with_malformed_or_huge_id_is_404_not_500(api, pid):
    assert api.get(f"{URL}{pid}/").status_code == 404
    assert api.post(f"{URL}{pid}/edit/", {"city": "X"}, format="json").status_code == 404


# ------------------------------------------------------------------ matriz de roles


def _role_user(make_user, company, role, active=True):
    user = make_user(f"{role}-{active}.adv@example.com")
    Membership.objects.create(user=user, company=company, role=role, is_active=active)
    return user


@pytest.mark.parametrize(
    ("role", "active", "can_read", "can_write"),
    [
        (Role.ADMIN, True, True, True),
        (Role.ACCOUNTANT, True, True, True),
        (Role.VIEWER, True, True, False),
        (Role.ADMIN, False, False, False),
        (Role.ACCOUNTANT, False, False, False),
    ],
)
def test_role_matrix_for_every_party_endpoint(
    api_for, make_user, company_a, admin_a, role, active, can_read, can_write
):
    with company_context(company_a):
        party = _create(admin_a, "Objetivo")
        before = AuditLog.objects.count()
    client = api_for(_role_user(make_user, company_a, role, active))
    read = 200 if can_read else 403
    assert client.get(URL).status_code == read
    assert client.get(f"{URL}{party.pk}/").status_code == read
    writes = [
        (URL, {"name": "Nuevo", "kind": "company"}),
        (f"{URL}{party.pk}/edit/", {"city": "Bata"}),
        (f"{URL}{party.pk}/deactivate/", {}),
        (f"{URL}{party.pk}/activate/", {}),
    ]
    for url, body in writes:
        status_code = client.post(url, body, format="json").status_code
        assert (status_code < 300) is can_write, (url, status_code)
        if not can_write:
            assert status_code == 403
    if not can_write:
        with company_context(company_a):
            assert AuditLog.objects.count() == before
            assert Party.objects.count() == 1


def test_accountant_cannot_require_party_on_an_account(api_for, make_user, company_a, admin_a):
    from apps.accounting import services as accounting

    with company_context(company_a):
        account = accounting.create_account(code="411", name="Clientes", user=admin_a)
    client = api_for(_role_user(make_user, company_a, Role.ACCOUNTANT))
    url = f"/api/accounting/accounts/{account.pk}/require-party/"
    assert client.post(url, {}, format="json").status_code == 403
    with company_context(company_a):
        account.refresh_from_db()
        assert account.requires_party is False


# ------------------------------------------------------------------ búsqueda


@pytest.fixture
def searchable(company_a, admin_a):
    with company_context(company_a):
        return {
            name: _create(admin_a, name, **extra)
            for name, extra in [
                ("A_B", {}),
                ("AXB", {}),
                ("50% descuento", {}),
                ("Barra \\ invertida", {}),
                ("Comillas ' y \"", {"tax_id": "Q'1"}),
                ("Otro", {"tax_id": "N%1"}),
            ]
        }


def _names(api, search):
    response = api.get(URL, {"search": search})
    assert response.status_code == 200, response.data
    return sorted(p["name"] for p in response.data["results"])


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("_", ["A_B"]),
        ("%", ["50% descuento", "Otro"]),
        ("\\", ["Barra \\ invertida"]),
        ("'", ["Comillas ' y \""]),
        ('"', ["Comillas ' y \""]),
        ("' OR 1=1 --", []),
        ("%' OR '1'='1", []),
        ("a_b", ["A_B"]),
        ("[a-z]", []),
        (".*", []),
    ],
)
def test_search_treats_wildcards_and_sql_as_literals(api, searchable, search, expected):
    assert _names(api, search) == expected


def test_search_never_crosses_companies(api_for, admin_a, admin_b, company_a, company_b):
    with company_context(company_b):
        make_party(admin_b, "Secreto de B", code="SECRET", tax_id="SECRETO-1")
    client = api_for(admin_a)
    for term in ("Secreto", "SECRET", "secreto-1", "%", "_", ""):
        response = client.get(URL, {"search": term})
        assert response.status_code == 200
        assert response.data["count"] == 0


def test_search_of_only_whitespace_lists_everything(api, searchable):
    assert len(_names(api, "     ")) == len(searchable)


# ------------------------------------------------------------------ paginación


@pytest.mark.parametrize(
    "page",
    ["1.0", "+1", "-1", " 1", "١", "１", "1e0", "0x1", "", "99999999999999999999"],
)
def test_list_rejects_malformed_page_numbers(api, page):
    assert api.get(URL, {"page": page}).status_code == 400


def test_list_page_after_the_last_is_404_and_page_size_is_not_accepted(api, company_a, admin_a):
    with company_context(company_a):
        _create(admin_a)
    assert api.get(URL, {"page": "1"}).status_code == 200
    assert api.get(URL, {"page": "2"}).status_code == 404
    assert api.get(URL, {"page": "9223372036854775807"}).status_code == 404
    assert api.get(URL, {"page_size": "1000"}).status_code == 400


def test_empty_list_has_page_1(api):
    response = api.get(URL)
    assert response.status_code == 200 and response.data["count"] == 0
    assert api.get(URL, {"page": "1"}).status_code == 200


def test_pagination_boundary_is_stable_with_equal_names(api, company_a, admin_a):
    """Con 51 terceros del mismo nombre, el orden por (nombre, id) reparte cada uno en una
    sola página: ninguno se repite ni se pierde entre páginas."""
    with company_context(company_a):
        ids = {_create(admin_a, "Igual").pk for _ in range(51)}
    first = api.get(URL).data
    second = api.get(URL, {"page": "2"}).data
    seen = [p["id"] for p in first["results"]] + [p["id"] for p in second["results"]]
    assert len(seen) == 51 and set(seen) == ids


# ------------------------------------------------------------------ aislamiento


def test_member_of_both_companies_cannot_edit_b_party_from_a(
    api_for, admin_a, admin_b, company_a, company_b
):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    with company_context(company_b):
        foreign = make_party(admin_b, "De B")
    client = api_for(admin_a, company_a)
    assert client.get(f"{URL}{foreign.pk}/").status_code == 404
    assert client.post(f"{URL}{foreign.pk}/edit/", {"city": "X"}, format="json").status_code == 404
    assert client.post(f"{URL}{foreign.pk}/deactivate/", {}, format="json").status_code == 404
    assert client.post(f"{URL}{foreign.pk}/activate/", {}, format="json").status_code == 404
    with company_context(company_b):
        foreign.refresh_from_db()
        assert foreign.city == "" and foreign.is_active


def test_service_rejects_a_party_object_of_another_company(company_a, company_b, admin_a, admin_b):
    with company_context(company_b):
        foreign = make_party(admin_b, "De B")
    with company_context(company_a):
        with pytest.raises(PartyError, match="no existe"):
            party_services.edit_party(foreign, user=admin_a, city="X")
        with pytest.raises(PartyError, match="no existe"):
            party_services.set_party_active(foreign, is_active=False, user=admin_a)


def test_forged_party_object_with_company_a_but_id_of_b_is_not_found(
    company_a, company_b, admin_a, admin_b
):
    """Un objeto manipulado (company_id de A, pk de un tercero de B) no encuentra nada:
    la RLS oculta la fila al bloquearla."""
    with company_context(company_b):
        foreign = make_party(admin_b, "De B")
    forged = Party(pk=foreign.pk, company_id=company_a.pk, name="x", kind="company")
    with company_context(company_a), pytest.raises(Party.DoesNotExist):
        party_services.set_party_active(forged, is_active=False, user=admin_a)
    with company_context(company_b):
        assert Party.objects.get(pk=foreign.pk).is_active


def test_audit_of_party_changes_is_not_visible_from_another_company(
    api_for, admin_a, admin_b, company_a, company_b
):
    with company_context(company_a):
        party = make_party(admin_a, "Auditado")
        party_services.edit_party(party, user=admin_a, city="Bata")
    with company_context(company_b):
        assert not AuditLog.objects.filter(
            object_type="parties.Party", object_id=str(party.pk)
        ).exists()
