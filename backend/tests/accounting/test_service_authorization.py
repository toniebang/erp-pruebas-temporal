"""Los servicios comprueban membresía y rol en la empresa activa (defensa en profundidad:
no dependen de que la API lo haya hecho). Y el límite de 500 líneas por asiento."""

import pytest

from apps.accounting import services
from apps.accounting.models import MAX_ENTRY_LINES, Account, JournalEntry
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditLog, Currency, Membership, Role
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    db_rejects,
    line,
    post,
    raw_entry,
    reverse_entry,
    simple_entry,
)

pytestmark = pytest.mark.django_db


def _operations(ledger, entry):
    return {
        "create_account": lambda u: services.create_account(code="8", name="Otros", user=u),
        "rename_account": lambda u: services.rename_account(ledger["521"], name="Banco", user=u),
        "rename_account_with_movements": lambda u: services.rename_account(
            ledger["601"], name="Compras", user=u
        ),
        "set_account_active": lambda u: services.set_account_active(
            ledger["521"], is_active=False, user=u
        ),
        "create_entry": lambda u: simple_entry(u, ledger["601"], ledger["571"]),
        "reverse_entry": lambda u: reverse_entry(entry, date=DAY, user=u),
        "change_base_currency": lambda u: services.change_base_currency(
            currency=Currency.EUR, user=u
        ),
    }


ALLOWED = {
    Role.ADMIN: {
        "create_account",
        "rename_account",
        "rename_account_with_movements",
        "set_account_active",
        "create_entry",
        "reverse_entry",
        "change_base_currency",
    },
    Role.ACCOUNTANT: {"create_account", "rename_account", "create_entry", "reverse_entry"},
    Role.VIEWER: set(),
}


