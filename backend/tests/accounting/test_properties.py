"""Invariantes contables con pruebas de propiedades (hypothesis).

Cada ejemplo se ejecuta en su propio savepoint, que se deshace al terminar: los ejemplos
no comparten asientos ni numeración. Las cuentas vienen del fixture (se crean una vez).
"""

from collections import defaultdict
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.models import Sum
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from apps.accounting import services
from apps.accounting.models import JournalEntry, JournalEntryLine, Sequence
from apps.accounting.services import AccountingError
from apps.core.tenancy import company_context

from .helpers import DAY, DOCUMENT, line, od_journal, reverse_entry

pytestmark = pytest.mark.django_db

PROPERTY_SETTINGS = settings(
    max_examples=50,
    deadline=None,
    database=None,  # sin carpeta .hypothesis en el repositorio
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
CODES = ["521", "571", "601", "701"]
MAX_XAF = 10**18 - 1

# Importes en unidades mínimas de la moneda (XAF: francos; EUR: céntimos).
small_units = st.integers(min_value=1, max_value=10**12)
any_units = st.one_of(small_units, st.integers(min_value=1, max_value=MAX_XAF // 10))
sides = st.lists(st.tuples(st.sampled_from(CODES), any_units), min_size=1, max_size=5)


def _balanced(debits, credits):
    """Completa con una línea la diferencia para que Σ Debe = Σ Haber."""
    debits, credits = list(debits), list(credits)
    diff = sum(a for _, a in debits) - sum(a for _, a in credits)
    if diff > 0:
        credits.append((CODES[0], diff))
    elif diff < 0:
        debits.append((CODES[0], -diff))
    return debits, credits


def _to_amount(units, decimals):
    return Decimal(units).scaleb(-decimals)


def _lines(ledger, debits, credits, decimals):
    return [line(ledger[c], debit=_to_amount(a, decimals)) for c, a in debits] + [
        line(ledger[c], credit=_to_amount(a, decimals)) for c, a in credits
    ]


class _Rollback(Exception):
    pass


def _in_rolled_back_savepoint(company, fn):
    """Ejecuta fn con la empresa activa y deshace todo al terminar."""
    try:
        with transaction.atomic(), company_context(company):
            fn()
            raise _Rollback
    except _Rollback:
        pass


def _db_totals():
    totals = JournalEntryLine.objects.aggregate(d=Sum("debit"), c=Sum("credit"))
    return totals["d"], totals["c"]


def _net_by_account():
    net = defaultdict(Decimal)
    for ln in JournalEntryLine.objects.select_related("account"):
        net[ln.account.code] += ln.debit - ln.credit
    return net


def _fits(debits, credits, decimals):
    limit = MAX_XAF if decimals == 0 else 10**20 - 1
    return all(a <= limit for _, a in debits + credits)


@PROPERTY_SETTINGS
@given(debits=sides, credits=sides)
def test_any_balanced_xaf_entry_is_accepted_and_debit_equals_credit_in_db(
    company_a, ledger_a, admin_a, debits, credits
):
    debits, credits = _balanced(debits, credits)
    assume(_fits(debits, credits, 0))  # la línea de ajuste no puede superar el máximo

    def check():
        entry = services.create_entry(
            journal=od_journal(),
            date=DAY,
            document_reference=DOCUMENT,
            description="Propiedad",
            lines=_lines(ledger_a, debits, credits, 0),
            user=admin_a,
        )
        total_debit, total_credit = _db_totals()
        assert total_debit == total_credit == sum(a for _, a in debits)
        assert entry.lines.count() == len(debits) + len(credits)
        assert entry.number == "OD-2026-000001"

    _in_rolled_back_savepoint(company_a, check)


@PROPERTY_SETTINGS
@given(debits=sides, credits=sides)
def test_any_balanced_eur_entry_with_cents_is_accepted_and_balanced_in_db(
    company_eur, ledger_eur, admin_a, debits, credits
):
    debits, credits = _balanced(debits, credits)
    assume(_fits(debits, credits, 2))

    def check():
        services.create_entry(
            journal=od_journal(),
            date=DAY,
            document_reference=DOCUMENT,
            description="Propiedad",
            lines=_lines(ledger_eur, debits, credits, 2),
            user=admin_a,
        )
        total_debit, total_credit = _db_totals()
        assert total_debit == total_credit == _to_amount(sum(a for _, a in debits), 2)

    _in_rolled_back_savepoint(company_eur, check)


@PROPERTY_SETTINGS
@given(entries=st.lists(st.tuples(sides, sides), min_size=1, max_size=4))
def test_trial_balance_of_any_set_of_valid_entries_balances(company_a, ledger_a, admin_a, entries):
    entries = [_balanced(d, c) for d, c in entries]
    assume(all(_fits(d, c, 0) for d, c in entries))

    def check():
        for debits, credits in entries:
            services.create_entry(
                journal=od_journal(),
                date=DAY,
                document_reference=DOCUMENT,
                description="Propiedad",
                lines=_lines(ledger_a, debits, credits, 0),
                user=admin_a,
            )
        total_debit, total_credit = _db_totals()
        assert total_debit == total_credit
        # Balance de comprobación: la suma de saldos de todas las cuentas es cero.
        assert sum(_net_by_account().values()) == 0
        numbers = [e.sequence_number for e in JournalEntry.objects.all()]
        assert numbers == list(range(1, len(entries) + 1))

    _in_rolled_back_savepoint(company_a, check)


@PROPERTY_SETTINGS
@given(debits=sides, credits=sides)
def test_reversing_any_valid_entry_leaves_every_account_at_zero(
    company_a, ledger_a, admin_a, debits, credits
):
    debits, credits = _balanced(debits, credits)
    assume(_fits(debits, credits, 0))

    def check():
        entry = services.create_entry(
            journal=od_journal(),
            date=DAY,
            document_reference=DOCUMENT,
            description="Propiedad",
            lines=_lines(ledger_a, debits, credits, 0),
            user=admin_a,
        )
        reverse_entry(entry, date=DAY, user=admin_a)
        assert all(v == 0 for v in _net_by_account().values())

    _in_rolled_back_savepoint(company_a, check)


@PROPERTY_SETTINGS
@given(debits=sides, credits=sides, delta=st.integers(min_value=1, max_value=10**6))
def test_any_unbalanced_entry_is_always_rejected(
    company_a, ledger_a, admin_a, debits, credits, delta
):
    debits, credits = _balanced(debits, credits)
    code, amount = debits[0]
    debits[0] = (code, amount + delta)  # descuadre de exactamente delta
    assume(_fits(debits, credits, 0))

    def check():
        with pytest.raises(AccountingError):
            services.create_entry(
                journal=od_journal(),
                date=DAY,
                document_reference=DOCUMENT,
                description="Propiedad",
                lines=_lines(ledger_a, debits, credits, 0),
                user=admin_a,
            )
        assert not JournalEntry.objects.exists()
        assert not JournalEntryLine.objects.exists()
        assert not Sequence.objects.exists()

    _in_rolled_back_savepoint(company_a, check)
