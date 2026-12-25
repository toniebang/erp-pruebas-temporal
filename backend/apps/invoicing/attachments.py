"""Justificantes privados de compras. Los nombres originales nunca forman rutas."""

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core import audit
from apps.core.files import download_response, metadata, store, stored_fields, validate_file
from apps.core.models import AuditAction
from apps.core.permissions import require_company_role

from .permissions import MANAGE_PURCHASE_INVOICE_ROLES
from .purchase_models import MAX_ATTACHMENTS, PurchaseInvoiceAttachment
from .purchase_services import _lock_invoice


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
        **stored_fields(name, mime, data),
    )
    record(item, user, AuditAction.CREATE)
    store(item, data)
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
    return download_response(item)
