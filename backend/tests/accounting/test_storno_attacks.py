"""Pruebas de ataque del storno y de la numeración por ejercicio (función 4a-bis, parte 1).

Complementan ``test_storno.py`` y ``test_registration_by_fiscal_year.py``:

- SQL directo con el rol de la aplicación: stornos parciales, desiguales, con líneas de
  más, con otra cuenta, tercero, tipo de cambio u orden; ``is_storno`` falso o mezclado;
  storno de un storno; storno de otra empresa; UPDATE de líneas ya contabilizadas.
- Servicio y API: negativos fuera del storno, campos de storno inyectados, último día
  del ejercicio frente al primero del siguiente, periodo bloqueado, moneda extranjera,
  importes máximos, cuenta desactivada después del storno.
- Numeración: ejercicio de 18 meses, asiento tardío en el ejercicio anterior abierto,
  sin huecos tras errores y reintentos (idempotencia).
- Informes: diario, mayor, balance y saldos por tercero cuadran entre sí con stornos;
  periodo con solo stornos.

La regla del storno en otro ejercicio (``other_fiscal_year``) es una decisión provisional
del usuario del 17-12-2026: POR VERIFICAR (consulta 2, pregunta 1.6).
"""

import datetime
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.accounting import reports, services
from apps.accounting.models import (
    AccountingPeriod,
    FiscalYear,
    JournalEntry,
    JournalEntryLine,
    Sequence,
)
from apps.accounting.services import AccountingError
from apps.core.tenancy import company_context

from .conftest import make_ledger
from .helpers import (
    CHECK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    D,
    db_accepts,
    db_rejects,
    line,
    od_journal,
    post,
    raw_entry,
    raw_line,
    reverse_entry,
    simple_entry,
    sql,
)
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"
DEC_31 = datetime.date(2025, 12, 31)
JAN_1 = datetime.date(2026, 1, 1)
XAF_MAX = D("999999999999999999")  # NUMERIC(20, 2) admite 18 dígitos enteros


@pytest.fixture
def ctx(company_a, ledger_a, admin_a):
    with company_context(company_a):
        yield ledger_a


@pytest.fixture
def original(ctx, admin_a):
    """Tres líneas, una en EUR: 601 D 10 000 (15,24 EUR) / 571 H 4 000 / 521 H 6 000."""
    return post(
        admin_a,
        [
            line(
                ctx["601"],
                debit="10000",
                currency="EUR",
                amount_currency=D("15.24"),
                exchange_rate=D("655.957"),
            ),
            line(ctx["571"], credit="4000"),
            line(ctx["521"], credit="6000"),
        ],
    )


def _code(excinfo):
    return excinfo.value.code


def _sequences():
    return dict(Sequence.objects.values_list("key", "last_value"))


def _net(entries):
    rows = (
        JournalEntryLine.objects.filter(entry__in=entries)
        .values("account_id")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    )
    return {r["account_id"]: r["d"] - r["c"] for r in rows}


# ============================================================ SQL directo (rol app)


def _raw_storno(company_id, user_id, original, rows, *, line_count=None, **entry_kwargs):
    """Reversión por SQL directo con las líneas ``rows``:
    (account_id, debit, credit, currency, amount_currency, exchange_rate, is_storno)."""

    def run():
        e = raw_entry(
            company_id,
            user_id,
            reversal_of_id=original.pk,
            line_count=len(rows) if line_count is None else line_count,
            **entry_kwargs,
        )
        for n, (account, debit, credit, cur, amount, rate, flag) in enumerate(rows, start=1):
            raw_line(
                company_id,
                e,
                n,
                account,
                debit=debit,
                credit=credit,
                currency=cur,
                amount_currency=amount,
                exchange_rate=rate,
                is_storno=flag,
            )
        return e

    return run


def _exact_rows(original):
    return [
        (
            o.account_id,
            str(-o.debit),
            str(-o.credit),
            o.currency,
            None if o.amount_currency is None else str(-o.amount_currency),
            None if o.exchange_rate is None else str(o.exchange_rate),
            None,
        )
        for o in original.lines.order_by("line_no")
    ]


@pytest.fixture
def raw(company_a, admin_a, ctx):
    return company_a.pk, admin_a.pk


