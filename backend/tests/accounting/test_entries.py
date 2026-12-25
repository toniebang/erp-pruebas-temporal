"""Asientos: partida doble, importes, cuentas válidas y moneda extranjera.

Cada regla se prueba en el servicio y, con SQL directo, en la base de datos.
"""

import datetime

import pytest
from django.db import DatabaseError, connection

from apps.accounting import services
from apps.accounting.models import JournalEntry, JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.models import AuditLog
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    FK_VIOLATION,
    NUMERIC_OVERFLOW,
    D,
    db_accepts,
    db_rejects,
    line,
    post,
    raw_entry,
    raw_line,
    simple_entry,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


@pytest.fixture
def ctx_eur(company_eur, ledger_eur):
    with company_context(company_eur):
        yield ledger_eur


def _raw_entry_with_lines(company, user, lines, **entry_kwargs):
    """Inserta por SQL un asiento con líneas (account, debit, credit[, extra])."""

    entry_kwargs.setdefault("line_count", max(len(lines), 2))

    def run():
        entry_id = raw_entry(company.pk, user.pk, **entry_kwargs)
        for n, (account, debit, credit, *extra) in enumerate(lines, start=1):
            raw_line(company.pk, entry_id, n, account.pk, debit, credit, *extra)
        return entry_id

    return run


def _assert_nothing_posted():
    assert not JournalEntry.objects.exists()
    assert not JournalEntryLine.objects.exists()
    assert not AuditLog.objects.filter(object_type="accounting.JournalEntry").exists()


# --------------------------------------------------------------------------- cuadre


def test_balanced_entry_is_posted_with_numbered_lines(ctx_a, admin_a):
    entry = post(
        admin_a,
        [
            line(ctx_a["601"], debit="1000"),
            line(ctx_a["571"], credit="600", description="  efectivo "),
            line(ctx_a["521"], credit="400"),
        ],
        description="  Compra de mercaderías ",
    )
    entry.refresh_from_db()
    assert entry.description == "Compra de mercaderías"
    assert entry.created_by == admin_a
    lines = list(entry.lines.order_by("line_no"))
    assert [(ln.line_no, ln.account.code, ln.debit, ln.credit) for ln in lines] == [
        (1, "601", D("1000"), D("0")),
        (2, "571", D("0"), D("600")),
        (3, "521", D("0"), D("400")),
    ]
    assert lines[1].description == "efectivo"
    assert sum(ln.debit for ln in lines) == sum(ln.credit for ln in lines)


def test_unbalanced_entry_is_rejected_by_service(ctx_a, admin_a):
    with pytest.raises(AccountingError):
        post(admin_a, [line(ctx_a["601"], debit="1000"), line(ctx_a["571"], credit="999")])
    _assert_nothing_posted()


def test_unbalanced_entry_is_rejected_by_database(company_a, ctx_a, admin_a):
    unbalanced = [(ctx_a["601"], "1000", "0"), (ctx_a["571"], "0", "999")]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, unbalanced)) == CHECK_VIOLATION


def test_balanced_raw_entry_is_accepted_by_database(company_a, ctx_a, admin_a):
    """Control positivo de las pruebas con SQL directo."""
    balanced = [(ctx_a["601"], "1000", "0"), (ctx_a["571"], "0", "1000")]
    db_accepts(_raw_entry_with_lines(company_a, admin_a, balanced))


@pytest.mark.parametrize("n_lines", [0, 1])
def test_entry_with_fewer_than_two_lines_is_rejected_by_service(ctx_a, admin_a, n_lines):
    lines = [line(ctx_a["601"], debit="1000")][:n_lines]
    with pytest.raises(AccountingError):
        post(admin_a, lines)
    _assert_nothing_posted()


def test_entry_without_lines_is_rejected_by_database(company_a, ctx_a, admin_a):
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, [])) == CHECK_VIOLATION


def test_entry_with_a_single_line_is_rejected_by_database(company_a, ctx_a, admin_a):
    # Una sola línea nunca cuadra; con importe cero la rechaza ya la CHECK de la línea.
    one = [(ctx_a["601"], "1000", "0")]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, one)) == CHECK_VIOLATION


def test_entry_description_is_required(ctx_a, admin_a):
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], description="   ")


