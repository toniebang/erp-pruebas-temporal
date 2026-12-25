import pytest

from apps.accounting import services
from apps.accounting.models import JournalEntry
from apps.accounting.services import AccountingError
from apps.core.tenancy import company_context

from .helpers import CHECK_VIOLATION, DAY, D, db_rejects, line, post, reverse_entry

pytestmark = pytest.mark.django_db


@pytest.fixture
def manual(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield post(
            admin_a,
            [
                line(ledger_a["601"], debit="60000"),
                line(ledger_a["601"], debit="40000"),
                line(ledger_a["571"], credit="100000"),
            ],
        )


def test_partial_then_remaining(manual, admin_a):
    partial = reverse_entry(
        manual, date=DAY, user=admin_a, allocations={2: D("20000"), 3: D("20000")}
    )
    assert partial.is_partial
    assert list(
        partial.lines.order_by("line_no").values_list("original_line_no", "debit", "credit")
    ) == [(2, -20000, 0), (3, 0, -20000)]
    with pytest.raises(AccountingError, match="saldo ha cambiado"):
        reverse_entry(manual, date=DAY, user=admin_a)
    with pytest.raises(AccountingError, match="saldo pendiente"):
        reverse_entry(
            manual,
            date=DAY,
            user=admin_a,
            previous_corrections=1,
            allocations={2: D("30000"), 3: D("30000")},
        )
    final = reverse_entry(manual, date=DAY, user=admin_a, previous_corrections=1)
    assert not final.is_partial
    assert list(final.lines.order_by("line_no").values_list("debit", "credit")) == [
        (-60000, 0),
        (-20000, 0),
        (0, -80000),
    ]
    with pytest.raises(AccountingError, match="ya está revertido"):
        reverse_entry(manual, date=DAY, user=admin_a)
    assert JournalEntry.objects.count() == 3


@pytest.mark.parametrize(
    "amounts", [{}, {1: 1}, {1: 0, 3: 0}, {1: 2, 3: 3}, {1: 2, 4: 2}, {2: 40001, 3: 40001}]
)
def test_invalid_partial(manual, admin_a, amounts):
    with pytest.raises(AccountingError):
        reverse_entry(
            manual, date=DAY, user=admin_a, allocations={n: D(str(v)) for n, v in amounts.items()}
        )
    assert JournalEntry.objects.count() == 1


def test_database_checks_cumulative_balance(manual, admin_a, monkeypatch):
    amounts = {2: D("25000"), 3: D("25000")}
    first = services._correction_lines(manual, amounts)
    reverse_entry(manual, date=DAY, user=admin_a, allocations=amounts)
    # Simula un cálculo obsoleto incluso tras pasar el control de versión.
    monkeypatch.setattr(services, "_correction_lines", lambda *_: first)
    assert (
        db_rejects(
            lambda: reverse_entry(
                manual, date=DAY, user=admin_a, allocations=amounts, previous_corrections=1
            )
        )
        == CHECK_VIOLATION
    )
    assert JournalEntry.objects.count() == 2