def test_sql_partial_storno_with_half_amounts_balanced_is_rejected(raw, original):
    """Storno parcial cuadrado (la mitad de cada línea): la base exige el storno exacto."""
    rows = [
        (a, str(D(d) / 2), str(D(c) / 2), cur, None if amt is None else str(D(amt) / 2), r, f)
        for a, d, c, cur, amt, r, f in _exact_rows(original)
    ]
    assert db_rejects(_raw_storno(*raw, original, rows)) == CHECK_VIOLATION
    assert not JournalEntry.objects.filter(reversal_of=original).exists()


def test_sql_unequal_storno_is_rejected(raw, original):
    """Storno descuadrado (una línea con otro importe)."""
    rows = _exact_rows(original)
    a, d, c, cur, amt, r, f = rows[1]
    rows[1] = (a, d, "-3999", cur, amt, r, f)
    assert db_rejects(_raw_storno(*raw, original, rows)) == CHECK_VIOLATION


def test_sql_storno_with_extra_balanced_lines_is_rejected(raw, original, ctx):
    rows = _exact_rows(original) + [
        (ctx["701"].pk, "-1", "0", None, None, None, None),
        (ctx["701"].pk, "0", "-1", None, None, None, None),
    ]
    assert db_rejects(_raw_storno(*raw, original, rows)) == CHECK_VIOLATION


@pytest.mark.parametrize("change", ["account", "exchange_rate", "currency_amount", "order"])
def test_sql_storno_must_mirror_account_rate_amount_and_line_order(raw, original, ctx, change):
    rows = _exact_rows(original)
    if change == "account":
        a, d, c, cur, amt, r, f = rows[1]
        rows[1] = (ctx["701"].pk, d, c, cur, amt, r, f)
    elif change == "exchange_rate":
        a, d, c, cur, amt, r, f = rows[0]
        rows[0] = (a, d, c, cur, amt, "655.958", f)
    elif change == "currency_amount":
        a, d, c, cur, amt, r, f = rows[0]
        rows[0] = (a, d, c, cur, "-15.25", r, f)
    else:  # mismas líneas, otro orden (line_no distinto)
        rows[1], rows[2] = rows[2], rows[1]
    assert db_rejects(_raw_storno(*raw, original, rows)) == CHECK_VIOLATION
    db_accepts(_raw_storno(*raw, original, _exact_rows(original)))  # control positivo


def test_sql_storno_with_other_party_is_rejected(company_a, admin_a):
    ledger = make_party_ledger(company_a, admin_a)
    with company_context(company_a):
        p1 = make_party(admin_a, "Cliente 1", code="C1")
        p2 = make_party(admin_a, "Cliente 2", code="C2")
        sale = post(
            admin_a,
            [line(ledger["411"], debit="500", party=p1), line(ledger["701"], credit="500")],
        )
        lines = list(sale.lines.order_by("line_no"))

        def run(party_id):
            def go():
                e = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=sale.pk, line_count=2)
                for o in lines:
                    sql(
                        "INSERT INTO accounting_journalentryline (company_id, entry_id, line_no, "
                        "account_id, debit, credit, description, party_id, is_storno) "
                        "VALUES (%s, %s, %s, %s, %s, %s, '', %s, true)",
                        [
                            company_a.pk,
                            e,
                            o.line_no,
                            o.account_id,
                            -o.debit,
                            -o.credit,
                            party_id if o.party_id else None,
                        ],
                    )

            return go

        assert db_rejects(run(p2.pk)) == CHECK_VIOLATION
        db_accepts(run(p1.pk))


def test_sql_storno_lines_with_is_storno_false_or_mixed_are_rejected(raw, original):
    rows = _exact_rows(original)
    all_false = [(*r[:6], False) for r in rows]
    mixed = [(*r[:6], i != 1) for i, r in enumerate(rows)]
    assert db_rejects(_raw_storno(*raw, original, all_false)) == CHECK_VIOLATION
    assert db_rejects(_raw_storno(*raw, original, mixed)) == CHECK_VIOLATION


def test_sql_is_storno_true_with_positive_amounts_in_a_normal_entry_is_rejected(raw, ctx):
    company_id, user_id = raw

    def run():
        e = raw_entry(company_id, user_id)
        raw_line(company_id, e, 1, ctx["601"].pk, debit="100", is_storno=True)
        raw_line(company_id, e, 2, ctx["571"].pk, credit="100", is_storno=True)

    assert db_rejects(run) == CHECK_VIOLATION


