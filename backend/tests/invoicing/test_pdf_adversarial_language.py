"""Pruebas adversariales del idioma de la factura de venta y del determinismo del PDF:
cambios en borrador, intentos tras emitir (API, servicio, SQL), valores y tipos
inválidos, independencia del idioma de quien lo pide; mismos bytes en otro proceso,
con otra semilla de hash, otra hora y otra zona horaria; borrador sin fecha."""

import datetime
import io
import os
import pickle
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.db import connection, transaction
from django.utils import timezone
from pypdf import PdfReader

from apps.core.tenancy import company_context
from apps.invoicing import pdf_layout, printing, services
from apps.invoicing.models import Invoice, InvoiceLanguage
from apps.invoicing.services import InvoicingError

from ..accounting.helpers import CHECK_VIOLATION, db_rejects, sql
from .helpers import DAY, draft, issue, ln

pytestmark = pytest.mark.django_db

INVOICES = "/api/invoicing/invoices/"
BACKEND = Path(__file__).resolve().parents[2]


def _flat(content: bytes) -> str:
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(content)).pages)
    return re.sub(r"[\s  ]+", " ", text)


@pytest.fixture
def admin_api(client_for, admin_a, company_a):
    return client_for(admin_a, company_a)


# -------------------------------------------------------------------- idioma: API


def test_language_toggle_in_draft_changes_pdf(admin_api, scene):
    response = admin_api.post(
        INVOICES, {"customer": scene.customer.pk, "lines": [], "language": "fr"}, format="json"
    )
    pk = response.data["id"]
    assert "FACTURA / FACTURE" in _flat(admin_api.get(f"{INVOICES}{pk}/pdf/").content)
    # P33: siempre en español; "fr" y "en" añaden el segundo idioma.
    version = response.data["version"]
    for language, title in (
        ("es", "FACTURA"),
        ("en", "FACTURA / INVOICE"),
        ("fr", "FACTURA / FACTURE"),
        ("es", "FACTURA"),
    ):
        response = admin_api.post(
            f"{INVOICES}{pk}/edit/",
            {"expected_version": version, "language": language},
            format="json",
        )
        assert response.status_code == 200
        version = response.data["version"]
        flat = _flat(admin_api.get(f"{INVOICES}{pk}/pdf/").content)
        assert title in flat and "BORRADOR" in flat
        if language == "en":
            assert "DRAFT" in flat and "VAT not included" in flat
            assert "Total sin IVA / Total excluding VAT" in flat
        assert ("BROUILLON" in flat) == (language == "fr")
        assert ("DRAFT" in flat) == (language == "en")


@pytest.mark.parametrize(
    "bad",
    ["FR", "Fr", " fr", "fr ", "fr\u0000", "français", "es-ES", "e", True, 1.5, {"v": "fr"}, []],
)
def test_invalid_language_values_rejected_by_api(admin_api, scene, bad):
    payload = {"customer": scene.customer.pk, "lines": [], "language": bad}
    response = admin_api.post(INVOICES, payload, format="json")
    assert response.status_code == 400, response.data
    assert "language" in response.data


def test_language_null_on_create_is_rejected(admin_api, scene):
    payload = {"customer": scene.customer.pk, "lines": [], "language": None}
    assert admin_api.post(INVOICES, payload, format="json").status_code == 400


def test_language_change_after_issue_rejected_by_api(admin_api, scene, company_a):
    response = admin_api.post(
        INVOICES,
        {
            "customer": scene.customer.pk,
            "issue_date": DAY.isoformat(),
            "lines": [{"description": "X", "quantity": "1", "unit_price": "100"}],
        },
        format="json",
    )
    pk = response.data["id"]
    assert (
        admin_api.post(f"{INVOICES}{pk}/issue/", {"expected_version": 1}, format="json").status_code
        == 200
    )
    before = admin_api.get(f"{INVOICES}{pk}/pdf/").content
    response = admin_api.post(
        f"{INVOICES}{pk}/edit/", {"expected_version": 1, "language": "fr"}, format="json"
    )
    assert response.status_code in (400, 409)
    with company_context(company_a):
        assert Invoice.objects.get(pk=pk).language == "es"
    assert admin_api.get(f"{INVOICES}{pk}/pdf/").content == before


def test_viewer_cannot_change_language(client_for, viewer_a, company_a, scene):
    with company_context(company_a):
        invoice = draft(scene)
    client = client_for(viewer_a, company_a)
    response = client.post(
        f"{INVOICES}{invoice.pk}/edit/", {"expected_version": 1, "language": "fr"}, format="json"
    )
    assert response.status_code == 403
    with company_context(company_a):
        assert Invoice.objects.get(pk=invoice.pk).language == "es"


