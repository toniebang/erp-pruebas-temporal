"""Datos de prueba de terceros (función 5): cuentas colectivas que exigen tercero y
terceros de la empresa activa."""

from apps.accounting import services
from apps.parties import services as party_services
from apps.parties.models import PartyKind

from .conftest import make_ledger

# Cuentas colectivas que exigen tercero (decisión del usuario: tercero en la línea, sin
# subcuenta por tercero). Códigos de 3 dígitos como el resto de los datos de prueba.
PARTY_ACCOUNTS = {"411": "Clientes", "401": "Proveedores"}


def make_party_ledger(company, user):
    """Plan de prueba (``make_ledger``) más 411 y 401 con ``requires_party=True``."""
    from apps.core.tenancy import company_context

    ledger = make_ledger(company, user)
    with company_context(company):
        for code, name in PARTY_ACCOUNTS.items():
            ledger[code] = services.create_account(
                code=code, name=name, user=user, requires_party=True
            )
    return ledger


def make_party(user, name="Cliente Uno SA", **fields):
    """Tercero en la empresa activa (cliente por defecto)."""
    fields.setdefault("kind", PartyKind.COMPANY)
    fields.setdefault("is_customer", True)
    return party_services.create_party(user=user, name=name, **fields)