def test_sql_negative_on_both_sides_or_mixed_signs_in_a_normal_entry_is_rejected(raw, ctx):
    """Asiento normal con un negativo que cuadra (D 100 y D −100 / nada) o con la
    misma línea en las dos columnas con signos opuestos."""
    company_id, user_id = raw

    def run(lines):
        def go():
            e = raw_entry(company_id, user_id, line_count=len(lines))
            for n, (code, debit, credit) in enumerate(lines, start=1):
                raw_line(company_id, e, n, ctx[code].pk, debit=debit, credit=credit)

        return go

    assert db_rejects(run([("601", "100", "0"), ("571", "-100", "0")])) == CHECK_VIOLATION
    assert db_rejects(run([("601", "100", "-100"), ("571", "0", "0")])) == CHECK_VIOLATION
    assert db_rejects(run([("601", "-0.01", "0"), ("571", "0", "-0.01")])) == CHECK_VIOLATION


def test_sql_storno_of_a_storno_is_rejected(raw, original, admin_a):
    storno = reverse_entry(original, date=original.date, user=admin_a)
    rows = [
        (
            o.account_id,
            str(-o.debit),
            str(-o.credit),
            o.currency,
            None if o.amount_currency is None else str(-o.amount_currency),
            None if o.exchange_rate is None else str(o.exchange_rate),
            None,
        )
        for o in storno.lines.order_by("line_no")
    ]
    # Doble negación: importes positivos, is_storno = true (es una reversión).
    state = db_rejects(_raw_storno(*raw, storno, rows))
    assert state == CHECK_VIOLATION
    assert JournalEntry.objects.filter(reversal_of=storno).count() == 0


def test_sql_storno_of_another_company_entry_is_rejected(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_b):
        foreign = simple_entry(admin_b, ledger_b["601"], ledger_b["571"], amount="100")
    with company_context(company_a):

        def run():
            e = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=foreign.pk)
            raw_line(company_a.pk, e, 1, ledger_a["601"].pk, debit="-100")
            raw_line(company_a.pk, e, 2, ledger_a["571"].pk, credit="-100")

        assert db_rejects(run) is not None
    with company_context(company_b):
        assert not JournalEntry.objects.filter(reversal_of=foreign).exists()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE accounting_journalentryline SET is_storno = NOT is_storno WHERE entry_id = %s",
        "UPDATE accounting_journalentryline SET debit = -debit, credit = -credit "
        "WHERE entry_id = %s",
        "UPDATE accounting_journalentry SET fiscal_year_id = fiscal_year_id WHERE id = %s",
        "UPDATE accounting_journalentry SET posting_number = posting_number + 100 WHERE id = %s",
        "DELETE FROM accounting_journalentryline WHERE entry_id = %s",
    ],
)
def test_sql_posted_storno_cannot_be_changed_or_deleted(original, admin_a, statement):
    storno = reverse_entry(original, date=original.date, user=admin_a)
    state = db_rejects(lambda: sql(statement, [storno.pk]))
    assert state in (INSUFFICIENT_PRIVILEGE, CHECK_VIOLATION, "P0001")


# ============================================================ servicio y API


def test_create_entry_does_not_accept_storno_fields(ctx, admin_a, original):
    with pytest.raises(TypeError):
        post(
            admin_a,
            [line(ctx["601"], debit="1"), line(ctx["571"], credit="1")],
            reversal_of=original,
        )
    with pytest.raises(TypeError):
        line(ctx["601"], debit="1", is_storno=True)


@pytest.mark.parametrize(
    "tamper",
    [
        {"reversal_of": "ORIGINAL"},
        {"is_storno": True},
        {"posting_number": 1},
        {"registration_number": 1},
        {"fiscal_year": 1},
    ],
)
def test_api_create_rejects_storno_and_numbering_fields(
    client_for, admin_a, company_a, ctx, original, tamper
):
    if tamper.get("reversal_of") == "ORIGINAL":
        tamper = {"reversal_of": original.pk}
    body = {
        "journal": od_journal().pk,
        "date": "2026-03-01",
        "description": "Inyección",
        "document_reference": "X-1",
        "lines": [
            {"account": ctx["601"].pk, "debit": "100"},
            {"account": ctx["571"].pk, "credit": "100"},
        ],
        **tamper,
    }
    before = JournalEntry.objects.count()
    response = client_for(admin_a, company_a).post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400, response.content
    assert JournalEntry.objects.count() == before


def test_api_line_with_is_storno_is_rejected(client_for, admin_a, company_a, ctx):
    body = {
        "journal": od_journal().pk,
        "date": "2026-03-01",
        "description": "Inyección",
        "document_reference": "X-1",
        "lines": [
            {"account": ctx["601"].pk, "debit": "-100", "is_storno": True},
            {"account": ctx["571"].pk, "credit": "-100", "is_storno": True},
        ],
    }
    response = client_for(admin_a, company_a).post(f"{BASE}/entries/", body, format="json")
    assert response.status_code == 400
    assert JournalEntry.objects.count() == 0


