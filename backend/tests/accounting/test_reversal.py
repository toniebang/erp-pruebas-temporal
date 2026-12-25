"""Reversión de asientos: la única forma de corregir un asiento (regla 3)."""

import datetime
from collections import defaultdict

import pytest
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Sum

from apps.accounting import services
from apps.accounting.models import JournalEntry, JournalEntryLine, Sequence
from apps.accounting.services import AccountingError
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context

from .helpers import (
    CHECK_VIOLATION,
    DAY,
    DOCUMENT,
    UNIQUE_VIOLATION,
    D,
    db_accepts,
    db_rejects,
    line,
    malabo_today,
    od_journal,
    post,
    raw_account,
    raw_entry,
    raw_line,
    reverse_entry,
    sql,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def original(company_a, ledger_a, admin_a):
    """Compra de 15,24 EUR (10 000 XAF) pagada en parte por caja y en parte por banco."""
    with company_context(company_a):
        yield post(
            admin_a,
            [
                line(
                    ledger_a["601"],
                    debit="10000",
                    description="Mercaderías",
                    currency="EUR",
                    amount_currency=D("15.24"),
                    exchange_rate=D("655.957"),
                ),
                line(ledger_a["571"], credit="4000"),
                line(ledger_a["521"], credit="6000"),
            ],
            description="Compra",
        )


def _net_by_account():
    net = defaultdict(lambda: D("0"))
    for ln in JournalEntryLine.objects.select_related("account"):
        net[ln.account.code] += ln.debit - ln.credit
    return dict(net)


def test_reversal_is_a_storno_line_by_line(original, admin_a):
    """Storno (migración 0021): mismas líneas y columnas, importes en negativo."""
    reversal = reverse_entry(original, date=DAY, user=admin_a)
    orig_lines = list(original.lines.order_by("line_no"))
    rev_lines = list(reversal.lines.order_by("line_no"))
    assert len(rev_lines) == len(orig_lines)
    for o, r in zip(orig_lines, rev_lines, strict=True):
        assert r.line_no == o.line_no
        assert r.account_id == o.account_id
        assert (r.debit, r.credit) == (-o.debit, -o.credit)
        assert (r.currency, r.amount_currency, r.exchange_rate) == (
            o.currency,
            None if o.amount_currency is None else -o.amount_currency,
            o.exchange_rate,
        )
        assert r.description == o.description
        assert r.is_storno


def test_reversal_links_to_original_and_gets_next_number(original, admin_a):
    reversal = reverse_entry(original, date=DAY, user=admin_a)
    assert reversal.reversal_of_id == original.pk
    assert reversal.number == "OD-2026-000002"
    assert reversal.description == "Reversión del asiento OD-2026-000001"


def test_reversal_accepts_custom_description(original, admin_a):
    reversal = reverse_entry(original, date=DAY, user=admin_a, description=" Error ")
    assert reversal.description == "Error"


def test_reversal_leaves_net_balance_zero_for_every_account(original, admin_a):
    assert _net_by_account() == {"601": D("10000"), "571": D("-4000"), "521": D("-6000")}
    reverse_entry(original, date=DAY, user=admin_a)
    assert set(_net_by_account().values()) == {D("0")}


def test_entry_cannot_be_reversed_twice(original, admin_a):
    reverse_entry(original, date=DAY, user=admin_a)
    with pytest.raises(AccountingError):
        reverse_entry(original, date=DAY, user=admin_a)
    assert JournalEntry.objects.count() == 2


def test_reversal_cannot_itself_be_reversed(original, admin_a):
    reversal = reverse_entry(original, date=DAY, user=admin_a)
    with pytest.raises(AccountingError):
        reverse_entry(reversal, date=DAY, user=admin_a)
    assert JournalEntry.objects.count() == 2


def test_reversal_dated_before_original_is_rejected(original, admin_a):
    with pytest.raises(AccountingError):
        reverse_entry(original, date=DAY - datetime.timedelta(days=1), user=admin_a)
    assert JournalEntry.objects.count() == 1


@pytest.mark.no_fiscal_years
def test_reversal_in_a_later_year_is_numbered_in_that_year(company_a, ledger_a, admin_a):
    """Storno en otro año natural pero en el mismo ejercicio (de 18 meses): número
    visible en la serie del año de su fecha; registro en la serie del ejercicio."""
    with company_context(company_a):
        services.create_fiscal_year(
            start_date=datetime.date(2025, 7, 1),
            end_date=datetime.date(2026, 12, 31),
            user=admin_a,
        )
        december = post(
            admin_a,
            [line(ledger_a["601"], debit="500"), line(ledger_a["571"], credit="500")],
            date=datetime.date(2025, 12, 20),
        )
        reversal = reverse_entry(december, date=datetime.date(2026, 1, 15), user=admin_a)
    assert december.number == "OD-2025-000001"
    assert reversal.number == "OD-2026-000001"
    assert reversal.fiscal_year_id == december.fiscal_year_id
    assert (december.registration_number, reversal.registration_number) == (1, 2)


def test_reversal_in_a_later_fiscal_year_is_rejected_without_using_numbers(
    company_a, ledger_a, admin_a
):
    """Ejercicios naturales: el storno del 15-01 de un asiento de diciembre cruza de
    ejercicio y se rechaza (other_fiscal_year) sin abrir ninguna serie."""
    with company_context(company_a):
        december = post(
            admin_a,
            [line(ledger_a["601"], debit="500"), line(ledger_a["571"], credit="500")],
            date=datetime.date(2025, 12, 20),
        )
        keys_before = set(Sequence.objects.values_list("key", "last_value"))
        with pytest.raises(AccountingError) as excinfo:
            reverse_entry(december, date=datetime.date(2026, 1, 15), user=admin_a)
        assert excinfo.value.code == "other_fiscal_year"
        assert set(Sequence.objects.values_list("key", "last_value")) == keys_before
        assert JournalEntry.objects.count() == 1


def test_database_rejects_second_reversal_of_same_entry(original, admin_a):
    """Restricción única entry_reversed_once: la base impide dos reversiones aunque el
    servicio no lo compruebe (función interna _post_entry con reversal_of)."""
    reverse_entry(original, date=DAY, user=admin_a)
    # _post_entry directamente: se salta la comprobación previa de reverse_entry. La
    # segunda reversión es un espejo válido: solo la detiene la restricción única.
    with pytest.raises(IntegrityError) as excinfo:
        services._post_entry(
            date=DAY,
            description="Segunda reversión",
            lines=None,
            user=admin_a,
            document_reference="CORR-2",
            reversal_of=original,
        )
    assert excinfo.value.__cause__.sqlstate == UNIQUE_VIOLATION
    assert excinfo.value.__cause__.diag.constraint_name == "entry_reversed_once"
    assert JournalEntry.objects.count() == 2


def test_internal_post_entry_does_not_accept_arbitrary_lines_for_a_reversal(original, admin_a):
    """Las líneas de una reversión las construye el servicio a partir del original."""
    cash, bank = original.lines.get(line_no=2).account, original.lines.get(line_no=3).account
    with pytest.raises(TypeError):
        services._post_entry(
            date=DAY,
            description="Reversión con líneas inventadas",
            lines=[line(cash, debit="1"), line(bank, credit="1")],
            user=admin_a,
            reversal_of=original,
        )
    assert JournalEntry.objects.count() == 1


def test_reversal_leaves_audit_with_reverse_action(original, admin_a):
    reversal = reverse_entry(original, date=DAY, user=admin_a)
    log = AuditLog.objects.get(object_type="accounting.JournalEntry", object_id=str(reversal.pk))
    assert log.action == AuditAction.REVERSE
    assert log.user == admin_a
    assert log.changes["reversal_of"] == "OD-2026-000001"
    assert log.changes["number"] == "OD-2026-000002"
    assert log.changes["registration_number"] == 2
    assert log.changes["journal"] == "OD"
    assert log.changes["document_reference"] == "CORR-2026-0001"
    assert log.changes["document_date"] is None
    # También la moneda extranjera de cada línea (pendiente BAJA de la 2a).
    no_currency = {
        "currency": None,
        "amount_currency": None,
        "exchange_rate": None,
        "party": None,
    }
    assert log.changes["lines"] == [
        {
            "account": "601",
            "debit": "-10000.00",
            "credit": "0.00",
            "currency": "EUR",
            "amount_currency": "-15.24",
            "exchange_rate": "655.95700000",
            "party": None,
        },
        {"account": "571", "debit": "0.00", "credit": "-4000.00", **no_currency},
        {"account": "521", "debit": "0.00", "credit": "-6000.00", **no_currency},
    ]


def test_entry_of_another_company_cannot_be_reversed(original, company_b, admin_b):
    with company_context(company_b), pytest.raises(JournalEntry.DoesNotExist):
        reverse_entry(original, date=DAY, user=admin_b)


# ------------------------------------- restricciones únicas con empresa (migración 0006)


def _constraint_columns(name):
    rows = sql(
        "SELECT a.attname FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid "
        "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) "
        "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
        "WHERE c.relname = %s AND i.indisunique AND i.indisvalid ORDER BY k.ord",
        [name],
    )
    return [row[0] for row in rows]


@pytest.mark.parametrize(
    ("name", "columns"),
    [
        ("entry_reversed_once", ["company_id", "reversal_of_id"]),
        ("line_unique_number", ["company_id", "entry_id", "line_no"]),
    ],
)
def test_unique_constraints_include_the_company(name, columns):
    assert _constraint_columns(name) == columns


# --------------------------------------------- traducción de errores en reverse_entry


def test_reversal_race_is_reported_as_already_reversed(original, company_a, admin_a, monkeypatch):
    """Simula la carrera: otra reversión del mismo asiento aparece después de la
    comprobación previa de reverse_entry y antes de insertar la suya."""
    real_validate = services._validate_entry

    def validate_then_race(*args, **kwargs):
        real_validate(*args, **kwargs)
        raw_entry(company_a.pk, admin_a.pk, reversal_of_id=original.pk, line_count=3)

    monkeypatch.setattr(services, "_validate_entry", validate_then_race)
    with pytest.raises(AccountingError, match="ya está revertido") as excinfo:
        reverse_entry(original, date=DAY, user=admin_a)
    assert excinfo.value.__cause__.__cause__.diag.constraint_name == "entry_reversed_once"
    assert JournalEntry.objects.count() == 1


def test_other_integrity_errors_are_not_reported_as_already_reversed(
    original, company_a, admin_a, monkeypatch
):
    """Antes, cualquier IntegrityError se presentaba como "ya está revertido"."""
    real_validate = services._validate_entry

    def validate_then_fail(*args, **kwargs):
        real_validate(*args, **kwargs)
        raw_account(company_a.pk, "601")  # código duplicado: otra restricción única

    monkeypatch.setattr(services, "_validate_entry", validate_then_fail)
    with pytest.raises(IntegrityError) as excinfo:
        reverse_entry(original, date=DAY, user=admin_a)
    assert not isinstance(excinfo.value, AccountingError)
    assert excinfo.value.__cause__.diag.constraint_name == "account_unique_code"
    assert not JournalEntry.objects.filter(reversal_of=original).exists()


# ----------------------------- reversión en cuentas desactivadas (decisión: opción a)


def _settle_and_deactivate(account, counterpart, user):
    """Salda la cuenta contra ``counterpart`` y la desactiva (con saldo no se puede)."""
    totals = JournalEntryLine.objects.filter(account=account).aggregate(
        d=Sum("debit", default=D("0")), c=Sum("credit", default=D("0"))
    )
    balance = totals["d"] - totals["c"]
    if balance > 0:
        post(user, [line(counterpart, debit=balance), line(account, credit=balance)])
    elif balance < 0:
        post(user, [line(account, debit=-balance), line(counterpart, credit=-balance)])
    services.set_account_active(account, is_active=False, user=user)


def test_reversal_leaving_balance_on_a_deactivated_account_is_rejected(original, ledger_a, admin_a):
    """Opción b del usuario: la exención de cuenta activa solo vale si la reversión deja
    la cuenta desactivada a cero; si no, un administrador debe reactivarla antes."""
    _settle_and_deactivate(ledger_a["601"], ledger_a["521"], admin_a)
    with pytest.raises(AccountingError, match="cuenta 601 desactivada con saldo -10000;"):
        reverse_entry(original, date=DAY, user=admin_a)
    assert not JournalEntry.objects.filter(reversal_of=original).exists()
    services.set_account_active(ledger_a["601"], is_active=True, user=admin_a)
    reversal = reverse_entry(original, date=DAY, user=admin_a)
    assert reversal.lines.get(account=ledger_a["601"]).debit == D("-10000")


def test_new_entry_on_deactivated_account_is_still_rejected(original, ledger_a, admin_a):
    _settle_and_deactivate(ledger_a["601"], ledger_a["521"], admin_a)
    with pytest.raises(AccountingError, match="desactivada"):
        post(admin_a, [line(ledger_a["601"], debit="5"), line(ledger_a["571"], credit="5")])


def _raw_reversal(company, user, original, lines, **entry_kwargs):
    """Reversión por SQL directo; cada línea: (account, debit, credit[, currency,
    amount_currency, exchange_rate])."""
    entry_kwargs.setdefault("line_count", len(lines))

    def run():
        entry_id = raw_entry(company.pk, user.pk, reversal_of_id=original.pk, **entry_kwargs)
        for n, (account, debit, credit, *extra) in enumerate(lines, start=1):
            raw_line(company.pk, entry_id, n, account.pk, debit, credit, *extra)
        return entry_id

    return run


def test_database_accepts_reversal_on_deactivated_account_of_the_original(
    original, company_a, ledger_a, admin_a
):
    _settle_and_deactivate(ledger_a["601"], ledger_a["521"], admin_a)
    db_accepts(_raw_reversal(company_a, admin_a, original, _mirror(ledger_a)))


def test_database_rejects_reversal_on_deactivated_account_not_in_the_original(
    original, company_a, ledger_a, admin_a
):
    """La exención solo vale para cuentas del asiento revertido."""
    services.set_account_active(ledger_a["701"], is_active=False, user=admin_a)
    lines = [(ledger_a["701"], "0", "-10000"), (ledger_a["571"], "-10000", "0")]
    assert db_rejects(_raw_reversal(company_a, admin_a, original, lines)) == CHECK_VIOLATION


def test_database_rejects_normal_entry_on_deactivated_account(company_a, ledger_a, admin_a):
    with company_context(company_a):
        services.set_account_active(ledger_a["601"], is_active=False, user=admin_a)

        def run():
            entry_id = raw_entry(company_a.pk, admin_a.pk)
            raw_line(company_a.pk, entry_id, 1, ledger_a["601"].pk, debit="5")
            raw_line(company_a.pk, entry_id, 2, ledger_a["571"].pk, credit="5")

        assert db_rejects(run) == CHECK_VIOLATION


def test_database_still_rejects_reversal_lines_on_accounts_with_subaccounts(
    original, company_a, ledger_a, admin_a
):
    """La exención es solo de "activa": "sin subcuentas" se mantiene.

    No se puede aislar del todo: una cuenta del original ya tiene movimientos y no
    admite subcuentas, así que una línea en una cuenta con subcuentas nunca sería
    espejo. Se aísla por el momento del rechazo: lo hace accounting_line_guard en el
    propio INSERT, antes de la comprobación diferida del espejo."""
    services.create_account(code="7011", name="Subcuenta", user=admin_a)
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        entry_id = raw_entry(company_a.pk, admin_a.pk, reversal_of_id=original.pk, line_count=3)
        raw_line(company_a.pk, entry_id, 1, ledger_a["701"].pk, "0", "-10000")
    assert excinfo.value.__cause__.sqlstate == CHECK_VIOLATION
    assert "subcuentas" in excinfo.value.__cause__.diag.message_primary


# --------------- la base exige que la reversión sea el storno exacto (0008, 0021)

EUR = ("EUR", "-15.24", "655.957")


def _mirror(ledger):
    """Storno exacto del asiento ``original`` (misma columna, importes en negativo)."""
    return [
        (ledger["601"], "-10000", "0", *EUR),
        (ledger["571"], "0", "-4000"),
        (ledger["521"], "0", "-6000"),
    ]


def test_database_accepts_exact_mirror_reversal(original, company_a, ledger_a, admin_a):
    db_accepts(_raw_reversal(company_a, admin_a, original, _mirror(ledger_a)))


NOT_MIRRORS = {
    # Las formas que ya no valen: copia positiva y columnas intercambiadas (método
    # anterior a la 0021).
    "same_side_positive": [
        ("601", "10000", "0", "EUR", "15.24", "655.957"),
        ("571", "0", "4000"),
        ("521", "0", "6000"),
    ],
    "swapped_columns": [
        ("601", "0", "10000", "EUR", "15.24", "655.957"),
        ("571", "4000", "0"),
        ("521", "6000", "0"),
    ],
    "swapped_negative": [
        ("601", "0", "-10000", *EUR),
        ("571", "-4000", "0"),
        ("521", "-6000", "0"),
    ],
    "partial_amounts": [("601", "-5000", "0", *EUR), ("571", "0", "-2000"), ("521", "0", "-3000")],
    "fewer_lines": [("601", "-10000", "0", *EUR), ("571", "0", "-10000")],
    "more_lines": [
        ("601", "-10000", "0", *EUR),
        ("571", "0", "-4000"),
        ("521", "0", "-6000"),
        ("701", "-1", "0"),
        ("571", "0", "-1"),
    ],
    "other_rate": [
        ("601", "-10000", "0", "EUR", "-15.24", "655.95"),
        ("571", "0", "-4000"),
        ("521", "0", "-6000"),
    ],
    # Pendiente BAJA de la 2a: solo cambia el importe en moneda extranjera.
    "other_amount_currency": [
        ("601", "-10000", "0", "EUR", "-15.25", "655.957"),
        ("571", "0", "-4000"),
        ("521", "0", "-6000"),
    ],
    "positive_amount_currency": [
        ("601", "-10000", "0", "EUR", "15.24", "655.957"),
        ("571", "0", "-4000"),
        ("521", "0", "-6000"),
    ],
    "other_currency": [
        ("601", "-10000", "0", "USD", "-15.24", "655.957"),
        ("571", "0", "-4000"),
        ("521", "0", "-6000"),
    ],
    "no_currency": [("601", "-10000", "0"), ("571", "0", "-4000"), ("521", "0", "-6000")],
    "other_account": [("701", "-10000", "0", *EUR), ("571", "0", "-4000"), ("521", "0", "-6000")],
    "lines_reordered": [("571", "0", "-4000"), ("601", "-10000", "0", *EUR), ("521", "0", "-6000")],
}


@pytest.mark.parametrize("case", list(NOT_MIRRORS))
def test_database_rejects_reversal_that_is_not_a_mirror(
    original, company_a, ledger_a, admin_a, case
):
    lines = [(ledger_a[code], *rest) for code, *rest in NOT_MIRRORS[case]]
    assert db_rejects(_raw_reversal(company_a, admin_a, original, lines)) == CHECK_VIOLATION


def test_database_rejects_reversal_of_a_reversal(original, company_a, ledger_a, admin_a):
    reversal = reverse_entry(original, date=DAY, user=admin_a)
    # Storno exacto de la reversión (= las líneas del original, en positivo).
    lines = [
        (ledger_a["601"], "10000", "0", "EUR", "15.24", "655.957"),
        (ledger_a["571"], "0", "4000"),
        (ledger_a["521"], "0", "6000"),
    ]
    assert db_rejects(_raw_reversal(company_a, admin_a, reversal, lines)) == CHECK_VIOLATION


def test_internal_post_entry_without_lines_nor_reversal_of_fails_cleanly(
    company_a, ledger_a, admin_a
):
    """Pendiente BAJA de la 2a: ni líneas ni reversal_of -> TypeError antes de tocar la
    base (sin asiento, sin número consumido, sin auditoría)."""
    with company_context(company_a):
        audit_before = AuditLog.objects.count()
        with pytest.raises(TypeError, match="líneas o reversal_of"):
            services._post_entry(
                date=DAY,
                description="Sin líneas",
                lines=None,
                user=admin_a,
                journal=od_journal(),
                document_reference=DOCUMENT,
            )
        assert JournalEntry.objects.count() == 0
        assert not Sequence.objects.exists()
        assert AuditLog.objects.count() == audit_before


def test_internal_post_entry_does_not_accept_a_journal_for_a_reversal(original, admin_a):
    """La reversión va siempre al diario del original."""
    with pytest.raises(TypeError, match="diario del original"):
        services._post_entry(
            date=DAY,
            description="Reversión",
            lines=None,
            user=admin_a,
            journal=original.journal,
            document_reference="CORR-1",
            reversal_of=original,
        )
    assert JournalEntry.objects.count() == 1


# ------------------------ diario y justificante de la reversión (servicio y BD, 0012)


def test_reversal_goes_to_the_journal_of_the_original_with_its_own_document(
    company_a, ledger_a, admin_a
):
    """Decisión del usuario: la reversión lleva su propio justificante (no hereda)."""
    with company_context(company_a):
        sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
        entry = post(
            admin_a,
            [line(ledger_a["571"], debit="800"), line(ledger_a["701"], credit="800")],
            journal=sales,
            document_reference="FV-17",
            document_date=datetime.date(2026, 2, 27),
        )
        reversal = reverse_entry(
            entry,
            date=DAY,
            user=admin_a,
            document_reference=" NC-3 ",
            document_date=datetime.date(2026, 2, 28),
        )
    assert reversal.journal_id == sales.pk
    assert reversal.number == "VEN-2026-000002"
    assert (reversal.document_reference, reversal.document_date) == (
        "NC-3",
        datetime.date(2026, 2, 28),
    )
    assert reversal.registration_number == entry.registration_number + 1


@pytest.mark.parametrize("reference", [None, "", "   ", "x" * 101, "NC​1"])
def test_reversal_requires_a_valid_document(original, admin_a, reference):
    with pytest.raises(AccountingError, match="justificante"):
        services.reverse_entry(original, date=DAY, user=admin_a, document_reference=reference)
    assert JournalEntry.objects.count() == 1


def test_reversal_document_date_cannot_be_in_the_future(original, admin_a):
    with pytest.raises(AccountingError, match="fecha del justificante"):
        reverse_entry(
            original,
            date=DAY,
            user=admin_a,
            document_date=malabo_today() + datetime.timedelta(days=1),
        )
    assert JournalEntry.objects.count() == 1


def test_reverse_entry_has_no_default_document():
    """Sin valor por defecto: lo propondrá la interfaz ("Corrección de {número}")."""
    import inspect

    parameter = inspect.signature(services.reverse_entry).parameters["document_reference"]
    assert parameter.default is inspect.Parameter.empty


def test_reversal_is_accepted_in_a_deactivated_journal(company_a, ledger_a, admin_a):
    """Como las cuentas (D-003): anular un error no es una operación nueva."""
    with company_context(company_a):
        sales = services.create_journal(code="VEN", name="Ventas", user=admin_a)
        entry = post(
            admin_a,
            [line(ledger_a["571"], debit="800"), line(ledger_a["701"], credit="800")],
            journal=sales,
        )
        services.set_journal_active(sales, is_active=False, user=admin_a)
        with pytest.raises(AccountingError, match="El diario VEN está desactivado"):
            post(
                admin_a,
                [line(ledger_a["571"], debit="1"), line(ledger_a["701"], credit="1")],
                journal=sales,
            )
        reversal = reverse_entry(entry, date=DAY, user=admin_a)
    assert reversal.journal_id == sales.pk


def test_database_accepts_reversal_in_the_deactivated_journal_of_the_original(
    original, company_a, ledger_a, admin_a
):
    services.set_journal_active(original.journal, is_active=False, user=admin_a)
    db_accepts(_raw_reversal(company_a, admin_a, original, _mirror(ledger_a)))


def test_database_rejects_reversal_in_another_journal(original, company_a, ledger_a, admin_a):
    other = services.create_journal(code="VEN", name="Ventas", user=admin_a)
    run = _raw_reversal(company_a, admin_a, original, _mirror(ledger_a), journal_id=other.pk)
    assert db_rejects(run) == CHECK_VIOLATION


@pytest.mark.parametrize(
    "document",
    [
        {"document_reference": "OTRO-JUSTIFICANTE"},
        {"document_reference": "NC-1", "document_date": "2026-02-20"},
    ],
)
def test_database_accepts_reversal_with_its_own_document(
    original, company_a, ledger_a, admin_a, document
):
    """La base ya no exige el justificante del original (sí el mismo diario)."""
    db_accepts(_raw_reversal(company_a, admin_a, original, _mirror(ledger_a), **document))


def test_database_rejects_reversal_dated_before_the_original(
    original, company_a, ledger_a, admin_a
):
    run = _raw_reversal(company_a, admin_a, original, _mirror(ledger_a), date="2026-02-28")
    assert db_rejects(run) == CHECK_VIOLATION


def test_foreign_only_full_reversal(original, admin_a):
    with pytest.raises(AccountingError, match="moneda base"):
        reverse_entry(original, date=DAY, user=admin_a, allocations={1: D("1000"), 2: D("1000")})
