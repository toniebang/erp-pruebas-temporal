"""Correcciones de la segunda vuelta de la función 6a (decisiones del usuario U2 y U4,
revisión contable B-b y límite de lectura de la configuración).

- U2: el justificante FV-AAAA-NNNNNN queda reservado a los asientos de factura, en el
  servicio (``create_entry`` y ``reverse_entry``) y en la base (constraint trigger
  diferido ``accounting_invoice_reference_reserved``, accounting 0019).
- U4: la 709 siempre excluida; prefijos adicionales de 2 a 10 cifras sin empezar por 72,
  73, 78, 79 ni 709 (servicio, API y base).
- B-b: aviso al guardar un borrador sin fecha de emisión con el vencimiento ya pasado.
- Límite de lectura de ``settings/`` y ``company-profile/``.
"""

import datetime

import pytest

from apps.accounting import services as accounting
from apps.accounting.services import AccountingError
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import InvoicingSettings
from apps.invoicing.services import InvoicingError
from tests.conftest import company_host

from ..accounting.helpers import CHECK_VIOLATION, db_accepts, db_rejects, sql
from .helpers import DAY, D, draft, issue, ln

pytestmark = pytest.mark.django_db

BASE = "/api/invoicing/"
INVOICES = BASE + "invoices/"
SETTINGS = BASE + "settings/"
PROFILE = BASE + "company-profile/"


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


@pytest.fixture
def api(client_for, company_a):
    def _api(user):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company_a),
        )
        return client

    return _api


def _entry_kwargs(ctx, reference, amount="300"):
    return {
        "journal": ctx.journal,
        "date": DAY,
        "description": "Manual",
        "document_reference": reference,
        "document_date": DAY,
        "lines": [
            accounting.LineInput(account=ctx.accounts["411"], debit=D(amount), party=ctx.customer),
            accounting.LineInput(account=ctx.accounts["701"], credit=D(amount)),
        ],
        "user": ctx.admin,
    }


# ------------------------------------------------------- U2: justificante FV reservado


@pytest.mark.parametrize("reference", ["FV-2026-000123", "FV-2026-1000000", "  FV-2025-000001 "])
def test_manual_entry_cannot_use_an_invoice_reference(ctx, reference):
    with pytest.raises(AccountingError, match="reservada"):
        accounting.create_entry(**_entry_kwargs(ctx, reference))


@pytest.mark.parametrize(
    "reference",
    [
        # Forma completa (D-096): año de 4 cifras y número de 6 o más.
        "FV-2026-000001",
        "fv2026000123",
        "FV 2026 000123",
        "fv-2026-000123",
        "Fv 2026 1000000",
        "FV_2026/000001",
        "FV.2026.000001",
        "FV2026000001",  # sin separadores: "FV" + 10 cifras
        "FV–2026–000001",  # guion medio
        "FV−2026−000001",  # signo menos
        "ＦＶ-2026-000001",  # FV de ancho completo (NFKC)
        "FV-２０２６-000001",  # cifras de ancho completo (NFKC)
        "  fv - 2026 - 000001  ",
    ],
)
def test_manual_entry_cannot_use_a_reference_that_looks_like_an_invoice(ctx, reference):
    with pytest.raises(AccountingError, match="reservada") as exc:
        accounting.create_entry(**_entry_kwargs(ctx, reference))
    assert "PROV FV" in str(exc.value)


@pytest.mark.parametrize(
    "reference",
    [
        # Ejemplos de D-096: no son la forma completa.
        "FV2026-123",
        "FV12345",
        "FV-2025-7",
        "fv 2026 45",
        "FV-2026-00001",  # 5 cifras de número
        "FV202600001",  # "FV" + 9 cifras
        "Fv 2026 1",
        "FV20260001",
        "PROV FV-2026-000001",  # prefijo sugerido para facturas de terceros
        "FV-2026-000123-B",
        "XFV-2026-000001",
        "FAC-2026-0001",
        "FV2026",
        "FV-26-1",
    ],
)
def test_references_that_are_not_invoice_numbers_are_allowed(ctx, reference):
    entry = accounting.create_entry(**_entry_kwargs(ctx, reference))
    assert entry.document_reference == reference