def test_api_reverse_rejects_lines_or_amounts(client_for, admin_a, company_a, original):
    """El storno es siempre del asiento entero: la API no acepta líneas ni importes."""
    for extra in ({"lines": []}, {"amount": "-1"}, {"partial": True}):
        response = client_for(admin_a, company_a).post(
            f"{BASE}/entries/{original.pk}/reverse/",
            {"date": "2026-03-02", "document_reference": "C-1", **extra},
            format="json",
        )
        assert response.status_code == 400, extra
    assert not JournalEntry.objects.filter(reversal_of=original).exists()


@pytest.mark.parametrize("value", ["-0", "-0.00", "0E-2", "-1E2"])
def test_service_rejects_negative_zero_and_exponent_amounts(ctx, admin_a, value):
    """«−0» no es un storno ni un importe: un lado a cero en las dos columnas no vale;
    un exponente negativo es negativo."""
    with pytest.raises(AccountingError):
        post(admin_a, [line(ctx["601"], debit=value), line(ctx["571"], credit=value)])
    assert JournalEntry.objects.count() == 0


# --------------------------------------------------- límite del ejercicio (POR VERIFICAR)


def test_storno_on_last_day_of_fiscal_year_is_accepted_and_first_day_of_next_is_rejected(
    ctx, admin_a
):
    entry = simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2025, 6, 1))
    before = _sequences()
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(entry, date=JAN_1, user=admin_a)
    assert _code(excinfo) == "other_fiscal_year"
    assert excinfo.value.field == "date"
    assert _sequences() == before  # el rechazo no consume ningún número
    storno = reverse_entry(entry, date=DEC_31, user=admin_a)
    assert storno.fiscal_year_id == entry.fiscal_year_id
    assert storno.registration_number == entry.registration_number + 1
    assert storno.posting_number == entry.posting_number + 1


def test_storno_same_day_of_an_entry_dated_on_the_last_day(ctx, admin_a):
    entry = simple_entry(admin_a, ctx["601"], ctx["571"], date=DEC_31)
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(entry, date=JAN_1, user=admin_a)
    assert _code(excinfo) == "other_fiscal_year"
    assert reverse_entry(entry, date=DEC_31, user=admin_a).number == "OD-2025-000002"


def test_entry_on_first_day_of_a_year_can_be_reversed_in_that_year(ctx, admin_a):
    entry = simple_entry(admin_a, ctx["601"], ctx["571"], date=JAN_1)
    storno = reverse_entry(entry, date=JAN_1, user=admin_a)
    assert storno.fiscal_year_id == entry.fiscal_year_id


def test_api_storno_in_other_fiscal_year_is_400_with_code_and_no_number(
    client_for, admin_a, company_a, ctx
):
    entry = simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2025, 11, 30))
    api = client_for(admin_a, company_a)
    url = f"{BASE}/entries/{entry.pk}/reverse/"
    key = {"HTTP_IDEMPOTENCY_KEY": "storno-otro-ejercicio-1"}
    bad = api.post(url, {"date": "2026-01-02", "document_reference": "C-1"}, format="json", **key)
    assert bad.status_code == 400
    assert bad.json()["code"] == "other_fiscal_year"
    assert "cuenta 12" in bad.json()["detail"]
    # Mismo Idempotency-Key con una fecha válida: el 4xx no se guardó, se contabiliza.
    good = api.post(url, {"date": "2025-12-31", "document_reference": "C-1"}, format="json", **key)
    assert good.status_code == 201, good.content
    assert good.json()["registration_number"] == entry.registration_number + 1
    again = api.post(url, {"date": "2025-12-31", "document_reference": "C-1"}, format="json", **key)
    assert again.status_code == 201 and again["Idempotent-Replayed"] == "true"
    assert JournalEntry.objects.filter(reversal_of=entry).count() == 1


def test_storno_on_last_day_in_a_locked_december_is_rejected(ctx, admin_a):
    entry = simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2025, 6, 1))
    december = AccountingPeriod.objects.get(start_date=datetime.date(2025, 12, 1))
    services.lock_period(december, user=admin_a)
    before = _sequences()
    with pytest.raises(AccountingError):
        reverse_entry(entry, date=DEC_31, user=admin_a)
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(entry, date=JAN_1, user=admin_a)
    assert _code(excinfo) == "other_fiscal_year"
    assert _sequences() == before
    # En noviembre, abierto, sí.
    assert reverse_entry(entry, date=datetime.date(2025, 11, 30), user=admin_a).pk