def test_entry_date_must_be_a_date_not_a_datetime(ctx_a, admin_a):
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], date=datetime.datetime(2026, 3, 1))
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], date="2026-03-01")


def test_create_entry_requires_active_company(ledger_a, admin_a):
    from apps.core.tenancy import NoActiveCompanyError

    with pytest.raises(NoActiveCompanyError):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])


# --------------------------------------------------------------------------- importes


@pytest.mark.parametrize(
    ("debit", "credit"),
    [("1000", "1000"), ("0", "0"), ("-1000", "0"), ("0", "-1000")],
    ids=["debit_and_credit", "both_zero", "negative_debit", "negative_credit"],
)
def test_line_needs_exactly_one_positive_side_in_service(ctx_a, admin_a, debit, credit):
    lines = [
        line(ctx_a["601"], debit=debit, credit=credit),
        line(ctx_a["571"], debit=debit, credit=credit),
    ]
    with pytest.raises(AccountingError):
        post(admin_a, lines)
    _assert_nothing_posted()


@pytest.mark.parametrize(
    ("debit", "credit"),
    [("1000", "1000"), ("0", "0"), ("-1000", "0"), ("0", "-1000"), ("-5", "5")],
    ids=["debit_and_credit", "both_zero", "negative_debit", "negative_credit", "mixed_sign"],
)
def test_line_needs_exactly_one_positive_side_in_database(company_a, ctx_a, admin_a, debit, credit):
    lines = [(ctx_a["601"], debit, credit), (ctx_a["571"], debit, credit)]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == CHECK_VIOLATION


@pytest.mark.parametrize("bad", [1000.0, 1000, "1000", None, D("NaN"), D("Infinity")])
def test_amounts_must_be_finite_decimals_never_float(ctx_a, admin_a, bad):
    lines = [
        services.LineInput(account=ctx_a["601"], debit=bad),
        line(ctx_a["571"], credit="1000"),
    ]
    with pytest.raises(AccountingError):
        post(admin_a, lines)
    _assert_nothing_posted()


def test_xaf_amounts_reject_decimals_in_service(ctx_a, admin_a):
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], amount="1000.5")
    _assert_nothing_posted()


def test_xaf_amount_with_zero_decimals_written_out_is_accepted(ctx_a, admin_a):
    entry = simple_entry(admin_a, ctx_a["601"], ctx_a["571"], amount="1000.00")
    assert entry.lines.get(line_no=1).debit == D("1000")


def test_xaf_amounts_reject_decimals_in_database(company_a, ctx_a, admin_a):
    lines = [(ctx_a["601"], "1000.5", "0"), (ctx_a["571"], "0", "1000.5")]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == CHECK_VIOLATION


def test_eur_company_accepts_cents(ctx_eur, admin_a):
    entry = simple_entry(admin_a, ctx_eur["601"], ctx_eur["571"], amount="0.01")
    assert entry.lines.get(line_no=1).debit == D("0.01")


def test_eur_company_rejects_more_than_two_decimals_in_service(ctx_eur, admin_a):
    for amount in ("0.001", "10.005"):
        with pytest.raises(AccountingError):
            simple_entry(admin_a, ctx_eur["601"], ctx_eur["571"], amount=amount)
    _assert_nothing_posted()


def test_eur_company_rejects_sub_cent_amount_in_database(company_eur, ctx_eur, admin_a):
    lines = [(ctx_eur["601"], "0.001", "0"), (ctx_eur["571"], "0", "0.001")]
    assert db_rejects(_raw_entry_with_lines(company_eur, admin_a, lines)) == CHECK_VIOLATION


def test_eur_company_accepts_cents_in_database(company_eur, ctx_eur, admin_a):
    lines = [(ctx_eur["601"], "0.01", "0"), (ctx_eur["571"], "0", "0.01")]
    db_accepts(_raw_entry_with_lines(company_eur, admin_a, lines))


def test_largest_xaf_amount_is_accepted(ctx_a, admin_a):
    biggest = "999999999999999999"  # 10^18 - 1, sin decimales en XAF
    entry = simple_entry(admin_a, ctx_a["601"], ctx_a["571"], amount=biggest)
    assert entry.lines.get(line_no=1).debit == D(biggest)