def test_pdf_language_ignores_requester_language(admin_api, company_a, scene):
    """El idioma es el de la factura, no el de quien lo pide (Accept-Language)."""
    with company_context(company_a):
        es_invoice = draft(scene)
        fr_invoice = draft(scene, language="fr")
    es = admin_api.get(f"{INVOICES}{es_invoice.pk}/pdf/", HTTP_ACCEPT_LANGUAGE="fr").content
    fr = admin_api.get(f"{INVOICES}{fr_invoice.pk}/pdf/", HTTP_ACCEPT_LANGUAGE="es").content
    assert "FACTURA" in _flat(es) and "FACTURE" not in _flat(es)
    assert "FACTURE" in _flat(fr)
    assert es == admin_api.get(f"{INVOICES}{es_invoice.pk}/pdf/").content


# -------------------------------------------------------------- idioma: servicio


@pytest.mark.parametrize("bad", [b"fr", "FR", " es", None, 0, ["fr"], "pt"])
def test_service_edit_rejects_invalid_language(company_a, scene, admin_a, bad):
    with company_context(company_a):
        invoice = draft(scene)
        with pytest.raises(InvoicingError, match="idioma"):
            services.edit_draft(invoice, user=admin_a, language=bad)
        assert Invoice.objects.get(pk=invoice.pk).language == "es"


def test_service_accepts_enum_member(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, language=InvoiceLanguage.FR)
        assert Invoice.objects.get(pk=invoice.pk).language == "fr"
        services.edit_draft(invoice, user=admin_a, language=InvoiceLanguage.ES)
        assert Invoice.objects.get(pk=invoice.pk).language == "es"