# --------------------------------------------------------------- moneda extranjera


@pytest.mark.parametrize(
    ("currency", "amount", "rate", "base"),
    [
        ("EUR", "0.01", "655.957", "7"),  # céntimo mínimo
        ("USD", "1234567.89", "600.5", "741358018"),  # importe en moneda grande
        ("EUR", "15.24", "655.957", "9997"),
    ],
)
def test_foreign_currency_storno_negates_amount_and_keeps_rate(
    ctx, admin_a, currency, amount, rate, base
):
    entry = post(
        admin_a,
        [
            line(ctx["571"], debit=base),
            line(
                ctx["701"],
                credit=base,
                currency=currency,
                amount_currency=D(amount),
                exchange_rate=D(rate),
            ),
        ],
    )
    storno = reverse_entry(entry, date=entry.date, user=admin_a)
    foreign = storno.lines.get(line_no=2)
    assert (foreign.currency, foreign.exchange_rate) == (currency, D(rate))
    assert foreign.amount_currency == -D(amount)
    assert foreign.credit == -D(base) and foreign.debit == 0
    net_foreign = JournalEntryLine.objects.filter(entry__in=[entry, storno], line_no=2).aggregate(
        s=Sum("amount_currency")
    )["s"]
    assert net_foreign == 0
    assert set(_net([entry, storno]).values()) == {D("0")}


def test_foreign_currency_storno_in_an_eur_company(company_eur, ledger_eur, admin_a):
    """Empresa con moneda base EUR: el storno de una línea en XAF (0 decimales) y de los
    céntimos en EUR."""
    with company_context(company_eur):
        entry = post(
            admin_a,
            [
                line(
                    ledger_eur["601"],
                    debit="1.53",
                    currency="XAF",
                    amount_currency=D("1000"),
                    exchange_rate=D("0.00152449"),
                ),
                line(ledger_eur["571"], credit="1.53"),
            ],
        )
        storno = reverse_entry(entry, date=entry.date, user=admin_a)
        first = storno.lines.get(line_no=1)
        assert (first.debit, first.amount_currency) == (D("-1.53"), D("-1000"))
        assert set(_net([entry, storno]).values()) == {D("0")}


def test_storno_of_maximum_xaf_amounts(ctx, admin_a):
    entry = post(
        admin_a,
        [line(ctx["601"], debit=str(XAF_MAX)) for _ in range(3)]
        + [line(ctx["571"], credit=str(XAF_MAX)) for _ in range(3)],
    )
    storno = reverse_entry(entry, date=entry.date, user=admin_a)
    totals = storno.lines.aggregate(d=Sum("debit"), c=Sum("credit"))
    assert totals["d"] == totals["c"] == -3 * XAF_MAX
    balance = reports.trial_balance(
        user=admin_a, date_from=datetime.date(2026, 1, 1), date_to=datetime.date(2026, 12, 31)
    )
    rows = {r.code: r.amounts for r in balance.rows}
    assert rows["601"].period_debit == 0 and rows["601"].closing_debit == 0


# --------------------------------------------------------------- cuenta desactivada


def test_account_deactivated_after_storno_keeps_history_and_blocks_new_movements(ctx, admin_a):
    entry = simple_entry(admin_a, ctx["601"], ctx["571"], amount="250")
    storno = reverse_entry(entry, date=entry.date, user=admin_a)
    # El storno deja 601 a cero: se puede desactivar.
    services.set_account_active(ctx["601"], is_active=False, user=admin_a)
    # El storno no se puede revertir (ni reactivar el movimiento por esa vía).
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(storno, date=entry.date, user=admin_a)
    assert _code(excinfo) == "is_reversal"
    # Ni contabilizar en ella.
    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx["601"], ctx["571"])
    # Los informes siguen mostrando sus movimientos (netos) y su saldo cero.
    ledger = reports.general_ledger(
        user=admin_a,
        account_id=ctx["601"].pk,
        date_from=datetime.date(2026, 1, 1),
        date_to=datetime.date(2026, 12, 31),
    )
    assert [x.debit for x in ledger.lines] == [D("250.00"), D("-250.00")]
    assert ledger.closing_balance == 0
    balance = reports.trial_balance(
        user=admin_a,
        date_from=datetime.date(2026, 1, 1),
        date_to=datetime.date(2026, 12, 31),
        include_zero=True,
    )
    row = {r.code: r for r in balance.rows}["601"]
    assert not row.is_active and row.amounts.period_debit == 0


