"""Propiedades (hypothesis) de la facturación (función 6a).

1. ``line_amount`` (Python, Decimal exacto) da lo mismo que la fórmula del trigger de la
   base (NUMERIC de Postgres), es entero en XAF, está a menos de medio franco del valor
   exacto y redondea las mitades hacia arriba.
2. Para cualquier conjunto de líneas válidas: suma de las líneas = total de la factura =
   cargo del asiento = suma de los abonos; los abonos por cuenta = suma de sus líneas; el
   asiento cuadra. Con total 0 no se emite ni se consume número.

Cada ejemplo va en un savepoint que se deshace (numeración y asientos no se acumulan).
"""

from collections import defaultdict
from decimal import Decimal

import pytest
from django.db import connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.core.models import Currency
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import InvoiceSequence
from apps.invoicing.services import InvoiceLineInput, InvoicingError

from .helpers import DAY

pytestmark = pytest.mark.django_db

PROPERTY_SETTINGS = settings(
    max_examples=60,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)


def _scaled(max_units, places):
    return st.integers(min_value=0, max_value=max_units).map(lambda n: Decimal(n).scaleb(-places))


quantities = st.one_of(
    _scaled(10**8, 4).filter(lambda q: q > 0),  # hasta 10 000 con 4 decimales
    _scaled(10**18 - 1, 4).filter(lambda q: q > 0),  # hasta el máximo de la columna
)
prices = st.one_of(_scaled(10**10, 4), _scaled(10**20 - 1, 4))
discounts = st.one_of(
    st.sampled_from([Decimal("0"), Decimal("50"), Decimal("100")]), _scaled(10**4, 2)
)


class _Rollback(Exception):
    pass


@PROPERTY_SETTINGS
@given(quantity=quantities, price=prices, discount=discounts)
def test_line_amount_matches_the_database_formula_and_rounds_half_up(quantity, price, discount):
    amount = services.line_amount(quantity, price, discount, Currency.XAF)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT round(%s::numeric * %s::numeric * (100 - %s::numeric) * 0.01, 0), "
            "%s::numeric * %s::numeric * (100 - %s::numeric) * 0.01",
            [quantity, price, discount] * 2,
        )
        db_amount, exact = cursor.fetchone()
    assert amount == db_amount
    assert amount.as_tuple().exponent == 0
    assert abs(amount - exact) <= Decimal("0.5")
    if exact - exact.to_integral_value(rounding="ROUND_FLOOR") == Decimal("0.5"):
        assert amount > exact  # la mitad sube


line_inputs = st.lists(
    st.tuples(
        _scaled(10**6, 4).filter(lambda q: q > 0),
        _scaled(10**9, 4),
        _scaled(10**4, 2),
        st.sampled_from(["701", "706"]),
    ),
    min_size=1,
    max_size=8,
)


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


@PROPERTY_SETTINGS
@given(lines=line_inputs)
def test_lines_total_and_entry_always_agree(ctx, lines):
    inputs = [
        InvoiceLineInput(
            description=f"L{n}",
            quantity=q,
            unit_price=p,
            discount_percent=d,
            account=ctx.accounts[code],
        )
        for n, (q, p, d, code) in enumerate(lines)
    ]
    expected_by_code = defaultdict(lambda: Decimal(0))
    for q, p, d, code in lines:
        expected_by_code[code] += services.line_amount(q, p, d, Currency.XAF)
    expected_total = sum(expected_by_code.values(), Decimal(0))
    try:
        with transaction.atomic():
            invoice = services.create_draft(
                user=ctx.admin, customer=ctx.customer, lines=inputs, issue_date=DAY
            )
            assert invoice.total == expected_total
            assert sum(line.amount for line in invoice.lines.all()) == invoice.total
            if expected_total == 0:
                with pytest.raises(InvoicingError, match="mayor que cero"):
                    services.issue_invoice(invoice, user=ctx.admin)
                assert not InvoiceSequence.objects.exists()
                raise _Rollback
            issued = services.issue_invoice(invoice, user=ctx.admin).invoice
            assert issued.number == "FV-2026-000001"
            entry_lines = list(issued.journal_entry.lines.all())
            debit = sum(x.debit for x in entry_lines)
            credit = sum(x.credit for x in entry_lines)
            assert debit == credit == issued.total == expected_total
            debit_lines = [x for x in entry_lines if x.debit > 0]
            assert len(debit_lines) == 1
            assert debit_lines[0].party_id == ctx.customer.pk
            assert debit_lines[0].account.code == "411"
            credits = {x.account.code: x.credit for x in entry_lines if x.credit > 0}
            assert credits == {c: v for c, v in expected_by_code.items() if v > 0}
            raise _Rollback
    except _Rollback:
        pass
