from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from pypdf import PdfWriter

from apps.core.models import AuditLog
from apps.core.tenancy import company_context
from apps.invoicing.models import PurchaseInvoiceAttachment
from apps.invoicing.purchase_models import MAX_ATTACHMENT_BYTES

from .purchase_helpers import pdraft

pytestmark = pytest.mark.django_db


def picture(fmt="PNG"):
    stream = BytesIO()
    Image.new("RGB", (5, 5), "blue").save(stream, format=fmt)
    return stream.getvalue()


def pdf():
    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(stream)
    return stream.getvalue()


@pytest.fixture
def url(settings, tmp_path, company_a, pscene):
    settings.PURCHASE_ATTACHMENT_ROOT = tmp_path
    with company_context(company_a):
        invoice = pdraft(pscene)
    return f"/api/invoicing/purchase-invoices/{invoice.pk}/attachments/"


def post(api, url, name="café.png", data=None):
    file = SimpleUploadedFile(name, picture() if data is None else data, "application/octet-stream")
    return api.post(url, {"file": file}, format="multipart")


@pytest.mark.parametrize("registered", [True, False])
def test_round_trip(url, client_for, company_a, admin_a, accountant_a, registered, tmp_path):
    api = client_for(admin_a, company_a)
    other = client_for(accountant_a, company_a)
    if registered:
        assert (
            api.post(
                url.replace("attachments/", "register/"), {"expected_version": 1}, format="json"
            ).status_code
            == 200
        )
    assert api.get(url).data == []
    upload = post(api, url)
    assert upload.status_code == 201, upload.data
    assert upload.data["content_type"] == "image/png"
    assert upload.data["filename"] == "café.png" and "storage_key" not in upload.data
    assert other.get(url).data == [upload.data]
    detail = url + upload.data["id"] + "/"
    response = other.get(detail)
    assert response.status_code == 200 and response.content == picture()
    assert response["Content-Disposition"].startswith("attachment;")
    assert "no-store" in response["Cache-Control"]
    assert other.delete(detail).status_code == 204
    assert api.get(url).data == []
    assert api.get(detail).status_code == api.delete(detail).status_code == 404
    with company_context(company_a):
        item = PurchaseInvoiceAttachment.objects.get()
        assert item.deleted_by_id == accountant_a.id and item.deleted_at
        assert (tmp_path / str(company_a.pk) / item.storage_key.hex).read_bytes() == picture()
        logs = AuditLog.objects.filter(
            object_type=item._meta.label, object_id=str(item.pk)
        ).order_by("id")
        assert list(logs.values_list("action", "user_id")) == [
            ("create", admin_a.pk),
            ("delete", accountant_a.pk),
        ]
        assert logs.first().changes["sha256"] == item.sha256


def test_limit_and_delete_draft(url, client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    one = post(api, url, "scan.jpg", picture("JPEG"))
    assert one.status_code == 201, one.data
    for n in range(4):
        assert post(api, url, f"{n}.pdf", pdf()).status_code == 201
    assert post(api, url).data["attachment"] == "limit"
    assert api.delete(url + one.data["id"] + "/").status_code == 204
    assert post(api, url).status_code == 201
    invoice_url = url.removesuffix("attachments/")
    assert api.delete(invoice_url, {"expected_version": 1}, format="json").status_code == 204
    with company_context(company_a):
        assert (
            PurchaseInvoiceAttachment.objects.filter(invoice=None, deleted_at__isnull=False).count()
            == 6
        )
        assert (
            AuditLog.objects.filter(
                object_type="invoicing.PurchaseInvoiceAttachment", action="delete"
            ).count()
            == 6
        )


def test_private(url, client_for, admin_a, company_a, viewer_a, admin_b, company_b, pscene):
    api = client_for(admin_a, company_a)
    pk = post(api, url).data["id"]
    viewer = client_for(viewer_a, company_a)
    foreign = client_for(admin_b, company_b)
    for client, status in [(viewer, 403), (foreign, 404)]:
        assert client.get(url).status_code == status
        assert post(client, url).status_code == status
        assert client.get(url + pk + "/").status_code == status
        assert client.delete(url + pk + "/").status_code == status
    with company_context(company_b):
        assert not PurchaseInvoiceAttachment.objects.exists()
    with company_context(company_a):
        second = pdraft(pscene, number="other")
    wrong = f"/api/invoicing/purchase-invoices/{second.pk}/attachments/{pk}/"
    assert api.get(wrong).status_code == api.delete(wrong).status_code == 404


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("x.pdf", b"%PDF-1.7\ninvalid\n%%EOF"),
        ("x.jpg", picture()),
        ("x.png", picture()[:20]),
        ("x.exe", pdf()),
        ("x.pdf", b""),
        ("x.png", b"a" * (MAX_ATTACHMENT_BYTES + 1)),
        ("x\u3164png.png", picture()),
    ],
    ids=["fake-pdf", "mismatch", "truncated", "extension", "empty", "oversize", "filler"],
)
def test_rejected(url, client_for, admin_a, company_a, name, data, tmp_path):
    api = client_for(admin_a, company_a)
    assert post(api, url, name, data).status_code == 400
    assert api.get(url).data == []
    assert not list(tmp_path.iterdir())


def test_multipart_sanitizes_name(url, client_for, admin_a, company_a):
    api = client_for(admin_a, company_a)
    response = post(api, url, "x\u202epng.png")
    assert response.status_code == 201 and response.data["filename"] == "xpng.png"
    assert (
        api.post(
            url,
            {
                "file": [
                    SimpleUploadedFile("a.png", picture()),
                    SimpleUploadedFile("b.png", picture()),
                ]
            },
            format="multipart",
        ).status_code
        == 400
    )
    assert len(api.get(url).data) == 1


def test_storage_failure_rolls_back(url, client_for, admin_a, company_a, settings, tmp_path):
    api = client_for(admin_a, company_a)
    unavailable = tmp_path / "unavailable"
    unavailable.write_bytes(b"blocked")
    settings.PURCHASE_ATTACHMENT_ROOT = unavailable
    assert post(api, url).status_code == 500
    assert api.get(url).data == []
    with company_context(company_a):
        assert not AuditLog.objects.filter(
            object_type="invoicing.PurchaseInvoiceAttachment"
        ).exists()
