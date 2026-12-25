"""Servicios de terceros (función 5). La lógica de negocio va aquí, no en vistas ni
serializers.

Todos exigen una empresa activa (``company_context``), se ejecutan en una transacción y
comprueban el rol del usuario (``require_company_role``): crear, editar, activar y
desactivar, administrador y contador (decisión del usuario). Cada cambio deja auditoría
con los valores anteriores y los nuevos, salvo los datos de contacto (``CONTACT_FIELDS``,
D-064), de los que solo consta qué campo cambió. Los terceros no se borran.

Concurrencia: editar, activar y desactivar bloquean el tercero FOR NO KEY UPDATE. Al
contabilizar, el servicio y el trigger de las líneas bloquean el tercero FOR SHARE
(``apps.accounting.services._lock_and_refresh_parties``): desactivar espera a los asientos
en curso que lo usan, y los asientos posteriores ven el tercero ya desactivado. No
bloquea nada más (sin ciclo con el orden de bloqueos de la contabilización).
"""

from __future__ import annotations

import re

from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator
from django.db import transaction
from django.db.models import Sum

from apps.core import audit
from apps.core.exceptions import DomainError
from apps.core.models import AuditAction, User
from apps.core.permissions import require_company_role
from apps.core.tenancy import require_current_company_id
from apps.core.text import has_control_chars, is_visually_blank

from . import permissions
from .countries import ISO_3166_ALPHA2
from .models import (
    DEFAULT_COUNTRY,
    PARTY_CODE_MAX_LENGTH,
    PARTY_CODE_REGEX,
    PAYMENT_TERM_MAX_DAYS,
    TAX_ID_MAX_LENGTH,
    Party,
    PartyKind,
)

# Campos que se pueden indicar al crear y cambiar al editar (la base solo deja hacer
# UPDATE de estos y de ``is_active``).
EDITABLE_FIELDS = (
    "code",
    "name",
    "trade_name",
    "kind",
    "is_customer",
    "is_supplier",
    "tax_id",
    "country",
    "legal_form",
    "trade_register_number",
    "anif_code",
    "address",
    "city",
    "email",
    "phone",
    "notes",
    "payment_term_days",
    "supplier_payment_term_days",
)
BOOLEAN_FIELDS = ("is_customer", "is_supplier")
# Textos libres opcionales: etiqueta para los mensajes.
_FREE_TEXT_LABELS = {
    "trade_name": "El nombre comercial",
    "legal_form": "La forma jurídica",
    "trade_register_number": "El número RCCM",
    "anif_code": "El código ANIF",
    "address": "La dirección",
    "city": "La ciudad",
    "phone": "El teléfono",
    "notes": "Las notas",
}
_DEFAULTS = {
    "code": "",
    "trade_name": "",
    "is_customer": False,
    "is_supplier": False,
    "tax_id": "",
    "country": DEFAULT_COUNTRY,
    "legal_form": "",
    "trade_register_number": "",
    "anif_code": "",
    "address": "",
    "city": "",
    "email": "",
    "phone": "",
    "notes": "",
    "payment_term_days": None,
    "supplier_payment_term_days": None,
}


class PartyError(DomainError):
    """Violación de una regla de terceros. El mensaje está pensado para el usuario."""


def _max_length(field: str) -> int:
    return Party._meta.get_field(field).max_length