def test_largest_eur_amount_is_accepted(ctx_eur, admin_a):
    biggest = "999999999999999999.99"
    entry = simple_entry(admin_a, ctx_eur["601"], ctx_eur["571"], amount=biggest)
    assert entry.lines.get(line_no=1).debit == D(biggest)


@pytest.mark.parametrize("amount", ["1000000000000000000", "1E+30"])
def test_amount_above_maximum_is_rejected_by_service(ctx_a, admin_a, amount):
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], amount=amount)
    _assert_nothing_posted()


def test_amount_above_maximum_is_rejected_by_database(company_a, ctx_a, admin_a):
    lines = [(ctx_a["601"], "1000000000000000000", "0"), (ctx_a["571"], "0", "1000000000000000000")]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == NUMERIC_OVERFLOW


def test_many_maximum_lines_can_sum_beyond_column_precision(ctx_a, admin_a):
    """Los totales no están limitados por NUMERIC(20, 2): solo cada línea."""
    biggest = "999999999999999999"
    entry = post(
        admin_a,
        [
            line(ctx_a["601"], debit=biggest),
            line(ctx_a["521"], debit=biggest),
            line(ctx_a["571"], credit=biggest),
            line(ctx_a["701"], credit=biggest),
        ],
    )
    assert entry.lines.count() == 4


# --------------------------------------------------------------------------- cuentas


def test_inactive_account_is_rejected_by_service(ctx_a, admin_a):
    services.set_account_active(ctx_a["601"], is_active=False, user=admin_a)
    ctx_a["601"].refresh_from_db()
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    _assert_nothing_posted()


def test_inactive_account_is_rejected_by_database(company_a, ctx_a, admin_a):
    services.set_account_active(ctx_a["601"], is_active=False, user=admin_a)
    lines = [(ctx_a["601"], "1000", "0"), (ctx_a["571"], "0", "1000")]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == CHECK_VIOLATION


def test_stale_active_account_object_is_rejected_by_service(ctx_a, admin_a):
    """El servicio relee las cuentas tras bloquearlas: un objeto desactualizado no cuela."""
    stale = ctx_a["601"]
    services.set_account_active(stale, is_active=False, user=admin_a)
    assert stale.is_active is True  # objeto en memoria desactualizado
    with pytest.raises(AccountingError):
        simple_entry(admin_a, stale, ctx_a["571"])
    _assert_nothing_posted()


def test_stale_active_account_object_is_still_rejected_by_database(ctx_a, admin_a, monkeypatch):
    """Aunque el servicio no relea la cuenta, la base rechaza contabilizar en una desactivada."""
    monkeypatch.setattr(services, "_lock_and_refresh_accounts", lambda lines: lines)
    stale = ctx_a["601"]
    services.set_account_active(stale, is_active=False, user=admin_a)
    assert stale.is_active is True
    with pytest.raises(DatabaseError) as excinfo:
        simple_entry(admin_a, stale, ctx_a["571"])
    assert excinfo.value.__cause__.sqlstate == CHECK_VIOLATION
    _assert_nothing_posted()


def test_account_with_subaccounts_is_rejected_by_service(ctx_a, admin_a):
    services.create_account(code="6011", name="Hija", user=admin_a)
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    _assert_nothing_posted()


def test_account_with_subaccounts_is_rejected_by_database(company_a, ctx_a, admin_a):
    services.create_account(code="6011", name="Hija", user=admin_a)
    lines = [(ctx_a["601"], "1000", "0"), (ctx_a["571"], "0", "1000")]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == CHECK_VIOLATION


def test_account_of_another_company_is_rejected_by_service(company_a, ledger_a, ledger_b, admin_a):
    with company_context(company_a):
        with pytest.raises(AccountingError):
            simple_entry(admin_a, ledger_b["601"], ledger_a["571"])
        _assert_nothing_posted()


def test_account_of_another_company_is_rejected_by_database(company_a, ledger_a, ledger_b, admin_a):
    with company_context(company_a):
        lines = [(ledger_b["601"], "1000", "0"), (ledger_a["571"], "0", "1000")]
        state = db_rejects(_raw_entry_with_lines(company_a, admin_a, lines))
        # La RLS oculta la cuenta ajena al trigger de guarda (23514); si no existiera
        # el trigger, la FK compuesta (company_id, account_id) daría 23503.
        assert state in (CHECK_VIOLATION, FK_VIOLATION)


