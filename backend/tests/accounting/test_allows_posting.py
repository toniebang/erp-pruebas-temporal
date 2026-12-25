"""Cuentas solo de agrupación (``Account.allows_posting``, decisión del usuario).

Reglas:
- Una cuenta con ``allows_posting=False`` no admite líneas de asiento: servicio y base
  (``accounting_line_guard``, migración 0013).
- Las cuentas creadas a mano admiten movimientos por defecto; el administrador puede
  crear una de agrupación con ``allows_posting=False`` (el contador no).
- Cambiar el indicador: solo admin; hacia False solo sin movimientos y hacia True solo
  sin subcuentas (también la base: ``accounting_account_guard``).
- Subcuentas: una cuenta de agrupación no tiene movimientos y siempre admite subcuentas.
- Reversiones: las cuentas de un asiento tienen movimientos y no pueden pasar a False,
  así que una reversión nunca se encuentra una cuenta de agrupación.
"""

import threading
import uuid

import pytest
from django.db import connection

from apps.accounting import services
from apps.accounting.models import Account
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Company, Membership, Role, User
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    db_accepts,
    db_rejects,
    od_journal,
    raw_entry,
    raw_line,
    reverse_entry,
    simple_entry,
    sql,
)
from .test_concurrency import TIMEOUT, _in_thread, _join, _sessions_waiting_on_lock, _wait_until

BASE = "/api/accounting/accounts"


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


@pytest.fixture
def grouping(company_a, ledger_a, admin_a):
    """Cuenta 6 de agrupación (padre de 601) y cuenta 53 de agrupación sin hijas."""
    with company_context(company_a):
        six = services.create_account(code="6", name="Gastos", user=admin_a, allows_posting=False)
        bank = services.create_account(
            code="53", name="Establecimientos financieros", user=admin_a, allows_posting=False
        )
    return {"6": six, "53": bank}


# --------------------------------------------------------------------- servicio


@pytest.mark.django_db
def test_accounts_allow_posting_by_default(company_a, ledger_a):
    with company_context(company_a):
        assert all(Account.objects.values_list("allows_posting", flat=True))


@pytest.mark.django_db
def test_posting_to_a_grouping_account_is_rejected(company_a, ledger_a, admin_a, grouping):
    with company_context(company_a), pytest.raises(AccountingError, match="solo de agrupación"):
        simple_entry(admin_a, grouping["53"], ledger_a["571"])


@pytest.mark.django_db
def test_subaccount_of_a_grouping_account_accepts_postings(company_a, ledger_a, admin_a, grouping):
    with company_context(company_a):
        sub = services.create_account(code="531", name="Financiera local", user=admin_a)
        assert sub.parent_id == grouping["53"].pk
        assert sub.allows_posting is True
        entry = simple_entry(admin_a, sub, ledger_a["571"])
        assert entry.line_count == 2


@pytest.mark.django_db
def test_creation_audit_records_the_flag(company_a, admin_a, grouping):
    with company_context(company_a):
        log = AuditLog.objects.get(
            object_type="accounting.Account", object_id=str(grouping["53"].pk)
        )
    assert log.changes["allows_posting"] is False


@pytest.mark.django_db
def test_admin_can_mark_an_account_without_movements_as_grouping(company_a, ledger_a, admin_a):
    with company_context(company_a):
        account = services.set_account_allows_posting(
            ledger_a["521"], allows_posting=False, user=admin_a
        )
        assert account.allows_posting is False
        log = AuditLog.objects.filter(
            object_type="accounting.Account", object_id=str(account.pk), action=AuditAction.UPDATE
        ).get()
        assert log.changes == {"allows_posting": [True, False]}
        # Sin cambios: no audita otra vez.
        services.set_account_allows_posting(account, allows_posting=False, user=admin_a)
        assert AuditLog.objects.filter(object_id=str(account.pk), action="update").count() == 1


