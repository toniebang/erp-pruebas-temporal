"""Pruebas de ataque de la fecha de entrega de la factura de venta (P30, commit 1cfdfae).

Complementan ``test_delivery_date.py`` (no repiten lo que ya cubre):

- Inmutabilidad en la emitida por más vías: ORM (``update``, ``save``), SQL con
  variantes (mismo valor, aritmética, en bloque, junto a otra columna), devolverla a
  borrador y desactivar el trigger o la replicación con el rol de la aplicación.
- Valores extremos y tipos raros por la API y por el servicio.
- Roles: consulta no la escribe; sí la lee (no es dato interno).
- Aislamiento: la lista, el SQL directo desde otra empresa y la creación en otra empresa.
- Aviso ``late_invoice`` en los límites: cambio de año, bisiesto, extremos y la
  coherencia de ``days`` con el texto; ``delivery_date_missing`` cuando se quita.
- PDF: fecha en los tres idiomas con la cabecera al máximo, y años de menos de 4 cifras.
"""

import datetime
import io
import re

import pytest
from pypdf import PdfReader

from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog
from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import Invoice, InvoiceStatus
from apps.invoicing.services import InvoicingError
from apps.parties import services as party_services

from ..accounting.helpers import CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE, db_rejects, sql
from .helpers import DAY, draft, issue

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
ONE_DAY = datetime.timedelta(days=1)
DELIVERY = datetime.date(2026, 3, 5)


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
    return re.sub(r"[\s  ]+", " ", text)


def _issued(ctx, delivery=DELIVERY):
    return issue(ctx, draft(ctx, delivery_date=delivery)).invoice


# ------------------------------------------------- inmutabilidad en la emitida: ORM


def test_orm_queryset_update_of_issued_delivery_date_is_rejected_by_database(ctx):
    invoice = _issued(ctx)
    for value in (DELIVERY + ONE_DAY, None):
        assert (
            db_rejects(
                lambda v=value: Invoice.objects.filter(pk=invoice.pk).update(delivery_date=v)
            )
            == CHECK_VIOLATION
        )
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY


def test_orm_save_update_fields_of_issued_delivery_date_is_rejected_by_database(ctx):
    invoice = _issued(ctx)

    def save():
        stale = Invoice.objects.get(pk=invoice.pk)
        stale.delivery_date = datetime.date(2026, 1, 1)
        stale.save(update_fields=["delivery_date"])

    assert db_rejects(save) == CHECK_VIOLATION
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY


# ------------------------------------------------- inmutabilidad en la emitida: SQL


@pytest.mark.parametrize(
    "statement",
    [
        # El mismo valor: el trigger rechaza CUALQUIER UPDATE de una emitida.
        "UPDATE invoicing_invoice SET delivery_date = delivery_date WHERE id = %s",
        "UPDATE invoicing_invoice SET delivery_date = delivery_date + 1 WHERE id = %s",
        "UPDATE invoicing_invoice SET delivery_date = '0001-01-01' WHERE id = %s",
        "UPDATE invoicing_invoice SET delivery_date = '9999-12-31' WHERE id = %s",
        "UPDATE invoicing_invoice SET delivery_date = issue_date WHERE id = %s",
        # Devolver a borrador para editarla después.
        "UPDATE invoicing_invoice SET status = 'draft', delivery_date = NULL WHERE id = %s",
        # Junto a otra columna con permiso de UPDATE (observaciones).
        "UPDATE invoicing_invoice SET notes = 'x', delivery_date = NULL WHERE id = %s",
    ],
)
def test_sql_variants_cannot_touch_delivery_date_of_issued_invoice(ctx, statement):
    invoice = _issued(ctx)
    assert db_rejects(lambda: sql(statement, [invoice.pk])) == CHECK_VIOLATION
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY
    assert invoice.status == InvoiceStatus.ISSUED


