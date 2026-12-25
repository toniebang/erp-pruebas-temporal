"""Pruebas adversariales de la contabilidad auxiliar (función 5):

- desactivar un tercero solo con saldo cero en cada cuenta (D-062) y reversiones que
  usarían un tercero desactivado;
- idempotencia: repetir un POST de asiento con tercero después de desactivarlo;
- informes por tercero: invariantes con asientos aleatorios (hypothesis), sin
  compensación entre terceros, saldo acumulado entre páginas, foto fija, cuentas sin
  tercero, aislamiento, límite de frecuencia real y número de consultas constante.

No repite ``test_parties_reports.py`` ni ``test_parties_posting.py``."""

import datetime
import json
from decimal import Decimal

import pytest
from django.conf import settings
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from hypothesis import HealthCheck, given
from hypothesis import settings as hsettings
from hypothesis import strategies as st

from apps.accounting import reports, services
from apps.accounting.models import JournalEntry
from apps.accounting.services import AccountingError
from apps.core.models import AuditLog
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from apps.parties.models import Party
from apps.parties.services import PartyError
from tests.conftest import company_host

from .helpers import D, line, od_journal, post, reverse_entry, reverse_in_fiscal_year
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"
DAY1 = datetime.date(2025, 3, 1)
DAY2 = datetime.date(2025, 3, 10)
DAY3 = datetime.date(2025, 4, 1)
COLUMNS = (
    "opening_debit",
    "opening_credit",
    "period_debit",
    "period_credit",
    "closing_debit",
    "closing_credit",
)


@pytest.fixture
def ledger(company_a, admin_a):
    ledger = make_party_ledger(company_a, admin_a)
    with company_context(company_a):
        ledger["421"] = services.create_account(code="421", name="Personal", user=admin_a)
    return ledger


@pytest.fixture
def api(client_for, admin_a, company_a):
    client = client_for(admin_a)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    return client


def _sale(user, ledger, party, amount="100", date=DAY1):
    return post(
        user,
        [line(ledger["411"], debit=amount, party=party), line(ledger["701"], credit=amount)],
        date=date,
    )


def _collect(user, ledger, party, amount="100", date=DAY2):
    return post(
        user,
        [line(ledger["571"], debit=amount), line(ledger["411"], credit=amount, party=party)],
        date=date,
    )


def _deactivate(party, user):
    return party_services.set_party_active(party, is_active=False, user=user)


# ===================================================== desactivar con saldo cero (D-062)


def test_party_with_debit_balance_cannot_be_deactivated_and_nothing_is_audited(
    company_a, admin_a, ledger
):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party)
        before = AuditLog.objects.count()
        with pytest.raises(PartyError, match="saldo"):
            _deactivate(party, admin_a)
        assert Party.objects.get(pk=party.pk).is_active
        assert AuditLog.objects.count() == before


def test_party_with_credit_balance_cannot_be_deactivated(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        _collect(admin_a, ledger, party, "1")  # anticipo: saldo acreedor
        with pytest.raises(PartyError, match="saldo"):
            _deactivate(party, admin_a)


def test_balances_that_offset_between_accounts_do_not_allow_deactivation(
    company_a, admin_a, ledger
):
    """Deudor 100 en 411 y acreedor 100 en 401: neto 0, pero cada cuenta tiene saldo."""
    with company_context(company_a):
        party = make_party(admin_a, is_supplier=True)
        post(
            admin_a,
            [
                line(ledger["411"], debit="100", party=party),
                line(ledger["401"], credit="100", party=party),
            ],
        )
        with pytest.raises(PartyError, match="saldo"):
            _deactivate(party, admin_a)


def test_smallest_balance_blocks_deactivation(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party, "1000000000000001")
        _collect(admin_a, ledger, party, "1000000000000000")
        with pytest.raises(PartyError, match="1"):
            _deactivate(party, admin_a)


def test_settled_party_can_be_deactivated_and_reactivated(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party, "999999999999999")
        _collect(admin_a, ledger, party, "999999999999999")
        assert _deactivate(party, admin_a).is_active is False
        assert party_services.set_party_active(party, is_active=True, user=admin_a).is_active


def test_balance_of_another_party_or_company_does_not_block(
    company_a, company_b, admin_a, admin_b, ledger
):
    ledger_b = make_party_ledger(company_b, admin_b)
    with company_context(company_b):
        foreign = make_party(admin_b, "De B")
        _sale(admin_b, ledger_b, foreign)
    with company_context(company_a):
        party, other = make_party(admin_a, "Libre"), make_party(admin_a, "Deudor")
        _sale(admin_a, ledger, other)
        assert _deactivate(party, admin_a).is_active is False


def test_api_deactivate_with_balance_is_400(api, company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party)
    response = api.post(f"/api/parties/{party.pk}/deactivate/", {}, format="json")
    assert response.status_code == 400
    assert "saldo" in response.data["detail"]


def test_balance_includes_reversals(company_a, admin_a, ledger):
    """Venta revertida: saldo 0, se puede desactivar."""
    with company_context(company_a):
        party = make_party(admin_a)
        sale = _sale(admin_a, ledger, party)
        reverse_entry(sale, date=DAY2, user=admin_a)
        assert _deactivate(party, admin_a).is_active is False


# ===================================================== reversiones con tercero desactivado


def test_reversal_that_would_leave_an_inactive_party_with_balance_is_rejected(
    company_a, admin_a, ledger
):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party)
        payment = _collect(admin_a, ledger, party)
        _deactivate(party, admin_a)
        count = JournalEntry.objects.count()
        with pytest.raises(AccountingError, match="desactivado"):
            reverse_entry(payment, date=DAY3, user=admin_a)
        assert JournalEntry.objects.count() == count


