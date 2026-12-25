"""Informes con reversiones antiguas (columnas intercambiadas, anteriores a la migración
0021) mezcladas con stornos nuevos en negativo.

Las reversiones antiguas ya no se pueden crear (la base exige el storno), así que se
crean en una base desechable ANTES de la 0021 (como ``test_storno_registration_migration``),
se migra hasta el final y se ejecutan los informes REALES contra esa base. El diario, el
mayor y el balance deben cuadrar entre sí y con las sumas de las líneas, y las dos formas
de corrección dejan el mismo saldo cero.
"""

import datetime
from decimal import Decimal

import pytest
from django.db import DEFAULT_DB_ALIAS, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.accounting import reports
from apps.core.models import User
from apps.core.tenancy import company_context

from .test_storno_registration_migration import (  # noqa: F401  (fixture scratch)
    _as_company,
    _legacy_data,
    _post_new,
    _q,
    scratch,  # noqa: F811
)

pytestmark = pytest.mark.django_db


class _UseScratchAsDefault:
    """Durante el bloque, el alias ``default`` (el que usan los servicios y la tenencia)
    apunta a la base desechable. Se restaura siempre."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.previous = connections[DEFAULT_DB_ALIAS]
        connections[DEFAULT_DB_ALIAS] = self.conn
        return self.conn

    def __exit__(self, *exc):
        connections[DEFAULT_DB_ALIAS] = self.previous
        return False


def _line_sums(conn, company, date_from, date_to, account_id=None):
    with transaction.atomic(using=conn.alias):
        _as_company(conn, company)
        extra, params = "", [date_from, date_to]
        if account_id is not None:
            extra, params = " AND l.account_id = %s", [*params, account_id]
        return _q(
            conn,
            "SELECT coalesce(sum(l.debit), 0), coalesce(sum(l.credit), 0) "
            "FROM accounting_journalentryline l JOIN accounting_journalentry e "
            "ON e.id = l.entry_id WHERE e.date BETWEEN %s AND %s" + extra,  # noqa: S608
            params,
        )[0]


def test_reports_reconcile_with_legacy_swapped_reversals_and_new_stornos(scratch):  # noqa: F811
    seed, fys, (e1, e2, e3, e4) = _legacy_data(scratch)
    # Hasta el final (también las migraciones de otras apps que dependen de la 0021).
    MigrationExecutor(scratch).migrate(MigrationExecutor(scratch).loader.graph.leaf_nodes())
    # Storno nuevo del asiento de febrero de 2026 (e4 es la reversión antigua de e1).
    e7 = _post_new(scratch, seed, "2026-04-02", reversal_of=e2)
    company = seed["company"]
    accounts = seed["accounts"]
    year = {"date_from": datetime.date(2026, 1, 1), "date_to": datetime.date(2026, 12, 31)}

    with _UseScratchAsDefault(scratch), transaction.atomic():
        user = User.objects.get(pk=seed["user"])
        with company_context(company):
            journal = reports.general_journal(user=user, page_size=100, **year)
            balance = reports.trial_balance(user=user, include_zero=True, **year)
            ledgers = {
                code: reports.general_ledger(
                    user=user, account_id=account_id, page_size=100, **year
                )
                for code, account_id in accounts.items()
            }
            full = reports.trial_balance(
                user=user, date_from=datetime.date(2025, 1, 1), date_to=year["date_to"]
            )
    total_debit, total_credit = _line_sums(scratch, company, **year)

    # El diario contiene la reversión antigua (positiva, columnas cambiadas) y el storno.
    ids = [e.id for e in journal.entries]
    assert e4 in ids and e7 in ids and e2 in ids
    assert journal.totals.debit == journal.totals.credit == Decimal(total_debit)
    assert journal.totals.credit == Decimal(total_credit)
    # En 2026: e2 (+100), e4 (reversión antigua, +100 en las columnas cambiadas) y e7
    # (storno, -100 en las columnas originales): movimientos netos 100 a cada lado.
    assert journal.totals.debit == Decimal("100")

    rows = {r.code: r.amounts for r in balance.rows}
    assert balance.totals.period_debit == journal.totals.debit
    assert balance.totals.period_credit == journal.totals.credit
    for code, account_id in accounts.items():
        debit, credit = _line_sums(scratch, company, account_id=account_id, **year)
        assert rows[code].period_debit == debit and rows[code].period_credit == credit
        ledger = ledgers[code]
        assert sum((x.debit for x in ledger.lines), Decimal(0)) == debit
        assert sum((x.credit for x in ledger.lines), Decimal(0)) == credit
        assert ledger.closing_balance == rows[code].closing_debit - rows[code].closing_credit
    # 601 en 2026: saldo inicial +200 (e1 y e3 de 2025); la reversión antigua de e1 (Haber
    # 100) y el storno de e2 (Debe −100) dejan solo e3: 100.
    assert rows["601"].opening_debit == Decimal("200")
    assert rows["601"].period_debit == Decimal("0")  # e2 (+100) y su storno (−100)
    assert rows["601"].period_credit == Decimal("100")  # reversión antigua de e1
    assert rows["601"].closing_debit == Decimal("100")
    assert rows["571"].closing_credit == Decimal("100")
    # Desde 2025, el balance cuadra en todas las columnas.
    assert full.totals.closing_debit == full.totals.closing_credit == Decimal("100")
    assert full.totals.period_debit == full.totals.period_credit