def test_bulk_sql_update_over_drafts_and_issued_is_all_or_nothing(ctx):
    """Un UPDATE en bloque que alcanza a una emitida falla entero: tampoco cambia el
    borrador que iba en la misma sentencia."""
    issued = _issued(ctx)
    pending = draft(ctx, delivery_date=DELIVERY)
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_invoice SET delivery_date = '2020-01-01' WHERE id IN (%s, %s)",
                [issued.pk, pending.pk],
            )
        )
        == CHECK_VIOLATION
    )
    for invoice in (issued, pending):
        invoice.refresh_from_db()
        assert invoice.delivery_date == DELIVERY


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE invoicing_invoice DISABLE TRIGGER invoicing_invoice_guard",
        "ALTER TABLE invoicing_invoice DISABLE TRIGGER ALL",
        "ALTER TABLE invoicing_invoice DISABLE TRIGGER USER",
        "SET session_replication_role = replica",
        "ALTER TABLE invoicing_invoice ALTER COLUMN delivery_date DROP NOT NULL",
        "ALTER TABLE invoicing_invoice DROP COLUMN delivery_date",
    ],
)
def test_app_role_cannot_disable_the_guard_or_alter_the_column(ctx, statement):
    assert db_rejects(lambda: sql(statement)) == INSUFFICIENT_PRIVILEGE


def test_sql_cannot_issue_a_draft_by_hand_with_its_own_delivery_date(ctx):
    """Saltarse el servicio: pasar un borrador a emitida por SQL junto con la fecha."""
    pending = draft(ctx, delivery_date=DELIVERY)
    assert (
        db_rejects(
            lambda: sql(
                "UPDATE invoicing_invoice SET status = 'issued', delivery_date = '2000-01-01' "
                "WHERE id = %s",
                [pending.pk],
            )
        )
        is not None
    )
    pending.refresh_from_db()
    assert pending.status == InvoiceStatus.DRAFT and pending.delivery_date == DELIVERY


# --------------------------------------------- servicio: objetos en memoria y tipos raros


def test_service_edit_with_stale_draft_object_after_issue_is_rejected(ctx):
    """El objeto en memoria sigue diciendo «borrador»; el servicio relee y lo rechaza."""
    stale = draft(ctx, delivery_date=DELIVERY)
    issue(ctx, Invoice.objects.get(pk=stale.pk))
    assert stale.status == InvoiceStatus.DRAFT
    with pytest.raises(InvoicingError) as excinfo:
        services.edit_draft(stale, user=ctx.admin, delivery_date=None)
    assert excinfo.value.code == "already_issued"
    assert Invoice.objects.get(pk=stale.pk).delivery_date == DELIVERY


@pytest.mark.parametrize(
    "value",
    ["2026-03-05", 20260305, 1.5, True, b"2026-03-05", ["2026-03-05"], {"d": 1}],
)
def test_service_rejects_non_date_types(ctx, value):
    with pytest.raises(InvoicingError) as excinfo:
        draft(ctx, delivery_date=value)
    assert excinfo.value.code == "invalid_date" and excinfo.value.field == "delivery_date"
    invoice = draft(ctx)
    with pytest.raises(InvoicingError):
        services.edit_draft(invoice, user=ctx.admin, delivery_date=value)
    invoice.refresh_from_db()
    assert invoice.delivery_date is None


def test_service_rejects_aware_datetime(ctx):
    value = datetime.datetime(2026, 3, 5, 23, 30, tzinfo=datetime.UTC)
    with pytest.raises(InvoicingError):
        draft(ctx, delivery_date=value)


# ------------------------------------------------------------ API: valores extremos


@pytest.mark.parametrize("value", ["0001-01-01", "9999-12-31", "2024-02-29", "2000-02-29"])
def test_api_accepts_extreme_but_real_dates(api, scene, value):
    response = api.post(INVOICES, _payload(scene, delivery_date=value), format="json")
    assert response.status_code == 201, response.data
    assert response.data["delivery_date"] == value
    assert api.get(f"{INVOICES}{response.data['id']}/").data["delivery_date"] == value