@pytest.mark.django_db
def test_account_with_movements_cannot_become_grouping(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        with pytest.raises(AccountingError, match="tiene movimientos"):
            services.set_account_allows_posting(ledger_a["601"], allows_posting=False, user=admin_a)
        ledger_a["601"].refresh_from_db()
        assert ledger_a["601"].allows_posting is True


@pytest.mark.django_db
def test_grouping_account_without_children_can_go_back_to_posting(
    company_a, ledger_a, admin_a, grouping
):
    with company_context(company_a):
        account = services.set_account_allows_posting(
            grouping["53"], allows_posting=True, user=admin_a
        )
        assert account.allows_posting is True
        simple_entry(admin_a, account, ledger_a["571"])


@pytest.mark.django_db
def test_reversal_of_an_old_entry_is_not_affected(company_a, ledger_a, admin_a):
    """Las cuentas de un asiento no pueden pasar a ser de agrupación: la reversión
    siempre las encuentra admitiendo movimientos."""
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        with pytest.raises(AccountingError):
            services.set_account_allows_posting(ledger_a["571"], allows_posting=False, user=admin_a)
        reversal = reverse_entry(entry, date=DAY, user=admin_a)
        assert reversal.reversal_of_id == entry.pk


@pytest.mark.django_db
@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_only_admin_changes_the_flag(company_a, ledger_a, user_with_role, role):
    user = user_with_role(role)
    with company_context(company_a):
        for value in (False, True):
            with pytest.raises(NotAuthorizedError):
                services.set_account_allows_posting(
                    ledger_a["521"], allows_posting=value, user=user
                )


@pytest.mark.django_db
def test_accountant_cannot_create_a_grouping_account(company_a, user_with_role):
    """Decisión del usuario: crear una cuenta de agrupación es solo del administrador
    (más casos en test_account_hierarchy.py)."""
    accountant = user_with_role(Role.ACCOUNTANT)
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        services.create_account(code="7", name="Ingresos", user=accountant, allows_posting=False)


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["false", 0, None])
def test_flag_must_be_a_boolean(company_a, ledger_a, admin_a, value):
    with company_context(company_a):
        with pytest.raises(AccountingError):
            services.set_account_allows_posting(ledger_a["521"], allows_posting=value, user=admin_a)
        with pytest.raises(AccountingError):
            services.create_account(code="9", name="X", user=admin_a, allows_posting=value)


# --------------------------------------------------------------------- base de datos


@pytest.mark.django_db
def test_database_rejects_lines_on_grouping_accounts(company_a, ledger_a, admin_a, grouping):
    with company_context(company_a):

        def insert(account):
            def run():
                entry_id = raw_entry(company_a.pk, admin_a.pk)
                raw_line(company_a.pk, entry_id, 1, account.pk, debit="10")
                raw_line(company_a.pk, entry_id, 2, ledger_a["571"].pk, credit="10")

            return run

        assert db_rejects(insert(grouping["53"])) == CHECK_VIOLATION
        db_accepts(insert(ledger_a["521"]))  # control positivo


@pytest.mark.django_db
def test_database_rejects_marking_an_account_with_movements_as_grouping(
    company_a, ledger_a, admin_a
):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        state = db_rejects(
            lambda: sql(
                "UPDATE accounting_account SET allows_posting = false WHERE id = %s",
                [ledger_a["601"].pk],
            )
        )
        assert state == CHECK_VIOLATION
        db_accepts(
            lambda: sql(
                "UPDATE accounting_account SET allows_posting = false WHERE id = %s",
                [ledger_a["521"].pk],
            )
        )


@pytest.mark.django_db
def test_database_default_allows_posting(company_a):
    with company_context(company_a):
        row = sql(
            "INSERT INTO accounting_account (company_id, code, name, is_active, created_at) "
            "VALUES (%s, '8', 'SQL directo', true, now()) RETURNING allows_posting",
            [company_a.pk],
        )
    assert row == [(True,)]


# --------------------------------------------------------------------- API


@pytest.mark.django_db
def test_api_exposes_the_flag_and_accepts_entries(
    company_a, ledger_a, admin_a, grouping, client_for
):
    rows = {
        r["code"]: r
        for r in _client(client_for, admin_a, company_a).get(f"{BASE}/").json()["results"]
    }
    assert rows["53"]["allows_posting"] is False
    assert rows["53"]["accepts_entries"] is False
    assert rows["521"]["allows_posting"] is True
    assert rows["521"]["accepts_entries"] is True