def test_reversal_with_zero_net_effect_on_an_inactive_party_is_accepted(company_a, admin_a, ledger):
    """Un asiento que carga y abona lo mismo al tercero en la misma cuenta: revertirlo no
    le deja saldo."""
    with company_context(company_a):
        party = make_party(admin_a)
        entry = post(
            admin_a,
            [
                line(ledger["411"], debit="100", party=party),
                line(ledger["411"], credit="100", party=party),
                line(ledger["571"], debit="5"),
                line(ledger["701"], credit="5"),
            ],
            date=DAY1,
        )
        _deactivate(party, admin_a)
        reversal = reverse_entry(entry, date=DAY2, user=admin_a)
        assert reversal.lines.filter(party=party).count() == 2


def test_reversal_through_the_api_with_inactive_party_leaving_balance_is_400(
    api, company_a, admin_a, ledger
):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party)
        payment = _collect(admin_a, ledger, party)
        _deactivate(party, admin_a)
    response = api.post(
        f"{BASE}/entries/{payment.pk}/reverse/",
        {"date": DAY3.isoformat(), "document_reference": "CORR-9"},
        format="json",
    )
    assert response.status_code == 400
    assert "desactivado" in response.data["detail"]


# ===================================================== idempotencia


def _body(company, ledger, party_id, amount="100"):
    with company_context(company):
        journal = od_journal().pk
    return {
        "journal": journal,
        "date": DAY1.isoformat(),
        "description": "Venta",
        "document_reference": "FAC-IDEM",
        "lines": [
            {"account": ledger["411"].pk, "debit": amount, "party": party_id},
            {"account": ledger["701"].pk, "credit": amount},
        ],
    }


def test_replay_after_the_party_was_settled_and_deactivated_returns_the_stored_entry(
    api, company_a, admin_a, ledger
):
    with company_context(company_a):
        party = make_party(admin_a)
    headers = {"HTTP_IDEMPOTENCY_KEY": "venta-desactivada"}
    first = api.post(
        f"{BASE}/entries/", _body(company_a, ledger, party.pk), format="json", **headers
    )
    assert first.status_code == 201
    with company_context(company_a):
        _collect(admin_a, ledger, party)
        _deactivate(party, admin_a)
        count = JournalEntry.objects.count()
    replay = api.post(
        f"{BASE}/entries/", _body(company_a, ledger, party.pk), format="json", **headers
    )
    assert replay.status_code == 201
    assert replay["Idempotent-Replayed"] == "true"
    assert json.loads(replay.content)["id"] == first.data["id"]
    fresh = api.post(
        f"{BASE}/entries/",
        _body(company_a, ledger, party.pk),
        format="json",
        HTTP_IDEMPOTENCY_KEY="venta-nueva",
    )
    assert fresh.status_code == 400 and "desactivado" in fresh.data["detail"]
    with company_context(company_a):
        assert JournalEntry.objects.count() == count


