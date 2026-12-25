"""Función 4a-bis (1), parte A: corrección por storno en negativo (migración 0021).

Criterios por defecto (POR VERIFICAR, consulta-2 1.1-1.5): la reversión repite las líneas
del original en la MISMA columna con los importes en negativo (también el importe en
moneda), siempre del asiento entero y con la fecha de la corrección. Solo sus líneas
(``is_storno``) pueden ser negativas; la partida doble se mantiene (sumas negativas).
"""

import datetime
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounting import reports, services
from apps.accounting.models import JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    D,
    db_accepts,
    db_rejects,
    line,
    post,
    raw_entry,
    raw_line,
    reverse_entry,
)
from .party_data import make_party

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"
LATER = datetime.date(2026, 3, 15)


@pytest.fixture
def ctx(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


@pytest.fixture
def original(ctx, admin_a):
    """Compra de 10 000 XAF (15,24 EUR) pagada por caja y banco."""
    return post(
        admin_a,
        [
            line(
                ctx["601"],
                debit="10000",
                description="Mercaderías",
                currency="EUR",
                amount_currency=D("15.24"),
                exchange_rate=D("655.957"),
            ),
            line(ctx["571"], credit="4000"),
            line(ctx["521"], credit="6000"),
        ],
        description="Compra",
    )


def _net_by_account(**filters):
    rows = (
        JournalEntryLine.objects.filter(**filters)
        .values("account_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    return {r["account_id"]: r["debit"] - r["credit"] for r in rows}


# --------------------------------------------------------------------------- forma


def test_storno_repeats_lines_in_same_column_with_negative_amounts(original, admin_a):
    storno = reverse_entry(original, date=LATER, user=admin_a)
    assert storno.reversal_of_id == original.pk
    assert storno.date == LATER  # fecha de la corrección (1.3)
    assert storno.journal_id == original.journal_id
    orig = list(original.lines.order_by("line_no"))
    rev = list(storno.lines.order_by("line_no"))
    assert len(rev) == len(orig) == storno.line_count
    for o, r in zip(orig, rev, strict=True):
        assert (r.line_no, r.account_id, r.party_id) == (o.line_no, o.account_id, o.party_id)
        assert (r.debit, r.credit) == (-o.debit, -o.credit)
        assert r.currency == o.currency
        assert r.exchange_rate == o.exchange_rate
        assert r.amount_currency == (None if o.amount_currency is None else -o.amount_currency)
        assert r.is_storno and not o.is_storno
        assert r.debit <= 0 and r.credit <= 0
        assert (r.debit < 0) != (r.credit < 0)
    # Partida doble con sumas negativas.
    totals = storno.lines.aggregate(d=Sum("debit"), c=Sum("credit"))
    assert totals["d"] == totals["c"] == D("-10000")


def test_storno_audit_records_negative_lines(original, admin_a):
    storno = reverse_entry(original, date=LATER, user=admin_a)
    log = AuditLog.objects.get(action=AuditAction.REVERSE, object_id=str(storno.pk))
    lines = log.changes["lines"]
    assert lines[0]["debit"] == "-10000.00" and lines[0]["credit"] == "0.00"
    assert lines[0]["amount_currency"] == "-15.24"
    assert lines[1]["debit"] == "0.00" and lines[1]["credit"] == "-4000.00"
    assert log.changes["reversal_of"] == original.number


def test_storno_cancels_balances_exactly_like_the_column_swap(original, admin_a):
    """Saldos: el storno deja cada cuenta igual que la inversión de columnas anterior
    (neto del original + neto de la corrección = 0)."""
    before = _net_by_account(entry=original)
    storno = reverse_entry(original, date=LATER, user=admin_a)
    swapped = {account: -net for account, net in before.items()}  # método anterior
    assert _net_by_account(entry=storno) == swapped
    total = _net_by_account(entry__in=[original, storno])
    assert set(total.values()) == {D("0")}


def test_storno_with_party_keeps_party(ctx, admin_a):
    services.set_account_requires_party(ctx["701"], requires_party=True, user=admin_a)
    customer = make_party(admin_a, name="Cliente", is_customer=True)
    sale = post(
        admin_a,
        [line(ctx["571"], debit="500"), line(ctx["701"], credit="500", party=customer)],
    )
    storno = reverse_entry(sale, date=DAY, user=admin_a)
    rev = storno.lines.get(line_no=2)
    assert (rev.party_id, rev.credit, rev.debit) == (customer.pk, D("-500"), D("0"))


def test_storno_is_never_partial_and_takes_no_lines(original, admin_a):
    with pytest.raises(TypeError):
        services._post_entry(
            date=LATER,
            description="x",
            lines=[line(original.lines.first().account, debit="1")],
            user=admin_a,
            document_reference="X",
            reversal_of=original,
        )


def test_storno_cannot_be_reversed_and_original_only_once(original, admin_a):
    storno = reverse_entry(original, date=LATER, user=admin_a)
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(storno, date=LATER, user=admin_a)
    assert excinfo.value.code == "is_reversal"
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(original, date=LATER, user=admin_a)
    assert excinfo.value.code == "already_reversed"


# ------------------------------------------------------- negativos fuera del storno


@pytest.mark.parametrize("side", ["debit", "credit"])
def test_service_rejects_negative_amounts_in_manual_entries(ctx, admin_a, side):
    other = "credit" if side == "debit" else "debit"
    lines = [
        line(ctx["601"], **{side: "-100"}),
        line(ctx["571"], **{other: "-100"}),
    ]
    with pytest.raises(AccountingError) as excinfo:
        post(admin_a, lines)
    assert excinfo.value.code == "negative"
    assert "storno" in str(excinfo.value) and "Revertir" in str(excinfo.value)


def test_service_rejects_negative_foreign_amount_in_manual_entries(ctx, admin_a):
    lines = [
        line(
            ctx["601"],
            debit="100",
            currency="EUR",
            amount_currency=D("-0.15"),
            exchange_rate=D("655.957"),
        ),
        line(ctx["571"], credit="100"),
    ]
    with pytest.raises(AccountingError) as excinfo:
        post(admin_a, lines)
    assert excinfo.value.code == "negative"


def test_storno_line_validation_rejects_positive_amounts(ctx):
    bad = line(ctx["601"], debit="100")
    with pytest.raises(AccountingError) as excinfo:
        services._validate_line(1, bad, "XAF", set(), is_reversal=True)
    assert excinfo.value.code == "positive"


@pytest.mark.parametrize("amount", ["-100", "-0.5", "−100"])
def test_api_rejects_negative_amounts_with_clear_message(
    client_for, admin_a, company_a, ledger_a, amount
):
    from .helpers import od_journal

    with company_context(company_a):
        journal = od_journal().pk
    response = client_for(admin_a, company_a).post(
        f"{BASE}/entries/",
        {
            "journal": journal,
            "date": DAY.isoformat(),
            "description": "Negativo",
            "document_reference": "X-1",
            "lines": [
                {"account": ledger_a["601"].pk, "debit": amount},
                {"account": ledger_a["571"].pk, "credit": "100"},
            ],
        },
        format="json",
    )
    assert response.status_code == 400
    text = str(response.json())
    assert "negativos" in text and "Revertir" in text


# --------------------------------------------------------------------------- base


@pytest.fixture
def raw(company_a, ctx, admin_a):
    return {"company": company_a.pk, "user": admin_a.pk, "ledger": ctx}


def _raw_entry(raw, **kwargs):
    return raw_entry(raw["company"], raw["user"], **kwargs)


def test_db_rejects_negative_amounts_in_normal_entries(raw):
    acc = raw["ledger"]

    def entry(debit, credit, is_storno=None):
        def run():
            e = _raw_entry(raw)
            raw_line(raw["company"], e, 1, acc["601"].pk, debit=debit, is_storno=is_storno)
            raw_line(raw["company"], e, 2, acc["571"].pk, credit=credit, is_storno=is_storno)

        return run

    assert db_rejects(entry("-100", "-100")) == CHECK_VIOLATION
    # Marcar las líneas como storno en un asiento normal tampoco vale (line_guard).
    assert db_rejects(entry("-100", "-100", is_storno=True)) == CHECK_VIOLATION
    db_accepts(entry("100", "100"))


def test_db_rejects_positive_or_swapped_lines_in_reversals(raw, original):
    """La reversión con columnas intercambiadas (método anterior) ya no se admite, ni
    líneas positivas, ni importes que no son el negativo exacto del original."""
    lines = list(original.lines.order_by("line_no"))

    def reversal(rows, is_storno=None):
        def run():
            e = _raw_entry(raw, reversal_of_id=original.pk, line_count=len(rows))
            for n, (o, debit, credit, amount) in enumerate(rows, start=1):
                raw_line(
                    raw["company"],
                    e,
                    n,
                    o.account_id,
                    debit=debit,
                    credit=credit,
                    currency=o.currency,
                    amount_currency=amount,
                    exchange_rate=o.exchange_rate,
                    is_storno=is_storno,
                )

        return run

    def neg(value):
        return str(-value)

    amount = [None if o.amount_currency is None else o.amount_currency for o in lines]
    exact = [(o, neg(o.debit), neg(o.credit), a and -a) for o, a in zip(lines, amount, strict=True)]
    swapped = [(o, str(o.credit), str(o.debit), a) for o, a in zip(lines, amount, strict=True)]
    wrong = [(o, d if i else "-9999", c, a) for i, (o, d, c, a) in enumerate(exact)]
    positive_currency = [(o, d, c, a and -a) for o, d, c, a in exact]

    assert db_rejects(reversal(swapped)) == CHECK_VIOLATION
    assert db_rejects(reversal(swapped, is_storno=False)) == CHECK_VIOLATION
    assert db_rejects(reversal(exact, is_storno=False)) == CHECK_VIOLATION
    assert db_rejects(reversal(wrong)) == CHECK_VIOLATION
    assert db_rejects(reversal(positive_currency)) == CHECK_VIOLATION
    assert db_rejects(reversal(exact[:-1])) == CHECK_VIOLATION
    db_accepts(reversal(exact))


def test_db_constraints_names_and_definitions():
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = "
            "'accounting_journalentryline'::regclass AND contype = 'c'"
        )
        names = {r[0] for r in cursor.fetchall()}
    assert {"line_amounts_sign", "line_one_side", "line_foreign_currency_complete"} <= names
    assert "line_amounts_non_negative" not in names


# ------------------------------------------------------------------------ informes


def test_reports_sum_negatives_in_their_column(original, admin_a):
    storno = reverse_entry(original, date=LATER, user=admin_a)
    period = {"date_from": datetime.date(2026, 1, 1), "date_to": datetime.date(2026, 12, 31)}

    journal = reports.general_journal(user=admin_a, **period)
    assert journal.totals.debit == journal.totals.credit == D("0.00")
    assert [e.id for e in journal.entries] == [original.pk, storno.pk]

    balance = reports.trial_balance(user=admin_a, **period)
    rows = {r.code: r for r in balance.rows}
    # Las cuentas con movimientos que se anulan siguen apareciendo (se cuentan líneas).
    for code in ("601", "571", "521"):
        amounts = rows[code].amounts
        assert amounts.period_debit == amounts.period_credit == D("0.00")
        assert amounts.closing_debit == amounts.closing_credit == D("0.00")
    assert balance.totals.period_debit == balance.totals.period_credit == D("0.00")

    account_id = original.lines.get(line_no=1).account_id
    ledger = reports.general_ledger(user=admin_a, account_id=account_id, **period)
    assert [line.debit for line in ledger.lines] == [D("10000.00"), D("-10000.00")]
    assert [line.balance for line in ledger.lines] == [D("10000.00"), D("0.00")]
    assert ledger.totals.debit == D("0.00") and ledger.closing_balance == D("0.00")

    centralization = reports.monthly_centralization(user=admin_a, **period)
    march = [m for m in centralization.months if m.month == 3][0]
    assert march.totals.debit == march.totals.credit == D("0.00")


def test_storno_in_later_period_moves_balance_between_periods(original, admin_a):
    """Saldo de marzo con la compra y de abril tras la corrección: los mismos que con la
    inversión de columnas (el neto por cuenta no cambia)."""
    april = datetime.date(2026, 4, 2)
    reverse_entry(original, date=april, user=admin_a)
    account_id = original.lines.get(line_no=1).account_id
    march = reports.general_ledger(
        user=admin_a,
        account_id=account_id,
        date_from=datetime.date(2026, 3, 1),
        date_to=datetime.date(2026, 3, 31),
    )
    assert march.closing_balance == D("10000.00")
    april_report = reports.general_ledger(
        user=admin_a,
        account_id=account_id,
        date_from=datetime.date(2026, 4, 1),
        date_to=datetime.date(2026, 4, 30),
    )
    assert april_report.opening_balance == D("10000.00")
    assert april_report.totals.debit == D("-10000.00") and april_report.totals.credit == D("0")
    assert april_report.closing_balance == D("0.00")


def test_api_shows_storno_amounts_as_negative_text(client_for, admin_a, original, company_a):
    storno = reverse_entry(original, date=LATER, user=admin_a)
    response = client_for(admin_a, company_a).get(f"{BASE}/entries/{storno.pk}/")
    assert response.status_code == 200
    body = response.json()
    assert body["reversal_of"] == original.pk
    assert body["total_debit"] == body["total_credit"] == "-10000.00"
    assert [(x["debit"], x["credit"]) for x in body["lines"]] == [
        ("-10000.00", "0.00"),
        ("0.00", "-4000.00"),
        ("0.00", "-6000.00"),
    ]
    assert body["lines"][0]["amount_currency"] == "-15.24"


def test_deactivated_account_rule_uses_net_effect(ctx, admin_a):
    """La regla «una reversión no deja saldo en una cuenta desactivada» sigue valiendo con
    el storno (el efecto neto se calcula igual)."""
    entry = post(admin_a, [line(ctx["601"], debit="100"), line(ctx["571"], credit="100")])
    # Saldo 0 en 521 desactivada no interviene; la reversión deja 601 y 571 a cero.
    storno = reverse_entry(entry, date=DAY, user=admin_a)
    assert _net_by_account(entry__in=[entry, storno]) == {
        ctx["601"].pk: Decimal("0"),
        ctx["571"].pk: Decimal("0"),
    }