def _text(field: str, label: str, value, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise PartyError(f"{label} debe ser un texto.", code="invalid", field=field)
    value = value.strip()
    # "Obligatorio" = al menos un carácter visible (no solo espacios ni rellenos
    # invisibles como U+3164 o U+2800); la base lo exige también (party_name_not_blank).
    if required and is_visually_blank(value):
        raise PartyError(f"{label} es obligatorio.", code="required", field=field)
    if len(value) > _max_length(field):
        raise PartyError(
            f"{label} admite como máximo {_max_length(field)} caracteres.",
            code="max_length",
            field=field,
        )
    if has_control_chars(value):
        raise PartyError(
            f"{label} no puede contener caracteres de control ni invisibles.",
            code="control_chars",
            field=field,
        )
    return value


def normalize_tax_id(value: str) -> str:
    """NIF normalizado: sin espacios (de ningún tipo) y en mayúsculas. Sin validar el
    formato (POR VERIFICAR, Decreto 139/2026). La búsqueda de la API lo usa también."""
    value = "".join(value.split())
    return value.upper() if value.isascii() else value


def _clean_code(value) -> str:
    if not isinstance(value, str):
        raise PartyError("El código del tercero debe ser un texto.", code="invalid", field="code")
    value = value.strip()
    if not value:
        return ""
    # ASCII antes de pasar a mayúsculas (como los diarios): "ß".upper() == "SS".
    if not value.isascii() or not re.fullmatch(PARTY_CODE_REGEX, value.upper()):
        raise PartyError(
            f"El código del tercero tiene de 1 a {PARTY_CODE_MAX_LENGTH} letras, dígitos o "
            "los signos . _ / -, y empieza por letra o dígito.",
            code="invalid",
            field="code",
        )
    return value.upper()


def _clean_tax_id(value) -> str:
    if not isinstance(value, str):
        raise PartyError("El NIF debe ser un texto.", code="invalid", field="tax_id")
    value = normalize_tax_id(value)
    if not value:
        return ""
    if not value.isascii() or not value.isprintable():
        raise PartyError(
            "El NIF solo puede contener letras sin acentos, dígitos y signos ASCII "
            "(los espacios se quitan).",
            code="invalid",
            field="tax_id",
        )
    if len(value) > TAX_ID_MAX_LENGTH:
        raise PartyError(
            f"El NIF admite como máximo {TAX_ID_MAX_LENGTH} caracteres.",
            code="max_length",
            field="tax_id",
        )
    return value


def _clean_country(value) -> str:
    if not isinstance(value, str):
        raise PartyError(
            "El país debe ser un código de 2 letras (ISO 3166-1).", code="invalid", field="country"
        )
    value = value.strip()
    if value.isascii():
        value = value.upper()
    if value not in ISO_3166_ALPHA2:
        raise PartyError(
            "El país debe ser un código ISO 3166-1 de 2 letras (p. ej. GQ).",
            code="invalid",
            field="country",
        )
    return value


def _clean_email(value) -> str:
    value = _text("email", "El email", value)
    if value:
        try:
            EmailValidator()(value)
        except ValidationError:
            raise PartyError("El email no es válido.", code="invalid", field="email") from None
    return value


def _clean_payment_term(
    value, label: str = "El plazo de pago", *, field="payment_term_days"
) -> int | None:
    """Plazo de pago en días: vacío (None) o entero de 0 a ``PAYMENT_TERM_MAX_DAYS``."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise PartyError(f"{label} debe ser un número entero de días.", code="invalid", field=field)
    if not 0 <= value <= PAYMENT_TERM_MAX_DAYS:
        raise PartyError(
            f"{label} debe estar entre 0 y {PAYMENT_TERM_MAX_DAYS} días.",
            code="out_of_range",
            field=field,
        )
    return value


def _clean(data: dict) -> dict:
    """Valida y normaliza todos los campos editables (``data`` los trae todos)."""
    unknown = sorted(set(data) - set(EDITABLE_FIELDS))
    if unknown:
        raise TypeError(f"Campos de tercero no admitidos: {', '.join(unknown)}.")
    clean = {
        "code": _clean_code(data["code"]),
        "name": _text("name", "La razón social o nombre", data["name"], required=True),
        "tax_id": _clean_tax_id(data["tax_id"]),
        "country": _clean_country(data["country"]),
        "email": _clean_email(data["email"]),
        "payment_term_days": _clean_payment_term(data["payment_term_days"]),
        "supplier_payment_term_days": _clean_payment_term(
            data["supplier_payment_term_days"],
            "El plazo de pago como proveedor",
            field="supplier_payment_term_days",
        ),
    }
    if data["kind"] not in PartyKind.values:
        raise PartyError(
            "El tipo de persona debe ser company (jurídica) o individual (física).",
            code="invalid",
            field="kind",
        )
    clean["kind"] = data["kind"]
    for field in BOOLEAN_FIELDS:
        if not isinstance(data[field], bool):
            raise PartyError(
                f"El indicador {field} debe ser verdadero o falso.", code="invalid", field=field
            )
        clean[field] = data[field]
    for field, label in _FREE_TEXT_LABELS.items():
        clean[field] = _text(field, label, data[field])
    return clean


def _check_unique(clean: dict, exclude_pk: int | None = None) -> None:
    """Mensaje legible; la restricción única de la base cubre las carreras (409)."""
    others = Party.objects.all()
    if exclude_pk is not None:
        others = others.exclude(pk=exclude_pk)
    if clean["code"] and others.filter(code=clean["code"]).exists():
        raise PartyError(
            f"Ya existe un tercero con el código {clean['code']}.", code="duplicate", field="code"
        )
    if clean["tax_id"] and others.filter(tax_id=clean["tax_id"]).exists():
        raise PartyError(
            f"Ya existe un tercero con el NIF {clean['tax_id']}.", code="duplicate", field="tax_id"
        )


def _snapshot(party: Party) -> dict:
    return {field: getattr(party, field) for field in (*EDITABLE_FIELDS, "is_active")}


# Datos de contacto (D-064): la auditoría guarda solo QUÉ campo cambió (quién y cuándo ya
# están en el registro), nunca su valor; los demás campos, valor anterior y nuevo. Cuánto
# tiempo se conservan estos datos y la auditoría (protección de datos): POR VERIFICAR.
CONTACT_FIELDS = ("email", "phone", "address", "notes")


def _creation_audit(party: Party) -> dict:
    """Alta: valores de los campos que no son de contacto y la lista de los campos de
    contacto que se rellenaron (``contact_fields_set``), sin sus valores."""
    snapshot = _snapshot(party)
    changes = {f: v for f, v in snapshot.items() if f not in CONTACT_FIELDS}
    changes["contact_fields_set"] = [f for f in CONTACT_FIELDS if snapshot[f]]
    return changes


def _edit_audit(diff: dict) -> dict:
    """Edición: ``[anterior, nuevo]`` por campo, salvo los de contacto, que solo se
    nombran en ``contact_fields_changed``."""
    changes = {f: values for f, values in diff.items() if f not in CONTACT_FIELDS}
    contact = [f for f in CONTACT_FIELDS if f in diff]
    if contact:
        changes["contact_fields_changed"] = contact
    return changes


@transaction.atomic
def create_party(*, user: User, name: str, kind: str, **fields) -> Party:
    """Crea un tercero activo. Campos opcionales: los de ``EDITABLE_FIELDS``."""
    require_company_role(user, permissions.MANAGE_PARTY_ROLES)
    clean = _clean({**_DEFAULTS, **fields, "name": name, "kind": kind})
    _check_unique(clean)
    party = Party.objects.create(**clean, created_by=user)
    audit.record(action=AuditAction.CREATE, obj=party, user=user, changes=_creation_audit(party))
    return party


def _lock(party: Party) -> Party:
    if not isinstance(party, Party) or party.company_id != require_current_company_id():
        raise PartyError("El tercero no existe en esta empresa.", code="party_not_found")
    # FOR NO KEY UPDATE: espera a los asientos en curso que usan el tercero (FOR SHARE);
    # no bloquea las comprobaciones de claves foráneas (FOR KEY SHARE).
    return Party.objects.select_for_update(no_key=True).get(pk=party.pk)


@transaction.atomic
def edit_party(party: Party, *, user: User, **changes) -> Party:
    """Cambia los campos indicados (cualquiera de ``EDITABLE_FIELDS``; al menos uno). Los
    no indicados no cambian. Se puede editar un tercero desactivado. Auditoría con el
    valor anterior y el nuevo de cada campo que cambia (de los de contacto, solo el
    nombre del campo: D-064); si nada cambia, no hace nada."""
    require_company_role(user, permissions.MANAGE_PARTY_ROLES)
    if not changes:
        raise PartyError("Indica al menos un campo que cambiar.", code="no_changes")
    unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
    if unknown:
        raise TypeError(f"Campos de tercero no admitidos: {', '.join(unknown)}.")
    party = _lock(party)
    before = _snapshot(party)
    clean = _clean({**{f: before[f] for f in EDITABLE_FIELDS}, **changes})
    diff = {f: [before[f], value] for f, value in clean.items() if before[f] != value}
    if not diff:
        return party
    _check_unique(clean, exclude_pk=party.pk)
    for field in diff:
        setattr(party, field, clean[field])
    party.save(update_fields=list(diff))
    audit.record(action=AuditAction.UPDATE, obj=party, user=user, changes=_edit_audit(diff))
    return party


def _check_zero_balance(party: Party) -> None:
    """Saldo (Debe - Haber, en moneda base) del tercero en cada cuenta; error con la
    primera cuenta (por código) que no esté a cero."""
    # Import diferido: la contabilidad depende de los terceros, no al revés.
    from apps.accounting.models import JournalEntryLine
    from apps.accounting.services import format_amount
    from apps.core.models import Company

    rows = (
        # Filtro explícito por empresa además de la RLS y del manager (revisión B5).
        JournalEntryLine.objects.filter(company_id=party.company_id, party=party)
        .values("account__code")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
        .order_by("account__code")
    )
    for row in rows:
        balance = row["debit"] - row["credit"]
        if balance != 0:
            base = Company.objects.get(pk=party.company_id).base_currency
            raise PartyError(
                f"El tercero {party} tiene saldo en la cuenta {row['account__code']} "
                f"({format_amount(balance, base)}): no se puede desactivar hasta saldarlo.",
                code="outstanding_balance",
                field="is_active",
            )


@transaction.atomic
def set_party_active(party: Party, *, is_active: bool, user: User) -> Party:
    """Activa o desactiva un tercero. Uno desactivado no se puede usar en asientos nuevos
    (servicio de asientos y trigger ``accounting_line_guard``), salvo en reversiones de
    asientos que ya lo usaban; sus movimientos anteriores se conservan.

    Solo se desactiva con saldo cero en todas las cuentas (D-062, como las cuentas,
    D-014). Igual que para las cuentas, el saldo se comprueba solo aquí, no en la base:
    es una regla de uso (no deja la contabilidad incoherente; la base ya impide
    movimientos nuevos con terceros desactivados) y la única vía para desactivar es este
    servicio. Las reversiones, que sí admiten un tercero desactivado, solo se aceptan si
    lo dejan a cero en cada cuenta
    (``apps.accounting.services._check_deactivated_parties_end_at_zero``).

    Concurrencia: el FOR NO KEY UPDATE del tercero espera a los asientos en curso que lo
    usan (lo bloquean FOR SHARE) y el saldo se calcula después, con sus líneas ya
    confirmadas (READ COMMITTED: cada consulta ve lo confirmado hasta ese momento); los
    asientos posteriores esperan a que esto termine y ven el tercero desactivado."""
    require_company_role(user, permissions.MANAGE_PARTY_ROLES)
    if not isinstance(is_active, bool):
        raise PartyError(
            "El indicador de activo debe ser verdadero o falso.", code="invalid", field="is_active"
        )
    party = _lock(party)
    if party.is_active == is_active:
        return party
    if not is_active:
        _check_zero_balance(party)
    party.is_active = is_active
    party.save(update_fields=["is_active"])
    audit.record(
        action=AuditAction.UPDATE,
        obj=party,
        user=user,
        changes={"is_active": [not is_active, is_active]},
    )
    return party