@pytest.mark.django_db
def test_api_create_grouping_account(company_a, admin_a, client_for):
    client = _client(client_for, admin_a, company_a)
    response = client.post(
        f"{BASE}/", {"code": "4", "name": "Terceros", "allows_posting": False}, format="json"
    )
    assert response.status_code == 201
    assert response.json()["allows_posting"] is False
    default = client.post(f"{BASE}/", {"code": "41", "name": "Clientes"}, format="json")
    assert default.json()["allows_posting"] is True


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["false", 0, "no", None])
def test_api_create_rejects_non_boolean_flag(company_a, admin_a, client_for, value):
    response = _client(client_for, admin_a, company_a).post(
        f"{BASE}/", {"code": "4", "name": "Terceros", "allows_posting": value}, format="json"
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_api_admin_toggles_the_flag(company_a, ledger_a, admin_a, client_for):
    client = _client(client_for, admin_a, company_a)
    url = f"{BASE}/{ledger_a['521'].pk}"
    off = client.post(f"{url}/disallow-posting/", format="json")
    assert off.status_code == 200
    assert off.json()["allows_posting"] is False
    assert off.json()["accepts_entries"] is False
    on = client.post(f"{url}/allow-posting/", format="json")
    assert on.status_code == 200
    assert on.json()["allows_posting"] is True


@pytest.mark.django_db
def test_api_disallow_with_movements_is_400(company_a, ledger_a, admin_a, client_for):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    response = _client(client_for, admin_a, company_a).post(
        f"{BASE}/{ledger_a['601'].pk}/disallow-posting/", format="json"
    )
    assert response.status_code == 400
    assert "tiene movimientos" in response.json()["detail"]


@pytest.mark.django_db
@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
@pytest.mark.parametrize("action", ["allow-posting", "disallow-posting"])
def test_api_non_admin_cannot_toggle(company_a, ledger_a, user_with_role, client_for, role, action):
    response = _client(client_for, user_with_role(role), company_a).post(
        f"{BASE}/{ledger_a['521'].pk}/{action}/", format="json"
    )
    assert response.status_code == 403
    with company_context(company_a):
        assert Account.objects.get(pk=ledger_a["521"].pk).allows_posting is True


@pytest.mark.django_db
def test_api_cannot_toggle_an_account_of_another_company(company_a, ledger_b, admin_a, client_for):
    response = _client(client_for, admin_a, company_a).post(
        f"{BASE}/{ledger_b['521'].pk}/disallow-posting/", format="json"
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_api_toggle_is_throttled(company_a, ledger_a, admin_a, client_for, settings):
    from django.core.cache import cache

    settings.ACCOUNTING_WRITE_THROTTLE_RATE = "1/min"
    cache.clear()
    client = _client(client_for, admin_a, company_a)
    url = f"{BASE}/{ledger_a['521'].pk}"
    assert client.post(f"{url}/disallow-posting/", format="json").status_code == 200
    assert client.post(f"{url}/allow-posting/", format="json").status_code == 429


@pytest.mark.django_db
def test_api_posting_to_grouping_account_is_400(company_a, ledger_a, admin_a, grouping, client_for):
    with company_context(company_a):
        od = od_journal()
    response = _client(client_for, admin_a, company_a).post(
        "/api/accounting/entries/",
        {
            "journal": od.pk,
            "document_reference": "FAC-1",
            "date": "2026-03-02",
            "description": "Compra",
            "lines": [
                {"account": grouping["53"].pk, "debit": "500"},
                {"account": ledger_a["571"].pk, "credit": "500"},
            ],
        },
        format="json",
    )
    assert response.status_code == 400
    assert "solo de agrupación" in response.json()["detail"]


# --------------------------------------------------------------------- concurrencia


@pytest.mark.django_db
def test_module_runs_against_the_test_database():
    assert connection.settings_dict["NAME"].startswith("test_")


def test_disallow_waits_for_a_posting_in_progress_and_is_rejected(django_db_blocker):
    """Desmarcar espera al asiento en curso (FOR UPDATE frente a FOR SHARE) y, con su
    línea ya confirmada, lo rechaza: nunca queda una cuenta de agrupación con movimientos."""
    with django_db_blocker.unblock():
        tag = uuid.uuid4().hex[:10]
        company = Company.all_objects.create(name=f"Agrupación {tag}")
        user = User.objects.create_user(f"agrupacion-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            bank = services.create_account(code="521", name="Banco", user=user)
            cash = services.create_account(code="571", name="Caja", user=user)
        posted, release = threading.Event(), threading.Event()

        def post():
            with company_context(company):
                simple_entry(user, bank, cash)
                posted.set()
                assert release.wait(TIMEOUT)

        def disallow():
            with company_context(company):
                return services.set_account_allows_posting(bank, allows_posting=False, user=user)

        t1, r1 = _in_thread(post)
        try:
            assert posted.wait(TIMEOUT)
            t2, r2 = _in_thread(disallow)
            assert _wait_until(lambda: _sessions_waiting_on_lock() >= 1)
            assert t2.is_alive()
        finally:
            release.set()
        _join(t1, t2)
        assert "error" not in r1, r1
        assert isinstance(r2.get("error"), AccountingError), r2
        with company_context(company):
            assert Account.objects.get(pk=bank.pk).allows_posting is True