def test_storno_that_would_leave_a_deactivated_account_with_balance_is_rejected(ctx, admin_a):
    first = simple_entry(admin_a, ctx["601"], ctx["571"], amount="100")
    simple_entry(admin_a, ctx["571"], ctx["601"], amount="100")  # 601 queda a cero
    services.set_account_active(ctx["601"], is_active=False, user=admin_a)
    before = _sequences()
    with pytest.raises(AccountingError) as excinfo:
        reverse_entry(first, date=first.date, user=admin_a)
    assert _code(excinfo) == "inactive_account_balance"
    assert _sequences() == before


# ============================================================ numeración


@pytest.mark.no_fiscal_years
def test_eighteen_month_fiscal_year_is_one_registration_series_with_stornos(company_a, admin_a):
    with company_context(company_a):
        services.create_fiscal_year(
            start_date=datetime.date(2024, 7, 1), end_date=DEC_31, user=admin_a
        )
        services.create_fiscal_year(start_date=JAN_1, user=admin_a)
        ledger = make_ledger(company_a, admin_a)
        a = simple_entry(admin_a, ledger["601"], ledger["571"], date=datetime.date(2024, 7, 1))
        b = simple_entry(admin_a, ledger["601"], ledger["571"], date=datetime.date(2025, 6, 30))
        # Storno de julio de 2024 en diciembre de 2025: mismo ejercicio (18 meses).
        sa = reverse_entry(a, date=DEC_31, user=admin_a)
        c = simple_entry(admin_a, ledger["601"], ledger["571"], date=JAN_1)
        with pytest.raises(AccountingError) as excinfo:
            reverse_entry(b, date=JAN_1, user=admin_a)
        assert _code(excinfo) == "other_fiscal_year"
        sb = reverse_entry(b, date=DEC_31, user=admin_a)
    assert [x.registration_number for x in (a, b, sa, sb)] == [1, 2, 3, 5 - 1]
    assert c.registration_number == 1
    assert [x.posting_number for x in (a, b, sa, c, sb)] == [1, 2, 3, 4, 5]
    assert [x.number for x in (a, b, sa, sb, c)] == [
        "OD-2024-000001",
        "OD-2025-000001",
        "OD-2025-000002",
        "OD-2025-000003",
        "OD-2026-000001",
    ]


def test_late_entry_and_its_storno_in_the_previous_open_fiscal_year(ctx, admin_a):
    cur = [simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2026, 2, 1))]
    prev = [simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2025, 3, 1))]
    cur.append(simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2026, 2, 2)))
    late = simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2025, 12, 30))
    prev.append(late)
    prev.append(reverse_entry(late, date=DEC_31, user=admin_a))
    cur.append(reverse_entry(cur[0], date=datetime.date(2026, 2, 3), user=admin_a))
    assert [e.registration_number for e in prev] == [1, 2, 3]
    assert [e.registration_number for e in cur] == [1, 2, 3]
    postings = sorted(e.posting_number for e in prev + cur)
    assert postings == list(range(1, 7))
    for fy_id in {e.fiscal_year_id for e in prev + cur}:
        numbers = sorted(
            JournalEntry.objects.filter(fiscal_year_id=fy_id).values_list(
                "registration_number", flat=True
            )
        )
        assert numbers == list(range(1, len(numbers) + 1))