def test_failed_post_with_inactive_party_does_not_burn_the_key(api, company_a, admin_a, ledger):
    """El 400 por tercero desactivado no queda guardado: tras reactivarlo, la misma clave
    contabiliza."""
    with company_context(company_a):
        party = make_party(admin_a)
        _deactivate(party, admin_a)
    headers = {"HTTP_IDEMPOTENCY_KEY": "venta-reintento"}
    body = _body(company_a, ledger, party.pk)
    assert api.post(f"{BASE}/entries/", body, format="json", **headers).status_code == 400
    with company_context(company_a):
        party_services.set_party_active(party, is_active=True, user=admin_a)
    retry = api.post(f"{BASE}/entries/", body, format="json", **headers)
    assert retry.status_code == 201, retry.data
    assert retry.get("Idempotent-Replayed") != "true"


# ===================================================== informes: invariantes aleatorias

PARTY_NAMES = ["P0", "P1", "P2"]
ACCOUNTS_WITH_PARTY = ["411", "401"]
FIRST_DAY = datetime.date(2024, 1, 1)
SPAN = 600

movement = st.tuples(
    st.integers(0, SPAN),  # día
    st.sampled_from(ACCOUNTS_WITH_PARTY + ["421"]),  # cuenta de la línea "4"
    st.sampled_from(PARTY_NAMES),
    st.integers(1, 10**13),
    st.booleans(),  # True: la línea 4 va al Debe
    st.sampled_from(["571", "701"]),  # contrapartida
    st.one_of(st.none(), st.integers(0, 60)),  # revertir N días después
)


class _Rollback(Exception):
    pass


@pytest.fixture
def world(company_a, admin_a, ledger):
    with company_context(company_a):
        parties = {name: make_party(admin_a, f"Tercero {name}", code=name) for name in PARTY_NAMES}
    return ledger, parties


def _day(offset):
    return FIRST_DAY + datetime.timedelta(days=offset)


def _post_movements(admin, ledger, parties, data):
    for day, code, pname, amount, to_debit, counter, reverse_after in data:
        party = parties[pname] if code in ACCOUNTS_WITH_PARTY else None
        amount = Decimal(amount)
        first = line(
            ledger[code], **({"debit": amount} if to_debit else {"credit": amount}), party=party
        )
        second = line(ledger[counter], **({"credit": amount} if to_debit else {"debit": amount}))
        entry = post(admin, [first, second], date=_day(day))
        if reverse_after is not None:
            # Storno en otro ejercicio: rechazado; se hace al cierre del del original.
            reverse_in_fiscal_year(entry, date=_day(min(day + reverse_after, SPAN)), user=admin)


def _net(amounts, prefix):
    return getattr(amounts, f"{prefix}_debit") - getattr(amounts, f"{prefix}_credit")


@hsettings(
    max_examples=20,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    data=st.lists(movement, max_size=7),
    period=st.tuples(st.integers(0, SPAN), st.integers(0, SPAN)),
)
def test_party_reports_reconcile_with_the_trial_balance(company_a, admin_a, world, data, period):
    """Para cualquier conjunto de asientos (con reversiones):

    - balance auxiliar con prefijo 4: movimientos del periodo y saldos NETOS (más
      ``without_party``) = balance de comprobación de las cuentas 4;
    - sin compensación entre terceros: las columnas deudora y acreedora del balance
      auxiliar son >= las del balance de comprobación de las cuentas con tercero;
    - el saldo final de cada tercero en su mayor auxiliar = el de su fila del balance;
    - el saldo acumulado del mayor auxiliar es el mismo con páginas de 1 línea que con
      una sola página.
    """
    ledger, parties = world
    date_from, date_to = sorted(_day(d) for d in period)
    with company_context(company_a):
        try:
            with transaction.atomic():
                _post_movements(admin_a, ledger, parties, data)
                _check_reconciliation(admin_a, date_from, date_to, parties)
                raise _Rollback
        except _Rollback:
            pass


