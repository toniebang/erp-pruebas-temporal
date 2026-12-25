"""Escenario común de las pruebas de facturas de compra (función 6b)."""

import datetime
from decimal import Decimal
from types import SimpleNamespace

from apps.accounting import services as accounting
from apps.invoicing import purchase_services as services
from apps.invoicing.purchase_services import PurchaseLineInput
from apps.parties import services as party_services

D = Decimal
DAY = datetime.date(2026, 3, 10)
SUPPLIER_DAY = datetime.date(2026, 3, 5)


def build_purchase_scene(company, admin):
    """Dentro de ``company_context(company)``: plan mínimo (401 colectiva con tercero,
    gastos 601/605/622/641/681/691/603, 411 y 701), diario ACH, configuración de compras
    y un proveedor con plazo de pago como proveedor de 30 días (y 15 como cliente, que las
    compras no usan)."""
    codes = {
        "401": ("Proveedores", True),
        "411": ("Clientes", True),
        "601": ("Compras de mercaderías", False),
        "603": ("Variación de existencias", False),
        "605": ("Otras compras", False),
        "622": ("Alquileres", False),
        "641": ("Impuestos y tasas", False),
        "681": ("Dotaciones a las amortizaciones", False),
        "691": ("Dotaciones a las provisiones", False),
        "701": ("Ventas", False),
        "571": ("Caja", False),
    }
    accounts = {
        code: accounting.create_account(code=code, name=name, user=admin, requires_party=party)
        for code, (name, party) in codes.items()
    }
    journal = accounting.create_journal(code="ACH", name="Compras", user=admin)
    services.update_purchasing_settings(
        user=admin,
        purchase_journal=journal,
        payable_account=accounts["401"],
        default_expense_account=accounts["601"],
    )
    supplier = party_services.create_party(
        user=admin,
        name="Proveedor Uno SL",
        kind="company",
        is_supplier=True,
        tax_id="P-001",
        address="Calle Proveedor 7",
        city="Bata",
        payment_term_days=15,
        supplier_payment_term_days=30,
    )
    return SimpleNamespace(accounts=accounts, journal=journal, supplier=supplier, admin=admin)


def pln(description="Material", quantity="1", price="1000", discount="0", account=None):
    return PurchaseLineInput(
        description=description,
        quantity=D(quantity),
        unit_price=D(price),
        discount_percent=D(discount),
        account=account,
    )


def lines_total(lines) -> Decimal:
    """Suma de las líneas (XAF) como la calcula el servicio; 0 si alguna línea no es
    válida (la prueba espera entonces el error del servicio, no el de este cálculo)."""
    try:
        return sum(
            (
                services.line_amount(line.quantity, line.unit_price, line.discount_percent, "XAF")
                for line in lines
            ),
            D(0),
        )
    except (TypeError, ArithmeticError, AttributeError, ValueError):
        return D(0)


def pdraft(scene, lines=None, number="F-001", **extra):
    """Borrador; la base sin IVA según el proveedor, si no se indica, es la suma de las líneas
    (o 1 si no hay líneas)."""
    lines = [pln()] if lines is None else lines
    values = {
        "supplier_invoice_date": SUPPLIER_DAY,
        "registration_date": DAY,
        "supplier_total": lines_total(lines) or D(1),
        **extra,
    }
    return services.create_purchase_draft(
        user=scene.admin,
        supplier=values.pop("supplier", scene.supplier),
        supplier_invoice_number=number,
        lines=lines,
        **values,
    )


def register(scene, invoice, user=None):
    return services.register_purchase_invoice(invoice, user=user or scene.admin)