def test_no_gaps_after_service_errors_rollbacks_and_api_retries(
    client_for, admin_a, company_a, ctx
):
    """Errores de todo tipo intercalados (fecha futura, otro ejercicio, ya revertido,
    descuadre, transacción deshecha) y reintentos con Idempotency-Key: las tres series
    siguen sin huecos y sus secuencias acaban en el último número."""
    from django.db import transaction

    api = client_for(admin_a, company_a)
    good = {
        "journal": od_journal().pk,
        "date": "2025-05-01",
        "description": "Reintento",
        "document_reference": "R-1",
        "lines": [
            {"account": ctx["601"].pk, "debit": "100"},
            {"account": ctx["571"].pk, "credit": "100"},
        ],
    }
    key = {"HTTP_IDEMPOTENCY_KEY": "reintento-sin-huecos-1"}
    unbalanced = {**good, "lines": [good["lines"][0], {**good["lines"][1], "credit": "99"}]}
    assert api.post(f"{BASE}/entries/", unbalanced, format="json", **key).status_code == 400
    first = api.post(f"{BASE}/entries/", good, format="json", **key)
    assert first.status_code == 201
    assert api.post(f"{BASE}/entries/", good, format="json", **key)["Idempotent-Replayed"]
    e1 = JournalEntry.objects.get(pk=first.json()["id"])

    with pytest.raises(AccountingError):
        simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2099, 1, 1))

    class Abort(Exception):
        pass

    with pytest.raises(Abort), transaction.atomic():
        simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2025, 5, 2))
        raise Abort
    with pytest.raises(AccountingError):
        reverse_entry(e1, date=datetime.date(2026, 1, 5), user=admin_a)
    s1 = reverse_entry(e1, date=datetime.date(2025, 5, 3), user=admin_a)
    with pytest.raises(AccountingError):
        reverse_entry(e1, date=datetime.date(2025, 5, 3), user=admin_a)
    e2 = simple_entry(admin_a, ctx["601"], ctx["571"], date=datetime.date(2026, 1, 5))

    assert (e1.posting_number, s1.posting_number, e2.posting_number) == (1, 2, 3)
    assert (e1.registration_number, s1.registration_number, e2.registration_number) == (1, 2, 1)
    seq = _sequences()
    assert seq[services.POSTING_SERIES] == 3
    assert seq[services.REGISTRATION_SERIES.format(fiscal_year_id=e1.fiscal_year_id)] == 2
    assert seq[services.REGISTRATION_SERIES.format(fiscal_year_id=e2.fiscal_year_id)] == 1
    assert seq[services.ENTRY_SERIES.format(journal_id=od_journal().pk, year=2025)] == 2


# ============================================================ informes


def _year(user, year, **extra):
    return {
        "user": user,
        "date_from": datetime.date(year, 1, 1),
        "date_to": datetime.date(year, 12, 31),
        **extra,
    }


def _all_ledger_lines(user, account_id, **period):
    lines, page = [], 1
    while True:
        report = reports.general_ledger(
            user=user, account_id=account_id, page=page, page_size=500, **period
        )
        lines += report.lines
        if page >= report.page.num_pages:
            return report, lines
        page += 1


def test_journal_ledger_balance_and_party_balance_reconcile_with_stornos(company_a, admin_a):
    ledger = make_party_ledger(company_a, admin_a)
    with company_context(company_a):
        p1 = make_party(admin_a, "Cliente 1", code="C1")
        p2 = make_party(admin_a, "Cliente 2", code="C2")
        entries = []
        for n, (party, amount, day) in enumerate(
            [(p1, "1000", 5), (p2, "250", 6), (p1, "75", 7), (p2, "999999999", 8)]
        ):
            e = post(
                admin_a,
                [
                    line(ledger["411"], debit=amount, party=party),
                    line(ledger["701"], credit=amount),
                ],
                date=datetime.date(2025, 3, day),
            )
            entries.append(e)
            if n % 2 == 0:
                entries.append(reverse_entry(e, date=datetime.date(2025, 4, day), user=admin_a))
        pay = post(
            admin_a,
            [line(ledger["571"], debit="40"), line(ledger["411"], credit="40", party=p1)],
            date=datetime.date(2025, 5, 1),
        )
        entries.append(pay)
        entries.append(reverse_entry(pay, date=datetime.date(2025, 5, 2), user=admin_a))

        period = _year(admin_a, 2025)
        journal = reports.general_journal(page_size=100, **period)
        balance = reports.trial_balance(**period, include_zero=True)
        parties = reports.party_balance(**period, account_code="411", include_zero=True)

        # Diario: los mismos totales que el balance (movimientos netos de stornos).
        assert journal.totals.debit == journal.totals.credit
        assert journal.totals.debit == balance.totals.period_debit
        assert journal.totals.credit == balance.totals.period_credit
        expected = sum((line_.debit for e in entries for line_ in e.lines.all()), D("0"))
        assert journal.totals.debit == expected

        rows = {r.code: r.amounts for r in balance.rows}
        for code in ("411", "571", "701"):
            report, lines = _all_ledger_lines(
                admin_a, ledger[code].pk, **{k: v for k, v in period.items() if k != "user"}
            )
            assert sum((x.debit for x in lines), D("0")) == rows[code].period_debit
            assert sum((x.credit for x in lines), D("0")) == rows[code].period_credit
            assert report.closing_balance == rows[code].closing_debit - rows[code].closing_credit

        # Saldos por tercero = balance de la 411 (no hay líneas sin tercero en la 411).
        assert parties.totals.period_debit == rows["411"].period_debit
        assert parties.totals.period_credit == rows["411"].period_credit
        by_party = {r.party.id: r.totals for r in parties.rows}
        assert by_party[p1.pk].closing_debit == D("0")  # 1000 y 75 revertidos; 40 revertido
        assert by_party[p1.pk].period_debit == D("0") and by_party[p1.pk].period_credit == 0
        assert by_party[p2.pk].closing_debit == D("1000000249")
        ledger_p1 = reports.party_ledger(
            user=admin_a, party_id=p1.pk, date_from=period["date_from"], date_to=period["date_to"]
        )
        assert ledger_p1.closing_balance == 0
        assert ledger_p1.totals.debit == 0 and ledger_p1.totals.credit == 0