def _check_reconciliation(admin, date_from, date_to, parties):
    period = {"date_from": date_from, "date_to": date_to}
    tb = reports.trial_balance(user=admin, include_zero=True, **period)
    four = [r.amounts for r in tb.rows if r.code.startswith("4")]
    with_party = [r.amounts for r in tb.rows if r.code in ACCOUNTS_WITH_PARTY]
    pb = reports.party_balance(
        user=admin, account_code="4", include_zero=True, page_size=500, **period
    )
    combined = [pb.totals, pb.without_party]
    for col in ("period_debit", "period_credit"):
        assert sum(getattr(a, col) for a in combined) == sum(getattr(a, col) for a in four), col
    for prefix in ("opening", "closing"):
        assert sum(_net(a, prefix) for a in combined) == sum(_net(a, prefix) for a in four)
        for side in ("debit", "credit"):
            col = f"{prefix}_{side}"
            assert getattr(pb.totals, col) >= sum(getattr(a, col) for a in with_party), col
    # Totales del balance auxiliar = suma de sus filas (columna a columna).
    for col in COLUMNS:
        assert getattr(pb.totals, col) == sum(getattr(r.totals, col) for r in pb.rows), col

    rows = {r.party.id: r for r in pb.rows}
    for party in parties.values():
        report = reports.party_ledger(user=admin, party_id=party.pk, page_size=500, **period)
        row = rows.get(party.pk)
        expected = _net(row.totals, "closing") if row else D(0)
        assert report.closing_balance == expected
        balances = [ln.balance for ln in report.lines]
        if balances:
            assert balances[-1] == report.closing_balance
        paged = []
        for page in range(1, report.page.count + 1):
            paged += reports.party_ledger(
                user=admin, party_id=party.pk, page=page, page_size=1, **period
            ).lines
        assert [ln.balance for ln in paged] == balances


# ===================================================== informes: casos concretos


def test_one_customer_debit_and_another_credit_are_not_offset(company_a, admin_a, ledger):
    with company_context(company_a):
        debtor, creditor = make_party(admin_a, "Deudor"), make_party(admin_a, "Anticipo")
        _sale(admin_a, ledger, debtor, "100")
        _collect(admin_a, ledger, creditor, "100")
        pb = reports.party_balance(user=admin_a, account_code="411", date_to=DAY3)
        tb = reports.trial_balance(user=admin_a, date_to=DAY3)
    row411 = next(r for r in tb.rows if r.code == "411")
    assert (row411.amounts.closing_debit, row411.amounts.closing_credit) == (0, 0)
    assert (pb.totals.closing_debit, pb.totals.closing_credit) == (D(100), D(100))


def test_party_ledger_filtered_by_an_account_without_party_is_empty(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party)
        report = reports.party_ledger(user=admin_a, party_id=party.pk, account_code="701")
        assert report.page.count == 0 and report.lines == []
        assert report.closing_balance == 0 and report.account.code == "701"


