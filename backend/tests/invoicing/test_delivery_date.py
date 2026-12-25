"""Fecha de entrega de la factura de venta (P30, respuestas del contador).

- Campo ``delivery_date`` en la API (lectura y escritura solo en borrador) y auditoría.
- Inmutable en las emitidas: API (``already_issued``) y SQL directo (trigger
  ``invoicing_invoice_guard``).
- Avisos no bloqueantes: ``late_invoice`` (más de 15 días entre entrega y factura; 15 no
  avisa, 16 sí) y ``delivery_date_missing``. El plazo está POR VERIFICAR (pregunta 8.1).
- PDF con y sin fecha en español, francés e inglés.
- Aislamiento entre empresas.
"""

import datetime
import io
import re

import pytest
from pypdf import PdfReader

from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import services
from apps.invoicing.models import Invoice
from apps.invoicing.services import InvoicingError

from ..accounting.helpers import CHECK_VIOLATION, db_accepts, db_rejects, sql
from .helpers import DAY, draft, issue, ln

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
ONE_DAY = datetime.timedelta(days=1)


@pytest.fixture
def ctx(company_a, scene):
    with company_context(company_a):
        yield scene


@pytest.fixture
def api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


def _payload(scene, **extra):
    return {
        "customer": scene.customer.pk,
        "issue_date": DAY.isoformat(),
        "lines": [{"description": "Servicio", "quantity": "1", "unit_price": "1000"}],
        **extra,
    }


def _flat(content: bytes) -> str:
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)
    return re.sub(r"[\s  ]+", " ", text)


def _days_before(days: int) -> str:
    return (DAY - datetime.timedelta(days=days)).isoformat()


# ---------------------------------------------------------------------- API y auditoría


def test_create_read_edit_and_clear_delivery_date(api, scene):
    response = api.post(INVOICES, _payload(scene, delivery_date="2026-03-05"), format="json")
    assert response.status_code == 201, response.data
    pk = response.data["id"]
    assert response.data["delivery_date"] == "2026-03-05"
    assert api.get(f"{INVOICES}{pk}/").data["delivery_date"] == "2026-03-05"

    # Puede ser posterior a la fecha de emisión (no se inventan reglas).
    response = api.post(
        f"{INVOICES}{pk}/edit/",
        {"expected_version": 1, "delivery_date": "2026-03-20"},
        format="json",
    )
    assert response.status_code == 200, response.data
    assert response.data["delivery_date"] == "2026-03-20"

    response = api.post(
        f"{INVOICES}{pk}/edit/", {"expected_version": 2, "delivery_date": None}, format="json"
    )
    assert response.status_code == 200 and response.data["delivery_date"] is None


def test_create_without_delivery_date_is_null(api, scene):
    response = api.post(INVOICES, _payload(scene), format="json")
    assert response.status_code == 201 and response.data["delivery_date"] is None


@pytest.mark.parametrize(
    "value", ["2026-3-5", "20260305", "2026-02-30", "05/03/2026", 20260305, "2026-W10-1", ""]
)
def test_invalid_delivery_date_is_rejected(api, scene, company_a, value):
    response = api.post(INVOICES, _payload(scene, delivery_date=value), format="json")
    assert response.status_code == 400
    assert "delivery_date" in response.data
    with company_context(company_a):
        assert not Invoice.objects.exists()


def test_service_rejects_a_datetime(ctx):
    with pytest.raises(InvoicingError) as excinfo:
        draft(ctx, delivery_date=datetime.datetime(2026, 3, 5, 10, 0))  # noqa: DTZ001
    assert excinfo.value.code == "invalid_date" and excinfo.value.field == "delivery_date"
    invoice = draft(ctx)
    with pytest.raises(InvoicingError):
        services.edit_draft(invoice, user=ctx.admin, delivery_date="2026-03-05")


def _log(invoice, action):
    return AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(invoice.pk), action=action
    )