@pytest.mark.parametrize(
    "reference",
    ["FV-2026-12345", "fv 2026 45", "FV−2025−7", "FV202600001"],
)
def test_database_accepts_short_numbers_even_without_the_service_check(ctx, monkeypatch, reference):
    monkeypatch.setattr(accounting, "looks_like_invoice_reference", lambda ref: False)
    db_accepts(lambda: accounting.create_entry(**_entry_kwargs(ctx, reference)))


@pytest.mark.parametrize(
    "reference",
    [
        "fv-2026-000777",
        "FV 2026 000777",
        "FV‐2026‐000777",
        "FV−2026-1000000",
        "Fv_2026.000001",
        "fv2026000123",
    ],
)
def test_database_rejects_lookalike_references_even_if_the_service_check_is_skipped(
    ctx, monkeypatch, reference
):
    monkeypatch.setattr(accounting, "looks_like_invoice_reference", lambda ref: False)
    kwargs = _entry_kwargs(ctx, reference)
    assert db_rejects(lambda: accounting.create_entry(**kwargs)) == CHECK_VIOLATION


def test_database_rejects_a_lookalike_invoice_entry_without_its_invoice(ctx):
    """Asiento de factura (vía ``post_invoice_entry``, que salta la regla del servicio)
    con un justificante exacto que ninguna factura respalda: la base lo rechaza."""
    kwargs = _entry_kwargs(ctx, "FV-2026-000555")
    assert db_rejects(lambda: accounting.post_invoice_entry(**kwargs)) == CHECK_VIOLATION


def test_reversal_cannot_use_an_invoice_reference(ctx):
    entry = accounting.create_entry(**_entry_kwargs(ctx, "MAN-1"))
    with pytest.raises(AccountingError, match="reservada"):
        accounting.reverse_entry(
            entry, date=DAY, user=ctx.admin, document_reference="FV-2026-000001"
        )


def test_invoice_entry_posted_outside_an_issue_is_rejected_by_the_database(ctx):
    """``post_invoice_entry`` salta la regla del servicio, pero la base exige al
    confirmar que una factura emitida con ese número apunte al asiento."""
    kwargs = _entry_kwargs(ctx, "FV-2026-000777")
    assert db_rejects(lambda: accounting.post_invoice_entry(**kwargs)) == CHECK_VIOLATION
    db_accepts(lambda: accounting.create_entry(**_entry_kwargs(ctx, "MAN-2")))


def test_invoice_entry_needs_an_invoice_number_as_reference(ctx):
    with pytest.raises(AccountingError, match="su número"):
        accounting.post_invoice_entry(**_entry_kwargs(ctx, "MAN-3"))


def test_issue_still_posts_its_entry_with_the_invoice_number(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    assert invoice.journal_entry.document_reference == invoice.number == "FV-2026-000001"


def test_api_rejects_manual_entries_with_an_invoice_reference(api, ctx, admin_a):
    body = {
        "journal": ctx.journal.pk,
        "document_reference": "FV-2026-000123",
        "date": DAY.isoformat(),
        "description": "Manual",
        "lines": [
            {"account": ctx.accounts["411"].pk, "debit": "300", "party": ctx.customer.pk},
            {"account": ctx.accounts["701"].pk, "credit": "300"},
        ],
    }
    response = api(admin_a).post("/api/accounting/entries/", body, format="json")
    assert response.status_code == 400
    assert "reservada" in str(response.data)


# ---------------------------------------------------------------- U4: prefijos


@pytest.mark.parametrize(
    "prefix", ["7", "72", "7201", "73", "78", "79", "709", "7091", "7019", "70691"]
)
def test_forbidden_extra_prefixes_are_rejected(ctx, prefix):
    with pytest.raises(InvoicingError, match="prefijo"):
        services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[prefix])


@pytest.mark.parametrize("prefix", ["71", "74", "75", "76", "77", "7071"])
def test_allowed_extra_prefixes(ctx, prefix):
    services.update_invoicing_settings(user=ctx.admin, extra_revenue_prefixes=[prefix])
    assert InvoicingSettings.objects.get().extra_revenue_prefixes == [prefix]


@pytest.mark.parametrize("prefix", ["7", "72", "73", "78", "79", "709", "7091", "7019", "70691"])
def test_database_rejects_forbidden_extra_prefixes(ctx, prefix):
    settings = InvoicingSettings.objects.get()
    statement = (
        "UPDATE invoicing_invoicingsettings SET extra_revenue_prefixes = %s::varchar[] "
        "WHERE id = %s"
    )
    assert db_rejects(lambda: sql(statement, [[prefix], settings.pk])) == CHECK_VIOLATION


