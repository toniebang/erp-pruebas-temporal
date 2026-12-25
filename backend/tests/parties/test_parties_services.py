"""Servicios de terceros (función 5): alta, edición, activación, roles, auditoría con
valores anteriores y nuevos, normalización, unicidad y aislamiento entre empresas."""

import pytest

from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.parties import services
from apps.parties.countries import ISO_3166_ALPHA2
from apps.parties.models import Party, PartyKind
from apps.parties.services import PartyError

pytestmark = pytest.mark.django_db


def _create(user, name="Cliente Uno SA", **fields):
    fields.setdefault("kind", PartyKind.COMPANY)
    return services.create_party(user=user, name=name, **fields)


def _audit(party):
    return list(
        AuditLog.objects.filter(object_type="parties.Party", object_id=str(party.pk)).order_by("id")
    )


def test_iso_country_list_has_the_249_assigned_codes():
    assert len(ISO_3166_ALPHA2) == 249
    assert {"GQ", "CM", "GA", "CG", "TD", "CF", "ES", "FR"} <= ISO_3166_ALPHA2


# --------------------------------------------------------------------------- alta


def test_create_party_with_defaults_and_audit(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a, "  Cliente Uno SA  ", is_customer=True)
        assert party.name == "Cliente Uno SA"
        assert party.company_id == company_a.pk
        assert party.is_active and party.is_customer and not party.is_supplier
        assert party.country == "GQ" and party.code == "" and party.tax_id == ""
        assert party.created_by == admin_a
        (log,) = _audit(party)
        assert log.action == AuditAction.CREATE and log.user == admin_a
        assert log.changes["name"] == "Cliente Uno SA"
        assert log.changes["is_customer"] is True
        assert log.changes["is_active"] is True
        # D-064: de los datos de contacto, solo qué campos se rellenaron.
        contact = set(services.CONTACT_FIELDS)
        assert (
            set(log.changes)
            == {*services.EDITABLE_FIELDS, "is_active", "contact_fields_set"} - contact
        )
        assert log.changes["contact_fields_set"] == []


def test_create_normalizes_code_tax_id_and_country(company_a, admin_a):
    with company_context(company_a):
        party = _create(
            admin_a,
            code=" cli-001 ",
            tax_id=" ab 12\t34 c ",
            country=" cm ",
            email=" compras@cliente.gq ",
        )
        assert party.code == "CLI-001"
        assert party.tax_id == "AB1234C"
        assert party.country == "CM"
        assert party.email == "compras@cliente.gq"


def test_tax_id_has_no_format_validation(company_a, admin_a):
    """El formato del NIF está POR VERIFICAR (Decreto 139/2026): se acepta cualquier
    texto ASCII visible, antiguo o nuevo, nacional o extranjero."""
    with company_context(company_a):
        for value in ("00000001B", "X1234567Z", "M123456789012A", "123", "RC/DLA/2019-B"):
            assert _create(admin_a, f"T {value}", tax_id=value).tax_id == value


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"name": "   "}, "obligatorio"),
        ({"name": "Malo‮SA"}, "caracteres de control"),
        ({"name": "Malo\nSA"}, "caracteres de control"),
        ({"name": "x" * 201}, "como máximo 200"),
        ({"kind": "other"}, "tipo de persona"),
        ({"code": "ÇLI"}, "código del tercero"),
        ({"code": "-CLI"}, "código del tercero"),
        ({"code": "C" * 21}, "código del tercero"),
        ({"code": "ß"}, "código del tercero"),
        ({"tax_id": "ÑIF123"}, "NIF"),
        ({"tax_id": "9" * 51}, "como máximo 50"),
        ({"country": "XX"}, "ISO 3166-1"),
        ({"country": "GNQ"}, "ISO 3166-1"),
        ({"email": "no-es-un-email"}, "email"),
        ({"address": "Calle 1 Piso 2"}, "caracteres de control"),
        ({"notes": "n" * 501}, "como máximo 500"),
        ({"is_customer": "true"}, "verdadero o falso"),
        ({"is_supplier": 1}, "verdadero o falso"),
    ],
)
def test_create_rejects_invalid_fields(company_a, admin_a, fields, message):
    with company_context(company_a):
        data = {"name": "Cliente", "kind": PartyKind.COMPANY, **fields}
        with pytest.raises(PartyError, match=message):
            services.create_party(user=admin_a, **data)
        assert not Party.objects.exists()
        assert not AuditLog.objects.filter(object_type="parties.Party").exists()


def test_unknown_field_is_a_programming_error(company_a, admin_a):
    with company_context(company_a), pytest.raises(TypeError):
        _create(admin_a, created_by=admin_a)


# --------------------------------------------------------------------------- unicidad


def test_code_and_tax_id_are_unique_per_company_when_set(company_a, admin_a):
    with company_context(company_a):
        _create(admin_a, "Uno", code="C1", tax_id="NIF1")
        with pytest.raises(PartyError, match="código C1"):
            _create(admin_a, "Dos", code="c1")
        with pytest.raises(PartyError, match="NIF NIF1"):
            _create(admin_a, "Tres", tax_id="nif 1")
        # Vacíos: no cuentan para la unicidad.
        _create(admin_a, "Cuatro")
        _create(admin_a, "Cinco")
        assert Party.objects.filter(code="", tax_id="").count() == 2


