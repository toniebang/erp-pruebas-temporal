"""Escenario común de las pruebas de facturación (función 6a)."""

import datetime
from decimal import Decimal
from types import SimpleNamespace

from apps.accounting import services as accounting
from apps.invoicing import services
from apps.invoicing.services import InvoiceLineInput
from apps.parties import services as party_services

D = Decimal
DAY = datetime.date(2026, 3, 10)


def build_scene(company, admin):
    """Dentro de ``company_context(company)``: plan mínimo (411 colectiva con tercero,
    701/706 ingresos, 601 gastos), diario VEN, configuración, datos fiscales y un cliente."""
    accounts = {
        "411": accounting.create_account(
            code="411", name="Clientes", user=admin, requires_party=True
        ),
        "701": accounting.create_account(code="701", name="Ventas", user=admin),
        "706": accounting.create_account(code="706", name="Servicios", user=admin),
        "601": accounting.create_account(code="601", name="Compras", user=admin),
        "571": accounting.create_account(code="571", name="Caja", user=admin),
    }
    journal = accounting.create_journal(code="VEN", name="Ventas", user=admin)
    services.update_invoicing_settings(
        user=admin,
        sales_journal=journal,
        receivable_account=accounts["411"],
        default_revenue_account=accounts["701"],
    )
    services.update_fiscal_profile(
        user=admin,
        legal_name="Empresa Emisora SA",
        tax_id="nif 123",
        street_address="Calle Independencia 1",
        city="Malabo",
        region="Bioko Norte",
        legal_form="SA",
        share_capital=D("10000000"),
        trade_register_number="GQ-MAL-2020-B-1",
        trade_register_place="Malabo",
    )
    customer = party_services.create_party(
        user=admin,
        name="Cliente Uno SL",
        kind="company",
        is_customer=True,
        tax_id="C-001",
        address="Avenida 3",
        city="Bata",
        payment_term_days=30,
    )
    return SimpleNamespace(accounts=accounts, journal=journal, customer=customer, admin=admin)


def ln(description="Servicio", quantity="1", price="1000", discount="0", account=None):
    return InvoiceLineInput(
        description=description,
        quantity=D(quantity),
        unit_price=D(price),
        discount_percent=D(discount),
        account=account,
    )


def draft(scene, lines=None, **extra):
    return services.create_draft(
        user=scene.admin,
        customer=scene.customer,
        lines=[ln()] if lines is None else lines,
        **{"issue_date": DAY, **extra},
    )


def issue(scene, invoice, user=None):
    return services.issue_invoice(invoice, user=user or scene.admin)