def test_database_excludes_709_even_if_a_prefix_covers_it(ctx):
    settings = InvoicingSettings.objects.get()
    sql(
        "UPDATE invoicing_invoicingsettings SET extra_revenue_prefixes = %s::varchar[] "
        "WHERE id = %s",
        [["70"], settings.pk],
    )
    rows = sql(
        "SELECT invoicing_revenue_code_allowed('7091', ARRAY['70']), "
        "invoicing_revenue_code_allowed('709', ARRAY['70']), "
        "invoicing_revenue_code_allowed('758', ARRAY['75']), "
        "invoicing_revenue_code_allowed('758', ARRAY[]::text[])"
    )
    assert rows == [(False, False, True, False)]


@pytest.mark.parametrize("code", ["7019", "7029", "7069", "70191"])
def test_official_discount_accounts_are_never_admitted(ctx, code):
    """Rebajas concedidas del plan oficial (70x9), con y sin prefijo que las cubra."""
    account = accounting.create_account(code=code, name="Rebajas concedidas", user=ctx.admin)
    with pytest.raises(InvoicingError, match="70x9"):
        draft(ctx, [ln(account=account)])
    statement = "UPDATE invoicing_invoicingsettings SET default_revenue_account_id = %s"
    assert db_rejects(lambda: sql(statement, [account.pk])) == CHECK_VIOLATION
    rows = sql(
        "SELECT invoicing_revenue_code_allowed(%s, ARRAY['70']), "
        "invoicing_revenue_code_allowed('7011', ARRAY[]::text[])",
        [code],
    )
    assert rows == [(False, True)]


@pytest.mark.parametrize("prefix", ["7", "709", "7019", "72"])
def test_api_rejects_forbidden_prefixes_in_the_serializer(api, ctx, admin_a, prefix):
    response = api(admin_a).post(SETTINGS, {"extra_revenue_prefixes": [prefix]}, format="json")
    assert response.status_code == 400
    assert "no es válido" in str(response.data)


# ---------------------------------------------------------------- B-b: aviso al guardar


def test_draft_without_issue_date_and_past_due_date_warns(ctx):
    yesterday = accounting.today() - datetime.timedelta(days=1)
    invoice = draft(ctx, issue_date=None, due_date=yesterday)
    (warning,) = services.draft_warnings(invoice)
    assert yesterday.isoformat() in warning
    with_date = draft(ctx, issue_date=yesterday - datetime.timedelta(days=1), due_date=yesterday)
    assert services.draft_warnings(with_date) == []
    assert services.draft_warnings(draft(ctx, issue_date=None)) == []


def test_api_returns_draft_warnings_on_create_and_edit(api, ctx, admin_a):
    yesterday = (accounting.today() - datetime.timedelta(days=1)).isoformat()
    client = api(admin_a)
    body = {
        "customer": ctx.customer.pk,
        "due_date": yesterday,
        "lines": [{"description": "x", "quantity": "1", "unit_price": "1000"}],
    }
    created = client.post(INVOICES, body, format="json")
    assert created.status_code == 201, created.data
    assert len(created.data["warnings"]) == 1 and yesterday in created.data["warnings"][0]
    edited = client.post(
        f"{INVOICES}{created.data['id']}/edit/",
        {"expected_version": 1, "issue_date": yesterday},
        format="json",
    )
    assert edited.status_code == 200 and edited.data["warnings"] == []


# --------------------------------------------------- límite de lectura de la configuración


def test_settings_and_profile_reads_have_their_own_limit(api, ctx, admin_a, settings):
    settings.INVOICING_CONFIG_READ_THROTTLE_RATE = "2/min"
    client = api(admin_a)
    assert client.get(SETTINGS).status_code == 200
    assert client.get(PROFILE).status_code == 200
    response = client.get(SETTINGS)
    assert response.status_code == 429 and "Retry-After" in response
    assert client.get(PROFILE).status_code == 429
    # Las escrituras y las facturas no usan este límite.
    assert client.post(PROFILE, {"city": "Bata"}, format="json").status_code == 200
    assert client.get(INVOICES).status_code == 200