def test_line_pointing_to_entry_of_another_company_is_rejected_by_composite_fk(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_b):
        foreign_entry = simple_entry(admin_b, ledger_b["601"], ledger_b["571"])
    with company_context(company_a):

        def run():
            raw_line(company_a.pk, foreign_entry.pk, 99, ledger_a["601"].pk, "1000", "0")

        assert db_rejects(run) == FK_VIOLATION


def test_reversal_of_entry_of_another_company_is_rejected_by_composite_fk(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_b):
        foreign_entry = simple_entry(admin_b, ledger_b["601"], ledger_b["571"])
    with company_context(company_a):
        state = db_rejects(
            lambda: raw_entry(company_a.pk, admin_a.pk, reversal_of_id=foreign_entry.pk)
        )
        assert state == FK_VIOLATION


@pytest.mark.parametrize(
    ("table", "column", "ref_table"),
    [
        ("accounting_account", "parent_id", "accounting_account"),
        ("accounting_journalentry", "reversal_of_id", "accounting_journalentry"),
        ("accounting_journalentryline", "entry_id", "accounting_journalentry"),
        ("accounting_journalentryline", "account_id", "accounting_account"),
    ],
)
def test_composite_same_company_foreign_keys_exist(table, column, ref_table):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = to_regclass(%s) AND conname = %s AND contype = 'f'",
            [table, f"{table}_{column}_same_company"],
        )
        row = cursor.fetchone()
    assert row is not None
    assert row[0] == f"FOREIGN KEY (company_id, {column}) REFERENCES {ref_table}(company_id, id)"


# --------------------------------------------------------------------------- moneda extranjera


def _fx(account, *, debit="0", credit="0", currency="EUR", amount="15.24", rate="655.957"):
    return line(
        account,
        debit=debit,
        credit=credit,
        currency=currency,
        amount_currency=None if amount is None else D(amount),
        exchange_rate=None if rate is None else D(rate),
    )


def test_foreign_currency_line_is_stored_with_amount_and_rate(ctx_a, admin_a):
    entry = post(admin_a, [_fx(ctx_a["601"], debit="10000"), line(ctx_a["571"], credit="10000")])
    stored = entry.lines.get(line_no=1)
    assert (stored.currency, stored.amount_currency, stored.exchange_rate) == (
        "EUR",
        D("15.24"),
        D("655.957"),
    )
    plain = entry.lines.get(line_no=2)
    assert (plain.currency, plain.amount_currency, plain.exchange_rate) == (None, None, None)


@pytest.mark.parametrize(
    ("currency", "amount", "rate"),
    [("EUR", None, None), ("EUR", "15.24", None), (None, "15.24", "655.957"), (None, None, "1")],
)
def test_foreign_currency_fields_go_together_in_service(ctx_a, admin_a, currency, amount, rate):
    bad = _fx(ctx_a["601"], debit="10000", currency=currency, amount=amount, rate=rate)
    with pytest.raises(AccountingError):
        post(admin_a, [bad, line(ctx_a["571"], credit="10000")])
    _assert_nothing_posted()


@pytest.mark.parametrize(
    ("currency", "amount", "rate"),
    [
        ("EUR", None, None),
        ("EUR", "15.24", None),
        (None, "15.24", "655.957"),
        ("GBP", "15.24", "655.957"),
        ("EUR", "0", "655.957"),
        ("EUR", "15.24", "0"),
        ("EUR", "-15.24", "655.957"),
    ],
)
def test_foreign_currency_check_in_database(company_a, ctx_a, admin_a, currency, amount, rate):
    lines = [
        (ctx_a["601"], "10000", "0", currency, amount, rate),
        (ctx_a["571"], "0", "10000"),
    ]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == CHECK_VIOLATION


def test_foreign_currency_cannot_be_the_base_currency_in_service(ctx_a, admin_a):
    with pytest.raises(AccountingError):
        post(
            admin_a,
            [
                _fx(ctx_a["601"], debit="10000", currency="XAF", amount="10000", rate="1"),
                line(ctx_a["571"], credit="10000"),
            ],
        )
    _assert_nothing_posted()


