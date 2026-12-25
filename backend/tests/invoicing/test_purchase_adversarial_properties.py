"""Propiedades (hypothesis) de las facturas de compra (función 6b): la normalización del
número del proveedor (idempotente, con la forma que exige la base y, en ASCII, igual a la
fórmula de la base) y las invariantes contables del registro (cada asiento cuadra, el
libro cuadra con la contabilidad y la serie FC no tiene huecos)."""

from decimal import Decimal

import pytest
from django.db import connection, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.accounting.models import JournalEntryLine
from apps.core.tenancy import company_context
from apps.invoicing import purchase_reports
from apps.invoicing.models import PurchaseInvoice
from apps.invoicing.purchase_models import (
    SUPPLIER_NUMBER_NORMALIZED_DB_REGEX,
    normalize_supplier_invoice_number,
)

from .purchase_helpers import DAY, pdraft, pln, register

pytestmark = pytest.mark.django_db

PROPERTY_SETTINGS = settings(
    max_examples=60,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)

# Texto sin sustitutos sueltos (no se pueden enviar a Postgres).
any_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
    max_size=60,
)
ascii_text = st.text(alphabet=st.characters(min_codepoint=1, max_codepoint=127), max_size=60)


class _Rollback(Exception):
    pass


@settings(max_examples=500, deadline=None, database=None)
@given(value=any_text)
def test_normalization_is_idempotent_for_any_text(value):
    once = normalize_supplier_invoice_number(value)
    assert normalize_supplier_invoice_number(once) == once


@PROPERTY_SETTINGS
@given(value=any_text)
def test_normalized_form_always_has_the_database_shape(value):
    normalized = normalize_supplier_invoice_number(value)
    if not normalized:
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT %s ~ %s", [normalized, SUPPLIER_NUMBER_NORMALIZED_DB_REGEX])
        assert cursor.fetchone()[0] is True, ascii(normalized)


@PROPERTY_SETTINGS
@given(value=ascii_text)
def test_ascii_normalization_equals_the_database_formula(value):
    with connection.cursor() as cursor:
        cursor.execute("SELECT upper(regexp_replace(%s, '[^A-Za-z0-9]', '', 'g'))", [value])
        assert cursor.fetchone()[0] == normalize_supplier_invoice_number(value)


amounts = st.lists(
    st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=10**6),
            st.sampled_from(["601", "605", "622"]),
        ),
        min_size=1,
        max_size=4,
    ).filter(lambda lines: sum(a for a, _ in lines) > 0),
    min_size=1,
    max_size=4,
)


@PROPERTY_SETTINGS
@given(invoices=amounts)
def test_any_set_of_registrations_balances_and_numbers_without_gaps(company_a, pscene, invoices):
    with company_context(company_a):
        try:
            with transaction.atomic():
                for n, lines in enumerate(invoices):
                    invoice = pdraft(
                        pscene,
                        [pln(price=str(a), account=pscene.accounts[c]) for a, c in lines],
                        number=f"P-{n}",
                    )
                    result = register(pscene, invoice).invoice
                    entry_lines = JournalEntryLine.objects.filter(entry=result.journal_entry)
                    debit = sum((line.debit for line in entry_lines), Decimal(0))
                    credit = sum((line.credit for line in entry_lines), Decimal(0))
                    assert debit == credit == result.total == sum(a for a, _ in lines)
                numbers = list(
                    PurchaseInvoice.objects.order_by("sequence_number").values_list(
                        "number", flat=True
                    )
                )
                assert numbers == [f"FC-2026-{n:06d}" for n in range(1, len(invoices) + 1)]
                book = purchase_reports.received_invoices_book(
                    user=pscene.admin, date_from=DAY, date_to=DAY
                )
                assert book.count == len(invoices)
                assert book.ledger_check.difference == 0
                assert book.total == sum(sum(a for a, _ in lines) for lines in invoices)
                raise _Rollback
        except _Rollback:
            pass