def test_audit_records_delivery_date(ctx):
    invoice = draft(ctx, delivery_date=datetime.date(2026, 3, 5))
    created = _log(invoice, AuditAction.CREATE)
    assert created.changes["delivery_date"] == "2026-03-05"

    services.edit_draft(invoice, user=ctx.admin, delivery_date=datetime.date(2026, 3, 6))
    updated = _log(invoice, AuditAction.UPDATE)
    assert updated.changes == {"delivery_date": ["2026-03-05", "2026-03-06"]}

    issue(ctx, invoice)
    issued = _log(invoice, AuditAction.ISSUE)
    assert issued.changes["delivery_date"] == "2026-03-06"
    assert issued.changes["warning_codes"] == ["vat_not_included"]


# ---------------------------------------------------------------- inmutabilidad


def test_api_rejects_editing_delivery_date_of_issued_invoice(api, ctx):
    invoice = issue(ctx, draft(ctx, delivery_date=datetime.date(2026, 3, 5))).invoice
    response = api.post(
        f"{INVOICES}{invoice.pk}/edit/",
        {"expected_version": 1, "delivery_date": "2026-03-01"},
        format="json",
    )
    assert response.status_code == 400
    assert "already_issued" in str(response.json())
    invoice.refresh_from_db()
    assert invoice.delivery_date == datetime.date(2026, 3, 5)


