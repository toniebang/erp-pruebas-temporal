"""Justificantes privados de compras. Los nombres originales nunca forman rutas."""

import hashlib
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from PIL import Image
from pypdf import PdfReader
from rest_framework.exceptions import ValidationError

from apps.core import audit
from apps.core.models import AuditAction
from apps.core.permissions import require_company_role
from apps.core.text import has_control_chars, is_visually_blank

from .permissions import MANAGE_PURCHASE_INVOICE_ROLES
from .purchase_models import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS, PurchaseInvoiceAttachment
from .purchase_services import _lock_invoice

TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


def validate_file(upload):
    if not upload or not 0 < upload.size <= MAX_ATTACHMENT_BYTES:
        raise ValidationError({"attachment": "size"})
    name = upload.name
    mime = TYPES.get(Path(name).suffix.lower())
    if (
        not mime
        or len(name) > 180
        or has_control_chars(name)
        or is_visually_blank(Path(name).stem)
        or any(c in name for c in '/\\:*?"<>|')
    ):
        raise ValidationError({"attachment": "name"})
    data = upload.read(MAX_ATTACHMENT_BYTES + 1)
    if len(data) != upload.size:
        raise ValidationError({"attachment": "size"})
    # Leer la estructura del documento, sin confiar en Content-Type ni en la extensión.
    try:
        if mime == "application/pdf":
            if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
                raise ValueError
            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted or not reader.pages or reader.pages[0]["/Type"] != "/Page":
                raise ValueError
        else:
            fmt = "PNG" if mime == "image/png" else "JPEG"
            with Image.open(BytesIO(data), formats=[fmt]) as image:
                if image.width * image.height > 40_000_000 or getattr(image, "is_animated", False):
                    raise ValueError
                image.verify()
            with Image.open(BytesIO(data), formats=[fmt]) as image:
                image.load()
    except Exception as exc:
        # Los lectores pueden lanzar excepciones de bajo nivel con datos truncados.
        raise ValidationError({"attachment": "invalid"}) from exc
    return name, mime, data


def path_for(item):
    return Path(settings.PURCHASE_ATTACHMENT_ROOT) / str(item.company_id) / item.storage_key.hex


def metadata(item):
    return {
        "id": str(item.pk),
        "filename": item.filename,
        "size": item.size,
        "content_type": item.content_type,
        "created_at": item.created_at.isoformat(),
    }


def record(item, user, action):
    audit.record(
        action=action,
        obj=item,
        user=user,
        changes={
            **metadata(item),
            "invoice_id": item.original_invoice_id,
            "sha256": item.sha256,
        },
    )


def active(invoice):
    return PurchaseInvoiceAttachment.objects.filter(invoice=invoice, deleted_at=None).order_by("id")


@transaction.atomic
def add(invoice, upload, user):
    require_company_role(user, MANAGE_PURCHASE_INVOICE_ROLES)
    name, mime, data = validate_file(upload)
    invoice = _lock_invoice(invoice)
    used = set(active(invoice).values_list("slot", flat=True))
    slot = next((n for n in range(1, MAX_ATTACHMENTS + 1) if n not in used), None)
    if not slot:
        raise ValidationError({"attachment": "limit"})
    item = PurchaseInvoiceAttachment.objects.create(
        invoice=invoice,
        original_invoice_id=invoice.pk,
        slot=slot,
        created_by=user,
        filename=name,
        content_type=mime,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    record(item, user, AuditAction.CREATE)
    path = path_for(item)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stream = path.open("xb")
    try:
        with stream:
            stream.write(data)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return item


def mark_deleted(item, user):
    item.deleted_at = timezone.now()
    item.deleted_by = user
    item.save(update_fields=["deleted_at", "deleted_by"])
    record(item, user, AuditAction.DELETE)


@transaction.atomic
def remove(invoice, pk, user):
    require_company_role(user, MANAGE_PURCHASE_INVOICE_ROLES)
    item = active(_lock_invoice(invoice)).filter(pk=pk).first()
    if not item:
        raise Http404
    mark_deleted(item, user)


def download(invoice, pk, user):
    require_company_role(user, MANAGE_PURCHASE_INVOICE_ROLES)
    item = active(invoice).filter(pk=pk).first()
    if not item:
        raise Http404
    try:
        data = path_for(item).read_bytes()
    except FileNotFoundError as exc:
        raise Http404 from exc
    if hashlib.sha256(data).hexdigest() != item.sha256:
        raise OSError("El contenido del adjunto no coincide con su huella.")
    response = HttpResponse(data, content_type=item.content_type)
    response["Content-Disposition"] = content_disposition_header(True, item.filename)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox"
    return response
