import pytest
from django.core.management import CommandError, call_command

from apps.accounting.models import Journal
from apps.core.models import AuditLog, Company, Membership, Role
from apps.core.tenancy import company_context

pytestmark = pytest.mark.django_db


def test_create_company_creates_admin_membership_and_audit_entry(make_user):
    admin = make_user("jefa@example.com")

    call_command(
        "create_company",
        "Malabo SA",
        "--admin-email",
        "JEFA@example.com",
        "--subdomain",
        "malabo-sa",
    )

    company = Company.all_objects.get(name="Malabo SA")
    assert company.base_currency == "XAF"
    assert Membership.objects.get(company=company).user == admin
    assert Membership.objects.get(company=company).role == Role.ADMIN
    with company_context(company):
        entry = AuditLog.objects.get(object_type="core.Company")
        journal = Journal.objects.get()
        journal_log = AuditLog.objects.get(object_type="accounting.Journal")
    assert entry.action == "create"
    assert entry.object_id == str(company.pk)
    # Diario por defecto (convención, no norma) con su auditoría.
    assert (journal.code, journal.name, journal.is_active) == ("OD", "Operaciones diversas", True)
    assert journal_log.object_id == str(journal.pk)
    assert journal_log.user is None


def test_create_company_with_unknown_admin_fails_and_creates_nothing():
    with pytest.raises(CommandError):
        call_command(
            "create_company", "X", "--admin-email", "nadie@example.com", "--subdomain", "x-sa"
        )
    # Se filtra por nombre: otras pruebas (concurrencia) confirman empresas propias.
    assert not Company.all_objects.filter(name="X").exists()