def test_party_ledger_account_prefix_must_be_an_existing_account(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        # Un código inexistente (aunque sea prefijo de otras) da un error claro (400).
        with pytest.raises(reports.ReportError, match="código 41"):
            reports.party_ledger(user=admin_a, party_id=party.pk, account_code="41")


def test_party_balance_without_party_counts_only_lines_without_party(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party, "100")
        post(admin_a, [line(ledger["421"], debit="7"), line(ledger["571"], credit="7")], date=DAY1)
        pb = reports.party_balance(user=admin_a, account_code="4", date_to=DAY3)
        assert pb.without_party.closing_debit == D(7)
        assert pb.totals.closing_debit == D(100)
        assert reports.party_balance(user=admin_a, date_to=DAY3).without_party is None


def test_running_balance_with_several_lines_of_the_party_in_one_entry(company_a, admin_a, ledger):
    with company_context(company_a):
        party = make_party(admin_a)
        post(
            admin_a,
            [
                line(ledger["411"], debit="100", party=party),
                line(ledger["411"], credit="30", party=party),
                line(ledger["411"], debit="5", party=party),
                line(ledger["701"], credit="75"),
            ],
            date=DAY1,
        )
        full = reports.party_ledger(user=admin_a, party_id=party.pk, date_to=DAY3)
        assert [ln.balance for ln in full.lines] == [D(100), D(70), D(75)]
        assert [ln.line_no for ln in full.lines] == [1, 2, 3]
        for page in (1, 2, 3):
            one = reports.party_ledger(
                user=admin_a, party_id=party.pk, date_to=DAY3, page=page, page_size=1
            )
            assert one.lines[0].balance == full.lines[page - 1].balance


def test_party_reports_respect_the_snapshot(company_a, admin_a, ledger, monkeypatch):
    """Un asiento contabilizado justo después de tomar la foto no aparece en ninguna
    consulta de los informes por tercero."""
    with company_context(company_a):
        party = make_party(admin_a)
        _sale(admin_a, ledger, party, "100")
        original = reports._start

        def start_then_post(user):
            ctx = original(user)
            _sale(admin_a, ledger, party, "1", date=DAY2)
            return ctx

        calls = {
            "ledger": lambda: reports.party_ledger(user=admin_a, party_id=party.pk, date_to=DAY3),
            "balance": lambda: reports.party_balance(user=admin_a, account_code="4", date_to=DAY3),
        }
        for name, call in calls.items():
            before = call()
            monkeypatch.setattr(reports, "_start", start_then_post)
            during = call()
            monkeypatch.setattr(reports, "_start", original)
            assert during == before, name
            assert call() != before, name


def test_party_reports_of_another_company_party_or_account_are_404(
    api, company_a, company_b, admin_a, admin_b, ledger
):
    ledger_b = make_party_ledger(company_b, admin_b)
    with company_context(company_b):
        foreign = make_party(admin_b, "De B")
        _sale(admin_b, ledger_b, foreign)
    with company_context(company_a):
        mine = make_party(admin_a)
    url = f"{BASE}/reports/party-ledger/"
    assert api.get(url, {"party": foreign.pk}).status_code == 404
    assert api.get(url, {"party": mine.pk, "account": ledger_b["411"].pk}).status_code == 404
    response = api.get(f"{BASE}/reports/party-balance/", {"include_zero": "true"})
    assert response.status_code == 200
    assert {row["party"]["id"] for row in response.data["results"]} == {mine.pk}


def test_party_reports_are_actually_throttled(api, company_a, admin_a, ledger, monkeypatch):
    from django.core.cache import cache

    monkeypatch.setattr(settings, "ACCOUNTING_REPORT_HEAVY_THROTTLE_RATE", "2/min")
    cache.clear()
    with company_context(company_a):
        party = make_party(admin_a)
    url = f"{BASE}/reports/party-ledger/"
    assert api.get(url, {"party": party.pk}).status_code == 200
    assert api.get(url, {"party": "x"}).status_code == 400  # los errores también cuentan
    assert api.get(url, {"party": party.pk}).status_code == 429
    # Mismo ámbito "report_heavy" para el balance auxiliar.
    assert api.get(f"{BASE}/reports/party-balance/").status_code == 429


def test_party_balance_queries_do_not_grow_with_parties_including_zero(company_a, admin_a, ledger):
    def count():
        with CaptureQueriesContext(connection) as ctx:
            reports.party_balance(user=admin_a, include_zero=True, is_customer=True, page_size=500)
        return len(ctx.captured_queries)

    with company_context(company_a):
        p = make_party(admin_a, "Uno")
        _sale(admin_a, ledger, p)
        few = count()
        for n in range(40):
            other = make_party(admin_a, f"Más {n:02d}")
            if n % 2:
                _sale(admin_a, ledger, other, str(n + 1))
        many = count()
    assert many == few


def test_party_ledger_queries_do_not_grow_with_lines(company_a, admin_a, ledger):
    def count(pid):
        with CaptureQueriesContext(connection) as ctx:
            reports.party_ledger(user=admin_a, party_id=pid, account_code="411", page_size=500)
        return len(ctx.captured_queries)

    with company_context(company_a):
        p = make_party(admin_a, "Uno")
        _sale(admin_a, ledger, p)
        few = count(p.pk)
        for n in range(30):
            _sale(admin_a, ledger, p, str(n + 1))
        reverse_entry(_sale(admin_a, ledger, p, "3"), date=DAY2, user=admin_a)
        assert count(p.pk) == few


@pytest.mark.parametrize(
    "query",
    [
        {"party": "1", "page": "0"},
        {"party": "1", "page_size": "501"},
        {"party": "1", "account": "1", "account_code": "4"},
        {"party": "1", "account_code": "٤"},
        {"party": "1", "account_code": "4%"},
        {"party": "9223372036854775808"},
        {"party": ""},
    ],
)
def test_party_ledger_rejects_edge_parameters(api, ledger, query):
    assert api.get(f"{BASE}/reports/party-ledger/", query).status_code == 400


@pytest.mark.parametrize(
    "query",
    [
        {"account_code": "4_"},
        {"account_code": "%"},
        {"account_code": "1" * 21},
        {"page_size": "0"},
        {"is_customer": "TRUE"},
        {"include_zero": "1"},
    ],
)
def test_party_balance_rejects_edge_parameters(api, ledger, query):
    assert api.get(f"{BASE}/reports/party-balance/", query).status_code == 400


def test_party_balance_page_after_last_is_404(api, company_a, admin_a, ledger):
    with company_context(company_a):
        _sale(admin_a, ledger, make_party(admin_a))
    url = f"{BASE}/reports/party-balance/"
    assert api.get(url, {"date_to": DAY3.isoformat()}).status_code == 200
    assert api.get(url, {"date_to": DAY3.isoformat(), "page": "2"}).status_code == 404