def test_same_code_and_tax_id_allowed_in_another_company(company_a, company_b, admin_a, admin_b):
    with company_context(company_a):
        _create(admin_a, "Uno", code="C1", tax_id="NIF1")
    with company_context(company_b):
        other = _create(admin_b, "Uno B", code="C1", tax_id="NIF1")
        assert other.company_id == company_b.pk


# --------------------------------------------------------------------------- roles


def test_accountant_can_manage_parties(company_a, accountant_a):
    with company_context(company_a):
        party = _create(accountant_a)
        services.edit_party(party, user=accountant_a, city="Malabo")
        services.set_party_active(party, is_active=False, user=accountant_a)
        services.set_party_active(party, is_active=True, user=accountant_a)


def test_viewer_cannot_create_edit_or_deactivate(company_a, admin_a, viewer_a):
    with company_context(company_a):
        party = _create(admin_a)
        with pytest.raises(NotAuthorizedError):
            _create(viewer_a, "Otro")
        with pytest.raises(NotAuthorizedError):
            services.edit_party(party, user=viewer_a, city="Bata")
        with pytest.raises(NotAuthorizedError):
            services.set_party_active(party, is_active=False, user=viewer_a)
        party.refresh_from_db()
        assert party.city == "" and party.is_active


def test_user_of_another_company_and_no_user_are_rejected(company_a, admin_b):
    with company_context(company_a):
        with pytest.raises(NotAuthorizedError):
            _create(admin_b)
        with pytest.raises(NotAuthorizedError):
            _create(None)


# --------------------------------------------------------------------------- edición


def test_edit_changes_only_given_fields_and_audits_before_after(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a, code="C1", tax_id="OLD1", city="Bata")
        services.edit_party(party, user=admin_a, tax_id="new 2", city="Malabo", code="C1")
        party.refresh_from_db()
        assert (party.tax_id, party.city, party.code) == ("NEW2", "Malabo", "C1")
        log = _audit(party)[-1]
        assert log.action == AuditAction.UPDATE
        # Solo lo que cambia (el código se envió igual).
        assert log.changes == {"tax_id": ["OLD1", "NEW2"], "city": ["Bata", "Malabo"]}


def test_edit_without_changes_does_nothing(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a, city="Bata")
        services.edit_party(party, user=admin_a, city=" Bata ")
        assert len(_audit(party)) == 1


def test_edit_requires_some_field_and_rejects_unknown(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
        with pytest.raises(PartyError, match="al menos un campo"):
            services.edit_party(party, user=admin_a)
        with pytest.raises(TypeError):
            services.edit_party(party, user=admin_a, is_active=False)
        with pytest.raises(TypeError):
            services.edit_party(party, user=admin_a, company=None)


def test_edit_checks_uniqueness_against_others_only(company_a, admin_a):
    with company_context(company_a):
        one = _create(admin_a, "Uno", code="C1", tax_id="N1")
        two = _create(admin_a, "Dos", code="C2", tax_id="N2")
        with pytest.raises(PartyError, match="código C1"):
            services.edit_party(two, user=admin_a, code="C1")
        with pytest.raises(PartyError, match="NIF N1"):
            services.edit_party(two, user=admin_a, tax_id="n1")
        services.edit_party(one, user=admin_a, code="C1", name="Uno renombrado")
        one.refresh_from_db()
        assert one.name == "Uno renombrado"


def test_edit_validates_merged_values(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
        with pytest.raises(PartyError):
            services.edit_party(party, user=admin_a, name="")
        with pytest.raises(PartyError):
            services.edit_party(party, user=admin_a, country="ZZ")


def test_inactive_party_can_be_edited(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
        services.set_party_active(party, is_active=False, user=admin_a)
        services.edit_party(party, user=admin_a, address="Avenida de la Independencia")
        party.refresh_from_db()
        assert not party.is_active and party.address == "Avenida de la Independencia"


# --------------------------------------------------------------------------- activación


def test_deactivate_and_reactivate_are_audited_and_idempotent(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
        services.set_party_active(party, is_active=False, user=admin_a)
        services.set_party_active(party, is_active=False, user=admin_a)  # sin efecto
        services.set_party_active(party, is_active=True, user=admin_a)
        changes = [log.changes for log in _audit(party)[1:]]
        assert changes == [{"is_active": [True, False]}, {"is_active": [False, True]}]


def test_set_active_rejects_non_boolean(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
        with pytest.raises(PartyError):
            services.set_party_active(party, is_active="false", user=admin_a)


# --------------------------------------------------------------------------- aislamiento


def test_party_of_another_company_cannot_be_edited_or_deactivated(
    company_a, company_b, admin_a, admin_b
):
    with company_context(company_a):
        party = _create(admin_a)
    with company_context(company_b):
        assert not Party.objects.filter(pk=party.pk).exists()
        with pytest.raises(PartyError, match="no existe"):
            services.edit_party(party, user=admin_b, city="Bata")
        with pytest.raises(PartyError, match="no existe"):
            services.set_party_active(party, is_active=False, user=admin_b)
        assert not AuditLog.objects.filter(object_type="parties.Party").exists()
    with company_context(company_a):
        party.refresh_from_db()
        assert party.city == "" and party.is_active


def test_failed_change_leaves_no_audit(company_a, admin_a):
    with company_context(company_a):
        party = _create(admin_a)
        with pytest.raises(PartyError):
            services.edit_party(party, user=admin_a, email="malo")
        assert len(_audit(party)) == 1