def test_period_with_only_stornos(ctx, admin_a):
    """Un mes con solo correcciones: movimientos negativos en su columna, saldo final 0 y
    saldo inicial del mes anterior; el diario y el balance coinciden."""
    e1 = simple_entry(
        admin_a, ctx["601"], ctx["571"], amount="300", date=datetime.date(2025, 6, 10)
    )
    e2 = simple_entry(admin_a, ctx["571"], ctx["701"], amount="80", date=datetime.date(2025, 6, 11))
    reverse_entry(e1, date=datetime.date(2025, 7, 1), user=admin_a)
    reverse_entry(e2, date=datetime.date(2025, 7, 31), user=admin_a)
    july = {"date_from": datetime.date(2025, 7, 1), "date_to": datetime.date(2025, 7, 31)}
    journal = reports.general_journal(user=admin_a, **july)
    assert len(journal.entries) == 2
    assert journal.totals.debit == journal.totals.credit == D("-380.00")
    balance = reports.trial_balance(user=admin_a, **july)
    rows = {r.code: r.amounts for r in balance.rows}
    assert rows["601"].opening_debit == D("300") and rows["601"].period_debit == D("-300")
    assert rows["601"].closing_debit == 0 and rows["601"].closing_credit == 0
    assert rows["571"].period_debit == D("-80") and rows["571"].period_credit == D("-300")
    assert balance.totals.period_debit == balance.totals.period_credit == D("-380")
    assert balance.totals.closing_debit == balance.totals.closing_credit == 0
    central = reports.monthly_centralization(user=admin_a, **july)
    assert central.totals.debit == central.totals.credit == D("-380")
    ledger = reports.general_ledger(user=admin_a, account_id=ctx["571"].pk, **july)
    assert ledger.opening_balance == D("-220")
    assert [x.balance for x in ledger.lines] == [D("80"), D("0")]


def test_reports_are_isolated_from_another_company_stornos(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    with company_context(company_b):
        e = simple_entry(admin_b, ledger_b["601"], ledger_b["571"], amount="777")
        reverse_entry(e, date=e.date, user=admin_b)
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="5")
        balance = reports.trial_balance(**_year(admin_a, 2026), include_zero=True)
        journal = reports.general_journal(**_year(admin_a, 2026))
    assert balance.totals.period_debit == D("5")
    assert journal.totals.debit == D("5") and len(journal.entries) == 1
    # Y la numeración de B no afecta a la de A.
    with company_context(company_a):
        assert set(JournalEntry.objects.values_list("posting_number", flat=True)) == {1}
    with company_context(company_b):
        assert sorted(JournalEntry.objects.values_list("posting_number", flat=True)) == [1, 2]


def test_api_entry_detail_of_storno_marks_fiscal_year(client_for, admin_a, company_a, original):
    storno = reverse_entry(original, date=original.date, user=admin_a)
    body = client_for(admin_a, company_a).get(f"{BASE}/entries/{storno.pk}/").json()
    fy = FiscalYear.objects.get(pk=original.fiscal_year_id)
    assert body["fiscal_year"] == fy.pk
    assert body["registration_number"] == 2
    assert all(Decimal(x["debit"]) <= 0 and Decimal(x["credit"]) <= 0 for x in body["lines"])
    detail = client_for(admin_a, company_a).get(f"{BASE}/entries/{original.pk}/").json()
    assert detail["reversed_by"] == storno.pk
    assert all(Decimal(x["debit"]) >= 0 and Decimal(x["credit"]) >= 0 for x in detail["lines"])