@pytest.mark.parametrize(
    "value",
    [
        "0000-01-01",
        "10000-01-01",
        "2026-02-29",  # 2026 no es bisiesto
        "1900-02-29",  # 1900 no es bisiesto
        "2026-04-31",
        "2026-13-01",
        "2026-00-10",
        "2026-03-00",
        "-2026-03-05",
        "+2026-03-05",
        " 2026-03-05",
        "2026-03-05 ",
        "2026-03-05\n",
        "2026-03-05T00:00:00",
        "2026-03-05T00:00:00Z",
        "2026-03-05 00:00",
        "2026/03/05",
        "2026.03.05",
        "05-03-2026",
        "２０２６-０３-０５",  # cifras de ancho completo
        "٢٠٢٦-٠٣-٠٥",  # cifras arábigo-índicas
        "2026-03-0٥",
        "2026​-03-05",
        "2026-03-05\x00",
        "2026-W10-4",
        "2026-064",  # ordinal ISO
        "null",
        "today",
        "2026-03-05' OR '1'='1",
        "9" * 10_000,
        True,
        0,
        -1,
        1.5,
        1772668800,  # marca de tiempo
        [],
        ["2026-03-05"],
        {},
        {"year": 2026, "month": 3, "day": 5},
    ],
)
def test_api_rejects_impossible_dates_odd_formats_and_non_strings(api, scene, company_a, value):
    response = api.post(INVOICES, _payload(scene, delivery_date=value), format="json")
    assert response.status_code == 400, response.data
    assert "delivery_date" in response.data
    with company_context(company_a):
        assert not Invoice.objects.exists()


def test_api_edit_with_invalid_value_leaves_draft_untouched(api, scene, company_a):
    pk = api.post(INVOICES, _payload(scene, delivery_date="2026-03-05"), format="json").data["id"]
    for value in ("2026-02-30", "", 0, {"x": 1}, "2026-03-05T10:00"):
        response = api.post(
            f"{INVOICES}{pk}/edit/", {"expected_version": 1, "delivery_date": value}, format="json"
        )
        assert response.status_code == 400, (value, response.data)
    assert api.get(f"{INVOICES}{pk}/").data["delivery_date"] == "2026-03-05"
    with company_context(company_a):
        updates = AuditLog.objects.filter(
            object_type="invoicing.Invoice", object_id=str(pk), action=AuditAction.UPDATE
        )
        assert not updates.exists()


def test_api_form_encoded_body_is_also_validated(api, scene):
    """Un cuerpo de formulario (no JSON) con una fecha imposible no se cuela."""
    response = api.post(
        INVOICES,
        {"customer": scene.customer.pk, "delivery_date": "2026-02-30"},
    )
    assert response.status_code in (400, 415)


def test_api_rejects_delivery_date_as_query_param_trick_on_issue(api, ctx):
    """La emisión exige cuerpo vacío: no se puede colar la fecha al emitir."""
    invoice = draft(ctx, delivery_date=DELIVERY)
    response = api.post(
        f"{INVOICES}{invoice.pk}/issue/", {"delivery_date": "2020-01-01"}, format="json"
    )
    assert response.status_code == 400
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.DRAFT and invoice.delivery_date == DELIVERY


def test_api_edit_of_issued_with_same_value_or_null_is_rejected(api, ctx):
    invoice = _issued(ctx)
    for value in (DELIVERY.isoformat(), None):
        response = api.post(
            f"{INVOICES}{invoice.pk}/edit/",
            {"expected_version": 1, "delivery_date": value},
            format="json",
        )
        assert response.status_code == 400
        assert "already_issued" in str(response.json())
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY


@pytest.mark.parametrize("method", ["put", "patch"])
def test_api_put_and_patch_cannot_change_delivery_date(api, ctx, method):
    invoice = draft(ctx, delivery_date=DELIVERY)
    response = getattr(api, method)(
        f"{INVOICES}{invoice.pk}/", {"delivery_date": "2020-01-01"}, format="json"
    )
    # Sin acción de actualización: se rechaza (denegación por defecto de los roles).
    assert response.status_code in (403, 405)
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY


# ------------------------------------------------------------------------ roles