def test_foreign_currency_cannot_be_the_base_currency_in_database(company_a, ctx_a, admin_a):
    lines = [
        (ctx_a["601"], "10000", "0", "XAF", "10000", "1"),
        (ctx_a["571"], "0", "10000"),
    ]
    assert db_rejects(_raw_entry_with_lines(company_a, admin_a, lines)) == CHECK_VIOLATION


@pytest.mark.parametrize(
    ("currency", "amount", "rate"),
    [
        ("GBP", "15.24", "655.957"),
        ("EUR", "0", "655.957"),
        ("EUR", "-15.24", "655.957"),
        ("EUR", "15.24", "0"),
        ("EUR", "15.24", "-1"),
    ],
)
def test_foreign_currency_values_must_be_valid_in_service(ctx_a, admin_a, currency, amount, rate):
    bad = _fx(ctx_a["601"], debit="10000", currency=currency, amount=amount, rate=rate)
    with pytest.raises(AccountingError):
        post(admin_a, [bad, line(ctx_a["571"], credit="10000")])


@pytest.mark.parametrize("field", ["amount_currency", "exchange_rate"])
def test_foreign_currency_amount_and_rate_cannot_be_float(ctx_a, admin_a, field):
    values = {"currency": "EUR", "amount_currency": D("15.24"), "exchange_rate": D("655.957")}
    values[field] = float(values[field])
    bad = services.LineInput(account=ctx_a["601"], debit=D("10000"), **values)
    with pytest.raises(AccountingError):
        post(admin_a, [bad, line(ctx_a["571"], credit="10000")])


def test_foreign_amount_scale_follows_the_foreign_currency_eur(ctx_a, admin_a):
    """Empresa en XAF con línea en EUR: el importe en EUR admite 2 decimales, no 3."""
    ok = post(admin_a, [_fx(ctx_a["601"], debit="10000"), line(ctx_a["571"], credit="10000")])
    assert ok.lines.get(line_no=1).amount_currency == D("15.24")
    with pytest.raises(AccountingError):
        post(
            admin_a,
            [_fx(ctx_a["601"], debit="10000", amount="15.245"), line(ctx_a["571"], credit="10000")],
        )


def test_foreign_amount_scale_follows_the_foreign_currency_xaf(ctx_eur, admin_a):
    """Empresa en EUR con línea en XAF: el importe en XAF no admite decimales."""
    ok = post(
        admin_a,
        [
            _fx(ctx_eur["601"], debit="15.24", currency="XAF", amount="10000"),
            line(ctx_eur["571"], credit="15.24"),
        ],
    )
    assert ok.lines.get(line_no=1).amount_currency == D("10000")
    with pytest.raises(AccountingError):
        post(
            admin_a,
            [
                _fx(ctx_eur["601"], debit="15.24", currency="XAF", amount="10000.5"),
                line(ctx_eur["571"], credit="15.24"),
            ],
        )


def test_foreign_xaf_amount_with_decimals_is_rejected_by_database(company_eur, ctx_eur, admin_a):
    lines = [
        (ctx_eur["601"], "15.24", "0", "XAF", "10000.5", "0.00152449"),
        (ctx_eur["571"], "0", "15.24"),
    ]
    assert db_rejects(_raw_entry_with_lines(company_eur, admin_a, lines)) == CHECK_VIOLATION


@pytest.mark.parametrize("rate", ["655.957000001", "10000000000"])
def test_exchange_rate_scale_and_limit_are_validated_by_service(ctx_a, admin_a, rate):
    lines = [
        line(
            ctx_a["601"],
            debit="655957",
            currency="EUR",
            amount_currency=D("1000"),
            exchange_rate=D(rate),
        ),
        line(ctx_a["571"], credit="655957"),
    ]
    with pytest.raises(AccountingError):
        post(admin_a, lines)


def test_reversal_of_is_not_a_public_parameter_of_create_entry(ctx_a, admin_a):
    """Las reversiones solo se crean con reverse_entry (que hace las comprobaciones)."""
    entry = simple_entry(admin_a, ctx_a["601"], ctx_a["571"])
    with pytest.raises(TypeError):
        simple_entry(admin_a, ctx_a["601"], ctx_a["571"], reversal_of=entry)