@pytest.fixture
def scene(company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
    return entry


def _footprint():
    return (
        Account.objects.count(),
        Account.objects.filter(is_active=False).count(),
        JournalEntry.objects.count(),
        AuditLog.objects.count(),
    )


@pytest.mark.parametrize("operation", sorted(ALLOWED[Role.ADMIN]))
@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_service_enforces_role(company_a, ledger_a, scene, user_with_role, role, operation):
    user = user_with_role(role)
    with company_context(company_a):
        op = _operations(ledger_a, scene)[operation]
        if operation in ALLOWED[role]:
            op(user)
        else:
            before = _footprint()
            with pytest.raises(NotAuthorizedError, match="Tu rol no permite|Solo un administrador"):
                op(user)
            assert _footprint() == before


@pytest.mark.parametrize("operation", sorted(ALLOWED[Role.ADMIN]))
def test_admin_may_run_every_service(company_a, ledger_a, admin_a, operation):
    # Sin asientos previos: change_base_currency exige una empresa sin asientos.
    with company_context(company_a):
        entry = None
        if operation == "reverse_entry":
            entry = simple_entry(admin_a, ledger_a["601"], ledger_a["571"])
        _operations(ledger_a, entry)[operation](admin_a)


@pytest.mark.parametrize("operation", sorted(ALLOWED[Role.ADMIN]))
@pytest.mark.parametrize("who", ["none", "no_membership", "other_company", "inactive"])
def test_service_requires_active_membership(
    company_a, ledger_a, scene, make_user, admin_b, admin_a, who, operation
):
    if who == "none":
        user = None
    elif who == "no_membership":
        user = make_user("sin.membresia@example.com")
    elif who == "other_company":
        user = admin_b  # admin, pero de otra empresa
    else:
        user = admin_a
        Membership.objects.filter(user=admin_a).update(is_active=False)
    with company_context(company_a):
        before = _footprint()
        with pytest.raises(NotAuthorizedError):
            _operations(ledger_a, scene)[operation](user)
        assert _footprint() == before


def test_inactive_company_is_rejected_by_services(company_a, ledger_a, admin_a):
    with company_context(company_a):
        company_a.is_active = False
        company_a.save(update_fields=["is_active"])
        with pytest.raises(NotAuthorizedError):
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"])


def test_inactive_user_is_rejected_by_services(company_a, ledger_a, admin_a):
    admin_a.is_active = False
    admin_a.save(update_fields=["is_active"])
    with company_context(company_a), pytest.raises(NotAuthorizedError):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"])


# --------------------------------------------------------------------------- 500 líneas


def _lines(ledger, n):
    lines = [line(ledger["601"], debit="1") for _ in range(n - 1)]
    lines.append(line(ledger["571"], credit=str(n - 1)))
    return lines


@pytest.mark.slow
def test_entry_of_500_lines_is_accepted_and_reversed(company_a, ledger_a, admin_a):
    with company_context(company_a):
        entry = post(admin_a, _lines(ledger_a, MAX_ENTRY_LINES))
        assert entry.line_count == MAX_ENTRY_LINES
        reversal = reverse_entry(entry, date=DAY, user=admin_a)
        assert reversal.line_count == MAX_ENTRY_LINES
        assert reversal.lines.count() == MAX_ENTRY_LINES


def test_service_rejects_more_than_500_lines(company_a, ledger_a, admin_a):
    with (
        company_context(company_a),
        pytest.raises(AccountingError, match="como máximo 500 líneas"),
    ):
        post(admin_a, _lines(ledger_a, MAX_ENTRY_LINES + 1))
    with company_context(company_a):
        assert JournalEntry.objects.count() == 0


def test_database_rejects_line_count_over_500(company_a, admin_a):
    with company_context(company_a):
        sqlstate = db_rejects(
            lambda: raw_entry(company_a.pk, admin_a.pk, line_count=MAX_ENTRY_LINES + 1)
        )
    assert sqlstate == CHECK_VIOLATION


# ------------------------------------------------------------------ desactivar con saldo


def test_service_rejects_deactivating_account_with_balance(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="250")
        with pytest.raises(AccountingError, match=r"tiene saldo \(250\)"):
            services.set_account_active(ledger_a["601"], is_active=False, user=admin_a)
        with pytest.raises(AccountingError, match=r"tiene saldo \(-250\)"):
            services.set_account_active(ledger_a["571"], is_active=False, user=admin_a)
        assert Account.objects.filter(is_active=False).count() == 0


def test_service_deactivates_account_whose_movements_net_to_zero(company_a, ledger_a, admin_a):
    with company_context(company_a):
        simple_entry(admin_a, ledger_a["601"], ledger_a["571"], amount="250")
        simple_entry(admin_a, ledger_a["571"], ledger_a["601"], amount="250")
        account = services.set_account_active(ledger_a["601"], is_active=False, user=admin_a)
        assert account.is_active is False


# --------------------------------------------------- subcuentas en una sola consulta


def _queries_to_post(admin, ledger, n):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as ctx:
        post(admin, _lines(ledger, n))
    return len(ctx.captured_queries)


def test_posting_query_count_does_not_grow_with_lines(company_a, ledger_a, admin_a):
    with company_context(company_a):
        assert _queries_to_post(admin_a, ledger_a, 2) == _queries_to_post(admin_a, ledger_a, 40)


def test_service_still_rejects_account_with_subaccounts(company_a, ledger_a, admin_a):
    with company_context(company_a):
        services.create_account(code="5711", name="Caja central", user=admin_a)
        with pytest.raises(AccountingError, match="Línea 2: la cuenta 571 tiene subcuentas"):
            simple_entry(admin_a, ledger_a["601"], ledger_a["571"])


def test_balance_message_uses_base_currency_decimals(company_eur, ledger_eur, admin_a):
    with company_context(company_eur):
        simple_entry(admin_a, ledger_eur["601"], ledger_eur["571"], amount="12.50")
        with pytest.raises(AccountingError, match=r"tiene saldo \(12.50\)"):
            services.set_account_active(ledger_eur["601"], is_active=False, user=admin_a)


def test_reversal_balance_message_uses_base_currency_decimals(company_eur, ledger_eur, admin_a):
    with company_context(company_eur):
        first = simple_entry(admin_a, ledger_eur["521"], ledger_eur["571"], amount="7.25")
        simple_entry(admin_a, ledger_eur["571"], ledger_eur["521"], amount="7.25")
        services.set_account_active(ledger_eur["521"], is_active=False, user=admin_a)
        with pytest.raises(AccountingError, match=r"cuenta 521 desactivada con saldo -7.25;"):
            reverse_entry(first, date=DAY, user=admin_a)