def test_viewer_cannot_write_delivery_date_but_reads_it(client_for, company_a, ctx, viewer_a):
    invoice = draft(ctx, delivery_date=DELIVERY)
    client = client_for(viewer_a, company_a)
    response = client.post(
        f"{INVOICES}{invoice.pk}/edit/",
        {"expected_version": 1, "delivery_date": "2020-01-01"},
        format="json",
    )
    assert response.status_code == 403
    response = client.post(INVOICES, _payload(ctx, delivery_date="2020-01-01"), format="json")
    assert response.status_code == 403
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY
    assert Invoice.objects.count() == 1
    detail = client.get(f"{INVOICES}{invoice.pk}/").data
    assert detail["delivery_date"] == DELIVERY.isoformat()
    assert detail["delivery_notice"] is None


def test_viewer_service_call_is_rejected(ctx, viewer_a):
    invoice = draft(ctx, delivery_date=DELIVERY)
    with pytest.raises(NotAuthorizedError):
        services.edit_draft(invoice, user=viewer_a, delivery_date=None)
    with pytest.raises(NotAuthorizedError):
        services.create_draft(
            user=viewer_a, customer=ctx.customer, lines=[], delivery_date=DELIVERY
        )
    invoice.refresh_from_db()
    assert invoice.delivery_date == DELIVERY


# ----------------------------------------------------------------- aislamiento


def test_other_company_list_does_not_leak_delivery_date(
    client_for, admin_b, company_b, ctx, scene_b
):
    draft(ctx, delivery_date=DELIVERY)
    other = client_for(admin_b, company_b)
    response = other.get(INVOICES)
    assert response.status_code == 200
    assert "2026-03-05" not in response.content.decode()
    assert response.json()["count"] == 0


def test_other_company_cannot_issue_or_delete_to_freeze_delivery_date(
    client_for, admin_b, company_b, ctx, scene_b
):
    invoice = draft(ctx, delivery_date=DELIVERY)
    other = client_for(admin_b, company_b)
    assert (
        other.post(
            f"{INVOICES}{invoice.pk}/issue/", {"expected_version": 1}, format="json"
        ).status_code
        == 404
    )
    assert other.delete(f"{INVOICES}{invoice.pk}/").status_code == 404
    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.DRAFT and invoice.delivery_date == DELIVERY


def test_sql_from_other_company_context_does_not_see_or_update_the_row(
    company_a, company_b, scene, scene_b
):
    with company_context(company_a):
        invoice = draft(scene, delivery_date=DELIVERY)
    with company_context(company_b):
        assert sql("SELECT delivery_date FROM invoicing_invoice WHERE id = %s", [invoice.pk]) == []
        sql(
            "UPDATE invoicing_invoice SET delivery_date = '2020-01-01' WHERE id = %s",
            [invoice.pk],
        )
        assert sql("SELECT count(*) FROM invoicing_invoice WHERE delivery_date IS NOT NULL") == [
            (0,)
        ]
    with company_context(company_a):
        invoice.refresh_from_db()
        assert invoice.delivery_date == DELIVERY


def test_sql_cannot_move_a_draft_with_delivery_date_to_other_company(
    company_a, company_b, scene, scene_b
):
    with company_context(company_a):
        invoice = draft(scene, delivery_date=DELIVERY)
        assert db_rejects(
            lambda: sql(
                "UPDATE invoicing_invoice SET company_id = %s WHERE id = %s",
                [company_b.pk, invoice.pk],
            )
        ) in (CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE)
        invoice.refresh_from_db()
        assert invoice.company_id == company_a.pk


def test_other_company_drafts_do_not_affect_each_other(
    api, client_for, admin_b, company_b, scene, scene_b
):
    pk_a = api.post(INVOICES, _payload(scene, delivery_date="2026-03-05"), format="json").data["id"]
    other = client_for(admin_b, company_b)
    pk_b = other.post(INVOICES, _payload(scene_b, delivery_date="2026-01-01"), format="json").data[
        "id"
    ]
    assert api.get(f"{INVOICES}{pk_a}/").data["delivery_date"] == "2026-03-05"
    assert other.get(f"{INVOICES}{pk_b}/").data["delivery_date"] == "2026-01-01"
    assert api.get(f"{INVOICES}{pk_b}/").status_code == 404


