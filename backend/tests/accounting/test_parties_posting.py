"""Contabilizar con tercero (función 5): tercero obligatorio en las cuentas que lo exigen y
prohibido en las demás; activo y de la empresa; las reversiones copian el tercero (también
desactivado); auditoría y API (entrada, salida sin N+1, idempotencia)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounting.models import JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.models import AuditLog
from apps.core.tenancy import company_context
from apps.parties import services as party_services
from tests.conftest import company_host

from .helpers import DAY, line, od_journal, post, reverse_entry
from .party_data import make_party, make_party_ledger

pytestmark = pytest.mark.django_db

BASE = "/api/accounting"


@pytest.fixture
def ledger(company_a, admin_a):
    return make_party_ledger(company_a, admin_a)


@pytest.fixture
def party(company_a, admin_a, ledger):
    with company_context(company_a):
        return make_party(admin_a, code="CLI1")


def _sale(user, ledger, party, amount="1000"):
    return post(
        user,
        [line(ledger["411"], debit=amount, party=party), line(ledger["701"], credit=amount)],
    )


# --------------------------------------------------------------------------- servicio


def test_posting_with_party_stores_it_on_the_line(company_a, admin_a, ledger, party):
    with company_context(company_a):
        entry = _sale(admin_a, ledger, party)
        lines = list(JournalEntryLine.objects.filter(entry=entry).order_by("line_no"))
        assert [ln.party_id for ln in lines] == [party.pk, None]


def test_line_on_required_account_without_party_is_rejected(company_a, admin_a, ledger):
    with (
        company_context(company_a),
        pytest.raises(AccountingError, match="Línea 1: la cuenta 411 exige un tercero"),
    ):
        post(admin_a, [line(ledger["411"], debit="10"), line(ledger["701"], credit="10")])


def test_party_on_a_non_required_account_is_rejected(company_a, admin_a, ledger, party):
    with (
        company_context(company_a),
        pytest.raises(AccountingError, match="Línea 2: la cuenta 701 no admite tercero"),
    ):
        post(
            admin_a,
            [
                line(ledger["411"], debit="10", party=party),
                line(ledger["701"], credit="10", party=party),
            ],
        )


def test_inactive_party_is_rejected(company_a, admin_a, ledger, party):
    with company_context(company_a):
        party_services.set_party_active(party, is_active=False, user=admin_a)
        with pytest.raises(AccountingError, match="desactivado"):
            _sale(admin_a, ledger, party)


def test_stale_party_object_is_reread_after_locking(company_a, admin_a, ledger, party):
    """El servicio relee el tercero tras bloquearlo: un objeto en memoria "activo" no
    sirve si en la base ya está desactivado."""
    with company_context(company_a):
        stale = type(party).objects.get(pk=party.pk)
        party_services.set_party_active(party, is_active=False, user=admin_a)
        assert stale.is_active
        with pytest.raises(AccountingError, match="desactivado"):
            _sale(admin_a, ledger, stale)


def test_party_of_another_company_is_rejected(company_a, company_b, admin_a, admin_b, ledger):
    with company_context(company_b):
        foreign = make_party(admin_b, "Cliente de B")
    with company_context(company_a):
        with pytest.raises(AccountingError, match="no existe en esta empresa"):
            _sale(admin_a, ledger, foreign)
        assert not JournalEntryLine.objects.exists()


def _net_zero(user, ledger, party):
    """Asiento sin efecto neto en el tercero (411 al Debe y al Haber, mismo tercero): su
    reversión deja a cero a un tercero desactivado."""
    return post(
        user,
        [
            line(ledger["411"], debit="1000", party=party),
            line(ledger["411"], credit="1000", party=party),
        ],
    )


def _collection(user, ledger, party, amount="1000"):
    return post(
        user,
        [line(ledger["571"], debit=amount), line(ledger["411"], credit=amount, party=party)],
    )


def test_reversal_mirrors_party_even_if_deactivated(company_a, admin_a, ledger, party):
    with company_context(company_a):
        entry = _net_zero(admin_a, ledger, party)
        party_services.set_party_active(party, is_active=False, user=admin_a)
        reversal = reverse_entry(entry, date=DAY, user=admin_a)
        lines = list(JournalEntryLine.objects.filter(entry=reversal).order_by("line_no"))
        # Storno (0021): misma columna, importes en negativo.
        assert [(ln.party_id, ln.debit, ln.credit) for ln in lines] == [
            (party.pk, -1000, 0),
            (party.pk, 0, -1000),
        ]


def test_reversal_cannot_leave_balance_on_a_deactivated_party(company_a, admin_a, ledger, party):
    """D-062: un tercero desactivado tiene saldo cero en todas las cuentas; una reversión
    que lo dejaría con saldo se rechaza hasta reactivarlo."""
    with company_context(company_a):
        _sale(admin_a, ledger, party)
        collection = _collection(admin_a, ledger, party)
        party_services.set_party_active(party, is_active=False, user=admin_a)
        count = JournalEntryLine.objects.count()
        with pytest.raises(
            AccountingError,
            match="dejaría al tercero CLI1 Cliente Uno SA, desactivado, con saldo 1000 en "
            "la cuenta 411; reactívalo antes",
        ):
            reverse_entry(collection, date=DAY, user=admin_a)
        assert JournalEntryLine.objects.count() == count
        party_services.set_party_active(party, is_active=True, user=admin_a)
        reverse_entry(collection, date=DAY, user=admin_a)


def test_audit_records_party_per_line(company_a, admin_a, ledger, party):
    with company_context(company_a):
        entry = _sale(admin_a, ledger, party)
        log = AuditLog.objects.get(object_type="accounting.JournalEntry", object_id=str(entry.pk))
        assert log.changes["lines"][0]["party"] == {
            "id": party.pk,
            "code": "CLI1",
            "name": "Cliente Uno SA",
        }
        assert log.changes["lines"][1]["party"] is None
        reversal = reverse_entry(entry, date=DAY, user=admin_a)
        log = AuditLog.objects.get(
            object_type="accounting.JournalEntry", object_id=str(reversal.pk)
        )
        assert log.changes["lines"][0]["party"]["id"] == party.pk


def test_several_parties_in_one_entry(company_a, admin_a, ledger):
    with company_context(company_a):
        p1 = make_party(admin_a, "Uno")
        p2 = make_party(admin_a, "Dos")
        entry = post(
            admin_a,
            [
                line(ledger["411"], debit="300", party=p2),
                line(ledger["411"], debit="200", party=p1),
                line(ledger["701"], credit="500"),
            ],
        )
        assert list(entry.lines.order_by("line_no").values_list("party_id", flat=True)) == [
            p2.pk,
            p1.pk,
            None,
        ]


# --------------------------------------------------------------------------- API


@pytest.fixture
def api(client_for, admin_a, company_a):
    client = client_for(admin_a)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company_a),
    )
    return client


def _body(company, ledger, party_id, **line_extra):
    with company_context(company):
        journal = od_journal().pk
    return {
        "journal": journal,
        "date": DAY.isoformat(),
        "description": "Venta",
        "document_reference": "FAC-1",
        "lines": [
            {"account": ledger["411"].pk, "debit": "1000", "party": party_id, **line_extra},
            {"account": ledger["701"].pk, "credit": "1000"},
        ],
    }


def test_api_posts_with_party_and_shows_it(api, company_a, ledger, party):
    response = api.post(f"{BASE}/entries/", _body(company_a, ledger, party.pk), format="json")
    assert response.status_code == 201, response.data
    first, second = response.data["lines"]
    assert (first["party"], first["party_code"], first["party_name"]) == (
        party.pk,
        "CLI1",
        "Cliente Uno SA",
    )
    assert (second["party"], second["party_code"], second["party_name"]) == (None, None, None)


@pytest.mark.parametrize("bad", [0, -1, 1.5, True, [1], "x", 2**63])
def test_api_rejects_malformed_party(api, company_a, ledger, bad):
    body = _body(company_a, ledger, bad)
    assert api.post(f"{BASE}/entries/", body, format="json").status_code == 400


def test_api_unknown_or_foreign_party_is_400_with_same_message(
    api, company_a, company_b, admin_b, ledger
):
    with company_context(company_b):
        foreign = make_party(admin_b, "Cliente de B")
    r1 = api.post(f"{BASE}/entries/", _body(company_a, ledger, foreign.pk), format="json")
    r2 = api.post(f"{BASE}/entries/", _body(company_a, ledger, 10**12), format="json")
    assert r1.status_code == r2.status_code == 400
    assert r1.data == r2.data
    assert r1.data["lines"][0]["party"] == ["El tercero no existe."]


def test_api_missing_party_on_required_account_is_400(api, company_a, ledger):
    response = api.post(f"{BASE}/entries/", _body(company_a, ledger, None), format="json")
    assert response.status_code == 400
    assert "exige un tercero" in response.data["detail"]


def test_api_idempotency_fingerprint_includes_party(api, company_a, admin_a, ledger, party):
    with company_context(company_a):
        other = make_party(admin_a, "Otro cliente")
    headers = {"HTTP_IDEMPOTENCY_KEY": "venta-1"}
    first = api.post(
        f"{BASE}/entries/", _body(company_a, ledger, party.pk), format="json", **headers
    )
    assert first.status_code == 201
    replay = api.post(
        f"{BASE}/entries/", _body(company_a, ledger, party.pk), format="json", **headers
    )
    assert replay.status_code == 201 and replay["Idempotent-Replayed"] == "true"
    changed = api.post(
        f"{BASE}/entries/", _body(company_a, ledger, other.pk), format="json", **headers
    )
    assert changed.status_code == 422


def test_api_entry_detail_and_list_without_n_plus_1(api, company_a, admin_a, ledger):
    def count(url):
        with CaptureQueriesContext(connection) as ctx:
            assert api.get(url).status_code == 200
        return len(ctx.captured_queries)

    with company_context(company_a):
        parties = [make_party(admin_a, f"Cliente {n}") for n in range(5)]
        small = _sale(admin_a, ledger, parties[0])
        big = post(
            admin_a,
            [line(ledger["411"], debit="100", party=p) for p in parties]
            + [line(ledger["701"], credit="500")],
        )
    assert count(f"{BASE}/entries/{small.pk}/") == count(f"{BASE}/entries/{big.pk}/")


def test_api_reverse_copies_party(api, company_a, admin_a, ledger, party):
    body = _body(company_a, ledger, party.pk)
    body["lines"][1] = {"account": ledger["411"].pk, "credit": "1000", "party": party.pk}
    created = api.post(f"{BASE}/entries/", body, format="json")
    assert created.status_code == 201, created.data
    with company_context(company_a):
        party_services.set_party_active(party, is_active=False, user=admin_a)
    response = api.post(
        f"{BASE}/entries/{created.data['id']}/reverse/",
        {"date": DAY.isoformat(), "document_reference": "CORR-1"},
        format="json",
    )
    assert response.status_code == 201, response.data
    assert response.data["lines"][0]["party"] == party.pk
