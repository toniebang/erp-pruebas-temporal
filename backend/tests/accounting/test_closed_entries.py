"""Asientos cerrados (migraciones 0006 y 0007): un asiento contabilizado no admite
líneas nuevas, ni en la misma transacción ni en otra posterior.

El asiento declara ``line_count`` al crearse; la base rechaza toda línea con line_no
fuera de 1..line_count y, al confirmar, exige exactamente line_count líneas. Con la
unicidad (company, entry, line_no) no queda hueco para añadir líneas.
"""

import uuid

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounting import services
from apps.accounting.models import JournalEntry, JournalEntryLine
from apps.core.models import Company, Membership, Role, User
from apps.core.tenancy import company_context

from .conftest import LEDGER
from .helpers import (
    CHECK_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    UNIQUE_VIOLATION,
    db_accepts,
    db_rejects,
    line,
    post,
    raw_entry,
    raw_line,
    simple_entry,
    sql,
)


@pytest.fixture
def ctx_a(company_a, ledger_a):
    with company_context(company_a):
        yield ledger_a


@pytest.fixture
def posted(ctx_a, admin_a):
    return simple_entry(admin_a, ctx_a["601"], ctx_a["571"], amount="1000")


@pytest.mark.django_db
def test_service_sets_line_count_to_the_number_of_lines(ctx_a, admin_a):
    entry = post(
        admin_a,
        [
            line(ctx_a["601"], debit="1000"),
            line(ctx_a["571"], credit="400"),
            line(ctx_a["521"], credit="600"),
        ],
    )
    assert entry.line_count == 3
    assert entry.lines.count() == 3


@pytest.mark.django_db
def test_balanced_pair_of_extra_lines_cannot_be_added_to_a_posted_entry(company_a, ctx_a, posted):
    """El ataque original: dos líneas que se cuadran entre sí pasaban el cuadre."""

    def run():
        raw_line(company_a.pk, posted.pk, 3, ctx_a["601"].pk, debit="500")
        raw_line(company_a.pk, posted.pk, 4, ctx_a["571"].pk, credit="500")

    assert db_rejects(run) == CHECK_VIOLATION
    assert posted.lines.count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("line_no", [0, 3, 32767])
def test_line_number_outside_the_declared_range_is_rejected(company_a, ctx_a, posted, line_no):
    """Se rechaza en el propio INSERT, sin esperar a las comprobaciones diferidas."""
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        raw_line(company_a.pk, posted.pk, line_no, ctx_a["601"].pk, debit="500")
    assert excinfo.value.__cause__.sqlstate == CHECK_VIOLATION


@pytest.mark.django_db
def test_repeating_an_existing_line_number_is_rejected(company_a, ctx_a, posted):
    def run():
        raw_line(company_a.pk, posted.pk, 1, ctx_a["601"].pk, debit="500")

    assert db_rejects(run) == UNIQUE_VIOLATION


@pytest.mark.django_db
def test_entry_with_fewer_lines_than_declared_is_rejected_at_commit(company_a, ctx_a, admin_a):
    def run():
        entry_id = raw_entry(company_a.pk, admin_a.pk, line_count=3)
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, debit="100")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, credit="100")

    assert db_rejects(run) == CHECK_VIOLATION


@pytest.mark.django_db
def test_entry_with_exactly_the_declared_lines_is_accepted(company_a, ctx_a, admin_a):
    """Control positivo del anterior."""

    def run():
        entry_id = raw_entry(company_a.pk, admin_a.pk, line_count=3)
        raw_line(company_a.pk, entry_id, 1, ctx_a["601"].pk, debit="100")
        raw_line(company_a.pk, entry_id, 2, ctx_a["571"].pk, credit="40")
        raw_line(company_a.pk, entry_id, 3, ctx_a["521"].pk, credit="60")

    db_accepts(run)


@pytest.mark.django_db
@pytest.mark.parametrize("line_count", [0, 1])
def test_entry_declaring_fewer_than_two_lines_is_rejected(company_a, ctx_a, admin_a, line_count):
    assert (
        db_rejects(lambda: raw_entry(company_a.pk, admin_a.pk, line_count=line_count))
        == CHECK_VIOLATION
    )


@pytest.mark.django_db
def test_line_count_cannot_be_changed(posted):
    statement = "UPDATE accounting_journalentry SET line_count = 4"
    assert db_rejects(lambda: sql(statement)) == INSUFFICIENT_PRIVILEGE
    posted.refresh_from_db()
    assert posted.line_count == 2


# ------------------------------------------------- en una transacción posterior (real)


@pytest.fixture(scope="module")
def committed(django_db_setup, django_db_blocker):
    """Empresa, cuentas y un asiento CONFIRMADOS (como en test_concurrency.py: no se
    puede usar transactional_db porque el vaciado usa TRUNCATE)."""
    tag = uuid.uuid4().hex[:10]
    with django_db_blocker.unblock():
        assert connection.get_autocommit(), "El fixture debe confirmar sus datos."
        company = Company.all_objects.create(name=f"Asientos cerrados {tag}")
        user = User.objects.create_user(f"cerrados-{tag}@example.com", "x")
        Membership.objects.create(user=user, company=company, role=Role.ADMIN)
        with company_context(company):
            ledger = {
                code: services.create_account(code=code, name=name, user=user)
                for code, name in LEDGER.items()
            }
            entry = simple_entry(user, ledger["601"], ledger["571"], amount="1000")
    return company, ledger, entry


def test_lines_cannot_be_added_to_an_entry_committed_in_an_earlier_transaction(
    committed, django_db_blocker
):
    company, ledger, entry = committed
    with django_db_blocker.unblock():
        with (
            pytest.raises(DatabaseError) as excinfo,
            transaction.atomic(),
            company_context(company),
        ):
            raw_line(company.pk, entry.pk, 3, ledger["601"].pk, debit="500")
            raw_line(company.pk, entry.pk, 4, ledger["571"].pk, credit="500")
        assert excinfo.value.__cause__.sqlstate == CHECK_VIOLATION

        with (
            pytest.raises(DatabaseError) as excinfo,
            transaction.atomic(),
            company_context(company),
        ):
            raw_line(company.pk, entry.pk, 2, ledger["601"].pk, debit="500")
        assert excinfo.value.__cause__.sqlstate == UNIQUE_VIOLATION

        with transaction.atomic(), company_context(company):
            assert JournalEntryLine.objects.filter(entry_id=entry.pk).count() == 2
            assert JournalEntry.objects.get(pk=entry.pk).line_count == 2


@pytest.mark.django_db
def test_line_guard_fails_closed_when_the_entry_is_not_found(
    company_a, company_b, ledger_a, ledger_b, admin_a, admin_b
):
    """El trigger rechaza la línea por sí mismo (no delega en la FK compuesta) si su
    asiento no existe en la empresa: SQLSTATE 23503, sin nombre de restricción."""
    with company_context(company_b):
        foreign_entry = simple_entry(admin_b, ledger_b["601"], ledger_b["571"])
    with (
        company_context(company_a),
        pytest.raises(DatabaseError) as excinfo,
        transaction.atomic(),
    ):
        raw_line(company_a.pk, foreign_entry.pk, 1, ledger_a["601"].pk, debit="500")
    cause = excinfo.value.__cause__
    assert cause.sqlstate == "23503"
    assert cause.diag.constraint_name is None
    assert "no existe en esta empresa" in cause.diag.message_primary