# ------------------------------------------------------------------ avisos: límites


def _notice(ctx, *, issue_date, delivery_date):
    invoice = draft(ctx, issue_date=issue_date, delivery_date=delivery_date)
    return services.delivery_notice(invoice)


@pytest.mark.parametrize(
    ("issue_date", "delivery_date", "days"),
    [
        # Cambio de año: 16 de diciembre -> 1 de enero = 16 días; 17 -> 1 = 15.
        (datetime.date(2027, 1, 1), datetime.date(2026, 12, 16), 16),
        (datetime.date(2027, 1, 1), datetime.date(2026, 12, 17), None),
        # Bisiesto: 2028-02-14 -> 2028-03-01 = 16 días (29 de febrero cuenta).
        (datetime.date(2028, 3, 1), datetime.date(2028, 2, 14), 16),
        (datetime.date(2028, 3, 1), datetime.date(2028, 2, 15), None),
        # No bisiesto: 2027-02-13 -> 2027-03-01 = 16; 2027-02-14 -> 15.
        (datetime.date(2027, 3, 1), datetime.date(2027, 2, 13), 16),
        (datetime.date(2027, 3, 1), datetime.date(2027, 2, 14), None),
        # 29 de febrero como fecha de entrega.
        (datetime.date(2028, 3, 16), datetime.date(2028, 2, 29), 16),
        (datetime.date(2028, 3, 15), datetime.date(2028, 2, 29), None),
        # Mismo día y entrega posterior (incluso muy posterior): sin aviso.
        (DAY, DAY, None),
        (DAY, DAY + ONE_DAY, None),
        (DAY, datetime.date(9999, 12, 31), None),
        # Extremo inferior.
        (DAY, datetime.date(1, 1, 1), (DAY - datetime.date(1, 1, 1)).days),
    ],
)
def test_late_invoice_limits_by_service(ctx, issue_date, delivery_date, days):
    notice = _notice(ctx, issue_date=issue_date, delivery_date=delivery_date)
    if days is None:
        assert notice is None
    else:
        assert notice is not None and notice.code == "late_invoice"
        assert notice.days == days
        assert f"{days} días" in notice.message
        assert issue_date.isoformat() in notice.message
        assert delivery_date.isoformat() in notice.message
        assert "POR VERIFICAR" in notice.message


def test_draft_without_issue_date_across_new_year_and_leap_day(ctx, monkeypatch):
    today = datetime.date(2028, 1, 1)
    monkeypatch.setattr(services.accounting, "today", lambda: today)
    invoice = draft(ctx, issue_date=None, delivery_date=datetime.date(2027, 12, 16))
    assert services.delivery_notice(invoice).days == 16
    invoice.delivery_date = datetime.date(2027, 12, 17)
    assert services.delivery_notice(invoice) is None
    today = datetime.date(2028, 3, 1)
    monkeypatch.setattr(services.accounting, "today", lambda: today)
    invoice.delivery_date = datetime.date(2028, 2, 14)
    assert services.delivery_notice(invoice).days == 16


def test_removing_delivery_date_switches_notice_to_missing(api, scene):
    pk = api.post(
        INVOICES, _payload(scene, delivery_date=(DAY - 30 * ONE_DAY).isoformat()), format="json"
    ).data["id"]
    assert api.get(f"{INVOICES}{pk}/").data["delivery_notice"]["code"] == "late_invoice"
    api.post(f"{INVOICES}{pk}/edit/", {"expected_version": 1, "delivery_date": None}, format="json")
    detail = api.get(f"{INVOICES}{pk}/").data
    assert detail["delivery_notice"]["code"] == "delivery_date_missing"
    assert detail["delivery_notice"]["days"] is None


def test_issued_notice_is_frozen_and_not_measured_against_today(api, ctx, monkeypatch):
    """En una emitida el aviso se mide con su fecha de emisión, no con hoy: pasar el
    tiempo no cambia el aviso del detalle."""
    invoice = issue(ctx, draft(ctx, delivery_date=DAY - 15 * ONE_DAY)).invoice
    monkeypatch.setattr(services.accounting, "today", lambda: DAY + 365 * ONE_DAY)
    assert api.get(f"{INVOICES}{invoice.pk}/").data["delivery_notice"] is None