def test_service_edit_language_keeps_lines_and_total(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = draft(scene, [ln("A", quantity="3", price="70", discount="10")])
        total = invoice.total
        services.edit_draft(invoice, user=admin_a, language="fr")
        fresh = Invoice.objects.get(pk=invoice.pk)
        assert fresh.total == total
        assert [line.description for line in fresh.lines.all()] == ["A"]


def test_issued_language_service_and_same_value(company_a, scene, admin_a):
    with company_context(company_a):
        invoice = issue(scene, draft(scene, language="fr")).invoice
        for value in ("es", "fr", "en"):
            with pytest.raises(InvoicingError):
                services.edit_draft(invoice, user=admin_a, language=value)
        assert Invoice.objects.get(pk=invoice.pk).language == "fr"


# ------------------------------------------------------------------ idioma: SQL


def test_sql_language_on_issued_rejected_even_same_value(company_a, scene):
    with company_context(company_a):
        invoice = issue(scene, draft(scene)).invoice
        assert (
            db_rejects(
                lambda: sql(
                    "UPDATE invoicing_invoice SET language = 'es' WHERE id = %s", [invoice.pk]
                )
            )
            == CHECK_VIOLATION
        )


@pytest.mark.parametrize(
    ("value", "sqlstate"),
    [
        ("FR", CHECK_VIOLATION),
        ("", CHECK_VIOLATION),
        ("f", CHECK_VIOLATION),
        ("frx", "22001"),
        (None, "23502"),
    ],
)
def test_sql_invalid_language_on_draft(company_a, scene, value, sqlstate):
    with company_context(company_a):
        invoice = draft(scene)
        assert (
            db_rejects(
                lambda: sql(
                    "UPDATE invoicing_invoice SET language = %s WHERE id = %s", [value, invoice.pk]
                )
            )
            == sqlstate
        )


def test_sql_trailing_space_is_trimmed_by_varchar(company_a, scene):
    """'fr ' cabe en varchar(2) (Postgres recorta los espacios sobrantes): queda 'fr',
    un valor válido; no es un idioma nuevo."""
    with company_context(company_a):
        invoice = draft(scene)
        sql("UPDATE invoicing_invoice SET language = 'fr ' WHERE id = %s", [invoice.pk])
        assert Invoice.objects.get(pk=invoice.pk).language == "fr"


def test_sql_cannot_touch_other_company_language(company_a, company_b, scene_b):
    """RLS: desde la empresa A un UPDATE del idioma de una factura de B no afecta a
    ninguna fila."""
    with company_context(company_b):
        foreign = draft(scene_b)
    with company_context(company_a), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("UPDATE invoicing_invoice SET language = 'fr' WHERE id = %s", [foreign.pk])
        assert cursor.rowcount == 0
    with company_context(company_b):
        assert Invoice.objects.get(pk=foreign.pk).language == "es"


# ------------------------------------------------------------------ determinismo


CHILD = r"""
import os, pickle, sys, time
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
time.time = lambda: 4102444800.0  # 2100-01-01: otra hora
import django
django.setup()
from apps.invoicing.pdf_layout import render_invoice_pdf
data = pickle.load(open(sys.argv[1], "rb"))
sys.stdout.buffer.write(render_invoice_pdf(data))
"""


@pytest.mark.slow
def test_same_bytes_in_another_process_hash_seed_time_and_zone(company_a, scene, admin_a, tmp_path):
    """Mismos datos -> mismos bytes en otro proceso (otra semilla de hash, otra zona
    horaria del sistema y otro reloj)."""
    with company_context(company_a):
        invoice = issue(scene, draft(scene, [ln("Línea ñ €")], language="fr")).invoice
        data = printing.printable_invoice(
            Invoice.objects.prefetch_related("lines").get(pk=invoice.pk),
            show_customer_street=True,
        )
    here = pdf_layout.render_invoice_pdf(data)
    blob = tmp_path / "data.pickle"
    blob.write_bytes(pickle.dumps(data))
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    for seed, tz in (("1", "Pacific/Kiritimati"), ("12345", "America/Los_Angeles")):
        env = {**os.environ, "PYTHONHASHSEED": seed, "TZ": tz}
        result = subprocess.run(  # noqa: S603
            [sys.executable, str(script), str(blob)],
            cwd=BACKEND,
            env=env,
            capture_output=True,
            timeout=120,
            check=False,
        )
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        assert result.stdout == here


def test_same_bytes_with_other_active_timezone_and_clock(company_a, scene, admin_a, monkeypatch):
    with company_context(company_a):
        invoice = issue(scene, draft(scene)).invoice
        first = printing.invoice_pdf(invoice, user=admin_a).content
        later = timezone.now() + datetime.timedelta(days=400, hours=13)
        monkeypatch.setattr(timezone, "now", lambda: later)
        with timezone.override("Pacific/Kiritimati"):
            second = printing.invoice_pdf(Invoice.objects.get(pk=invoice.pk), user=admin_a).content
    assert first == second


def test_draft_without_date_metadata_uses_malabo_day_of_creation(company_a, scene):
    """Borrador sin fecha: fecha de los metadatos = día de creación en Malabo (UTC+1),
    no en UTC ni en la zona activa."""
    with company_context(company_a):
        invoice = Invoice.objects.prefetch_related("lines").get(pk=draft(scene, issue_date=None).pk)
        invoice.created_at = datetime.datetime(2026, 3, 10, 23, 30, tzinfo=datetime.UTC)
        with timezone.override("America/Los_Angeles"):
            data = printing.printable_invoice(invoice, show_customer_street=True)
    assert data.metadata_date == datetime.date(2026, 3, 11)
    meta = PdfReader(io.BytesIO(pdf_layout.render_invoice_pdf(data))).metadata
    assert meta["/CreationDate"].startswith("D:20260311000000")
    assert data.issue_date == "Se fija al emitir"


def test_draft_without_date_is_stable_across_requests(client_for, admin_a, company_a, scene):
    with company_context(company_a):
        invoice = draft(scene, issue_date=None)
    client = client_for(admin_a, company_a)
    first = client.get(f"{INVOICES}{invoice.pk}/pdf/").content
    assert client.get(f"{INVOICES}{invoice.pk}/pdf/").content == first


def test_admin_and_accountant_get_identical_bytes(
    client_for, admin_a, accountant_a, company_a, scene
):
    """El PDF no depende de quién lo pide (salvo la calle del cliente para el lector):
    ningún nombre de usuario ni hora en el documento."""
    with company_context(company_a):
        invoice = issue(scene, draft(scene)).invoice
    a = client_for(admin_a, company_a).get(f"{INVOICES}{invoice.pk}/pdf/").content
    b = client_for(accountant_a, company_a).get(f"{INVOICES}{invoice.pk}/pdf/").content
    assert a == b
    assert b"admin.a@example.com" not in a


def test_pdf_has_no_random_document_id_between_two_invoices(company_a, scene, admin_a):
    """Dos facturas distintas dan PDF distintos (el ID del documento es un resumen del
    contenido, no una constante que haga colisionar documentos)."""
    with company_context(company_a):
        one = issue(scene, draft(scene, [ln("Uno")])).invoice
        two = issue(scene, draft(scene, [ln("Dos")])).invoice
        a = printing.invoice_pdf(one, user=admin_a).content
        b = printing.invoice_pdf(two, user=admin_a).content
    ids_a = re.findall(rb"/ID\s*\[\s*<([0-9a-fA-F]+)>", a)
    ids_b = re.findall(rb"/ID\s*\[\s*<([0-9a-fA-F]+)>", b)
    assert a != b
    if ids_a and ids_b:
        assert ids_a != ids_b


def test_internal_notes_change_does_not_change_pdf(company_a, scene, admin_a):
    """Cambiar solo las observaciones internas (no impresas, D-087) no cambia el PDF."""
    with company_context(company_a):
        invoice = draft(scene)
        before = printing.invoice_pdf(invoice, user=admin_a).content
        services.edit_draft(invoice, user=admin_a, notes="otra nota interna")
        after = printing.invoice_pdf(Invoice.objects.get(pk=invoice.pk), user=admin_a).content
    assert before == after