def test_service_rejects_editing_delivery_date_of_issued_invoice(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    with pytest.raises(InvoicingError) as excinfo:
        services.edit_draft(invoice, user=ctx.admin, delivery_date=DAY)
    assert excinfo.value.code == "already_issued"


def test_database_rejects_delivery_date_change_on_issued_invoice(ctx):
    invoice = issue(ctx, draft(ctx, delivery_date=datetime.date(2026, 3, 5))).invoice
    for statement in (
        "UPDATE invoicing_invoice SET delivery_date = '2026-03-01' WHERE id = %s",
        "UPDATE invoicing_invoice SET delivery_date = NULL WHERE id = %s",
    ):
        assert db_rejects(lambda s=statement: sql(s, [invoice.pk])) == CHECK_VIOLATION
    invoice.refresh_from_db()
    assert invoice.delivery_date == datetime.date(2026, 3, 5)


def test_database_lets_the_app_role_set_delivery_date_on_a_draft(ctx):
    """Control positivo: el rol de la aplicación tiene UPDATE de la columna (0010)."""
    invoice = draft(ctx)
    db_accepts(
        lambda: sql(
            "UPDATE invoicing_invoice SET delivery_date = '2026-03-05' WHERE id = %s",
            [invoice.pk],
        )
    )


# ------------------------------------------------------------------------- avisos


def test_limit_exactly_15_days_does_not_warn(api, scene):
    pk = api.post(INVOICES, _payload(scene, delivery_date=_days_before(15)), format="json").data[
        "id"
    ]
    assert api.get(f"{INVOICES}{pk}/").data["delivery_notice"] is None
    response = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["warning_codes"] == ["vat_not_included"]
    assert response.data["warnings"] == [services.VAT_NOT_INCLUDED_WARNING]
    assert response.data["delivery_notice"] is None


def test_16_days_warns_late_invoice_without_blocking(api, scene):
    pk = api.post(INVOICES, _payload(scene, delivery_date=_days_before(16)), format="json").data[
        "id"
    ]
    response = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["status"] == "issued"
    assert response.data["warning_codes"] == ["vat_not_included", "late_invoice"]
    assert len(response.data["warnings"]) == 2
    assert "16 días" in response.data["warnings"][1]
    assert "POR VERIFICAR" in response.data["warnings"][1]
    expected = {
        "code": "late_invoice",
        "message": response.data["warnings"][1],
        "days": 16,
        "max_days": 15,
    }
    assert response.data["delivery_notice"] == expected
    # El detalle de la emitida lleva el mismo aviso.
    assert api.get(f"{INVOICES}{pk}/").data["delivery_notice"] == expected


def test_missing_delivery_date_warns(api, scene):
    pk = api.post(INVOICES, _payload(scene), format="json").data["id"]
    detail = api.get(f"{INVOICES}{pk}/").data
    assert detail["delivery_notice"] == {
        "code": "delivery_date_missing",
        "message": services.DELIVERY_DATE_MISSING_WARNING,
        "days": None,
        "max_days": 15,
    }
    response = api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 200
    assert response.data["warning_codes"] == ["vat_not_included", "delivery_date_missing"]
    assert response.data["delivery_notice"]["code"] == "delivery_date_missing"


def test_delivery_after_issue_date_does_not_warn(ctx):
    result = issue(ctx, draft(ctx, delivery_date=DAY + 5 * ONE_DAY))
    assert [n.code for n in result.notices] == ["vat_not_included"]


def test_customer_tax_id_warning_keeps_its_place_before_delivery(ctx, admin_a):
    from apps.parties import services as party_services

    customer = party_services.create_party(
        user=admin_a, name="SA sin NIF", kind="company", is_customer=True
    )
    invoice = services.create_draft(
        user=admin_a,
        customer=customer,
        lines=[ln()],
        issue_date=DAY,
        delivery_date=DAY - 20 * ONE_DAY,
    )
    result = issue(ctx, invoice)
    assert [n.code for n in result.notices] == [
        "vat_not_included",
        "missing_customer_tax_id",
        "late_invoice",
    ]
    assert result.notices[2].days == 20


def test_draft_without_issue_date_measures_until_today(ctx, monkeypatch):
    today = datetime.date(2026, 4, 1)
    monkeypatch.setattr(services.accounting, "today", lambda: today)
    invoice = draft(ctx, issue_date=None, delivery_date=today - 15 * ONE_DAY)
    assert services.delivery_notice(invoice) is None
    invoice.delivery_date = today - 16 * ONE_DAY
    notice = services.delivery_notice(invoice)
    assert notice.code == "late_invoice" and notice.days == 16


def test_draft_create_and_edit_responses_carry_warning_codes(api, scene):
    response = api.post(INVOICES, _payload(scene), format="json")
    assert response.data["warnings"] == [] and response.data["warning_codes"] == []
    pk = response.data["id"]
    response = api.post(
        f"{INVOICES}{pk}/edit/", {"expected_version": 1, "notes": "x"}, format="json"
    )
    assert response.data["warning_codes"] == []


def test_constant_is_15_days():
    # POR VERIFICAR (pregunta 8.1): si el contador confirma otra cifra, cambiar aquí.
    assert services.MAX_DAYS_DELIVERY_TO_INVOICE == 15


# --------------------------------------------------------------------------- PDF


@pytest.mark.parametrize(
    ("language", "label"),
    [
        ("es", "Fecha de entrega"),
        ("fr", "Fecha de entrega / Date de livraison"),
        ("en", "Fecha de entrega / Delivery date"),
    ],
)
def test_pdf_prints_delivery_date_when_present(api, ctx, language, label):
    with_date = issue(
        ctx, draft(ctx, language=language, delivery_date=datetime.date(2026, 3, 5))
    ).invoice
    text = _flat(api.get(f"{INVOICES}{with_date.pk}/pdf/").content)
    assert f"{label} 05/03/2026" in text

    without = draft(ctx, language=language)
    text = _flat(api.get(f"{INVOICES}{without.pk}/pdf/").content)
    assert "Fecha de entrega" not in text
    assert "Date de livraison" not in text and "Delivery date" not in text


# ------------------------------------------------------------------- aislamiento


def test_other_company_cannot_read_or_edit_delivery_date(
    client_for, admin_b, company_b, ctx, scene_b
):
    invoice = draft(ctx, delivery_date=datetime.date(2026, 3, 5))
    other = client_for(admin_b, company_b)
    assert other.get(f"{INVOICES}{invoice.pk}/").status_code == 404
    response = other.post(
        f"{INVOICES}{invoice.pk}/edit/",
        {"expected_version": 1, "delivery_date": "2026-03-01"},
        format="json",
    )
    assert response.status_code == 404
    assert other.get(f"{INVOICES}{invoice.pk}/pdf/").status_code == 404
    invoice.refresh_from_db()
    assert invoice.delivery_date == datetime.date(2026, 3, 5)