def test_extreme_delivery_date_issues_and_audits(api, ctx):
    invoice = draft(ctx, delivery_date=datetime.date(1, 1, 1))
    response = api.post(f"{INVOICES}{invoice.pk}/issue/", {"expected_version": 1}, format="json")
    assert response.status_code == 200, response.data
    assert response.data["warning_codes"] == ["vat_not_included", "late_invoice"]
    assert response.data["delivery_notice"]["days"] == (DAY - datetime.date(1, 1, 1)).days
    log = AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(invoice.pk), action=AuditAction.ISSUE
    )
    assert log.changes["delivery_date"] == "0001-01-01"
    assert log.changes["warning_codes"] == ["vat_not_included", "late_invoice"]


def test_issue_without_delivery_date_audits_null_and_missing_code(ctx):
    invoice = issue(ctx, draft(ctx)).invoice
    log = AuditLog.objects.get(
        object_type="invoicing.Invoice", object_id=str(invoice.pk), action=AuditAction.ISSUE
    )
    assert log.changes["delivery_date"] is None
    assert log.changes["warning_codes"] == ["vat_not_included", "delivery_date_missing"]


# --------------------------------------------------------------------------- PDF


def _max_header(admin, scene):
    words = "AVENIDA DE LA INDEPENDENCIA ESQUINA CON CALLE DEL PRESIDENTE NÚMERO 87 " * 5

    def f(n):
        return words[:n].strip()

    services.update_fiscal_profile(
        user=admin,
        legal_name="W" * 200,
        street_address=f(255),
        city=f(100),
        region=f(100),
        legal_form=f(100),
        trade_register_number=f(50),
        trade_register_place=f(100),
    )
    party_services.edit_party(
        scene.customer, user=admin, name="M" * 200, address="M" * 255, city="M" * 100
    )


def _first_page_bottom(invoice):
    data = printing.printable_invoice(
        Invoice.objects.prefetch_related("lines").get(pk=invoice.pk), show_customer_street=True
    )
    canvas = pdf_layout._NumberedCanvas(io.BytesIO(), page_label=data.texts["page"])
    layout = pdf_layout._Layout(data, canvas)
    layout.start_page(first=True)
    return layout.y, layout.bottom


@pytest.mark.parametrize(
    ("language", "label"),
    [
        ("es", "Fecha de entrega"),
        ("fr", "Date de livraison"),
        ("en", "Delivery date"),
    ],
)
def test_pdf_with_delivery_date_and_longest_names_fits_in_each_language(
    api, ctx, admin_a, language, label
):
    _max_header(admin_a, ctx)
    invoice = issue(ctx, draft(ctx, language=language, delivery_date=DELIVERY)).invoice
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    text = _flat(response.content)
    assert label in text
    assert "05/03/2026" in text
    assert "W" * 200 in re.sub(r"\s+", "", text)
    y, bottom = _first_page_bottom(invoice)
    assert y >= bottom, (y, bottom)


@pytest.mark.parametrize("language", ["es", "fr", "en"])
@pytest.mark.parametrize(
    ("value", "printed"),
    [
        (datetime.date(1, 1, 1), "01/01/0001"),
        (datetime.date(999, 12, 31), "31/12/0999"),
        (datetime.date(9999, 12, 31), "31/12/9999"),
    ],
)
def test_pdf_prints_extreme_years_with_four_digits(api, ctx, language, value, printed):
    """El año va siempre con 4 cifras. ``strftime('%Y')`` no rellena con ceros en
    Linux/glibc (años < 1000 salen «1»); en Windows sí."""
    invoice = draft(ctx, language=language, delivery_date=value)
    response = api.get(f"{INVOICES}{invoice.pk}/pdf/")
    assert response.status_code == 200
    assert printed in _flat(response.content)
    assert printing.date_text(value, language) == printed
