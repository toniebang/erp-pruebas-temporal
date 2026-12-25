"""API de facturas de compra (``/api/invoicing/``), función 6b. Mismo diseño que la de
venta (``apps.invoicing.views``):

- ``purchase-invoices/``: ``GET`` lista (filtros ``search``, ``status``, ``supplier``,
  ``date_from``, ``date_to`` sobre la fecha de registro; paginada) y detalle con líneas: todos los
  roles, con límite de lectura propio (ámbito ``purchase_invoice_read``, tasa
  ``INVOICE_READ_THROTTLE_RATE``). ``POST`` crear borrador, ``POST {id}/edit/``,
  ``DELETE {id}/`` (solo borradores) y ``POST {id}/register/``: administrador y
  contador. Crear y registrar admiten ``Idempotency-Key``. Crear, editar, consultar el
  borrador y registrar devuelven ``warnings`` y ``warning_codes``. En el registro el
  aviso del IVA es el primero. ``POST preview/`` solo calcula importes.
  Concurrencia optimista como en ventas: ``version`` en lista y detalle;
  ``expected_version`` obligatoria en ``edit``, ``register`` y ``DELETE``;
  409 ``version_conflict`` con ``current_version`` si no coincide. Los adjuntos no
  cambian la versión (se añaden o retiran uno a uno; no sobrescriben el borrador).
- ``purchase-settings/``: ``GET`` todos los roles (límite de lectura ámbito
  ``purchasing_config_read``, tasa ``INVOICING_CONFIG_READ_THROTTLE_RATE``); ``POST``
  administrador y contador.
- ``reports/received-invoices/``: libro registro de facturas recibidas (informe
  interno con control de cuadre; todos los roles; límite de informes).

Sin PUT ni PATCH; lo no mapeado -> 403. Escrituras con el límite de escrituras. El
lector no ve la dirección del proveedor, las observaciones ni los emails internos.
"""

from django.db.models import F, Prefetch, Q
from django.urls import reverse as url_reverse
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.accounting.report_views import ReportView, _page, _period, _snapshot
from apps.accounting.reports import format_amount
from apps.accounting.services import MAX_AMOUNT
from apps.core import idempotency
from apps.core.api import CompanyScopedMixin
from apps.core.fields import EmptyBodySerializer, NoQueryParamsSerializer
from apps.core.permissions import can_see_internal_user_emails
from apps.core.throttling import CompanyReadThrottle, WriteThrottleMixin

from . import attachments, edit_locks, permissions, purchase_reports
from . import purchase_services as services
from .purchase_models import (
    DEFAULT_EXPENSE_PREFIXES,
    EXCLUDED_EXPENSE_PATTERN,
    EXCLUDED_EXPENSE_PREFIXES,
    MAX_ATTACHMENT_BYTES,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseInvoiceStatus,
    PurchasingSettings,
    expense_rule_text,
    payable_rule_text,
)
from .purchase_serializers import (
    PurchaseBookParamsSerializer,
    PurchaseDeleteSerializer,
    PurchaseInvoiceCreateSerializer,
    PurchaseInvoiceEditSerializer,
    PurchaseInvoiceFilterSerializer,
    PurchaseInvoiceInternalListSerializer,
    PurchaseInvoiceSerializer,
    PurchasePreviewSerializer,
    PurchaseRegisterSerializer,
    PurchasingSettingsWriteSerializer,
    purchase_invoice_detail_serializer_class,
)
from .serializers import BOOK_MAX_PAGE_SIZE
from .views import _ref, _SingletonView


def _warnings(notices):
    return {
        "warnings": [item.message for item in notices],
        "warning_codes": [item.code for item in notices],
    }


class PurchaseInvoiceViewSet(
    edit_locks.EditLockMixin,
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    action_roles = {
        "attachments": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "upload_attachment": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "download_attachment": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "remove_attachment": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "preview": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "create": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "edit": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "edit_lock": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "destroy": permissions.MANAGE_PURCHASE_INVOICE_ROLES,
        "register": permissions.REGISTER_PURCHASE_INVOICE_ROLES,
    }
    write_actions = frozenset(
        {
            "preview",
            "create",
            "edit",
            "edit_lock",
            "destroy",
            "register",
            "upload_attachment",
            "remove_attachment",
        }
    )

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.action in ("list", "retrieve", "attachments", "download_attachment"):
            throttles.append(
                CompanyReadThrottle("purchase_invoice_read", "INVOICE_READ_THROTTLE_RATE")
            )
        return throttles

    def get_serializer_class(self):
        if self.action == "list":
            if can_see_internal_user_emails(self.request.membership.role):
                return PurchaseInvoiceInternalListSerializer
            return PurchaseInvoiceSerializer
        return purchase_invoice_detail_serializer_class(self.request.membership.role)

    def get_queryset(self):
        qs = PurchaseInvoice.objects.select_related("supplier", "journal_entry__journal").order_by(
            F("registration_date").desc(nulls_first=True), "-id"
        )
        if self.action != "list":
            NoQueryParamsSerializer(data=self.request.query_params).is_valid(raise_exception=True)
            return qs.select_related("created_by", "registered_by").prefetch_related(
                Prefetch("lines", queryset=PurchaseInvoiceLine.objects.select_related("account"))
            )
        if can_see_internal_user_emails(self.request.membership.role):
            qs = qs.select_related("created_by", "registered_by")
        filters = PurchaseInvoiceFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        data = filters.validated_data
        if "search" in data:
            term = data["search"]
            # La búsqueda debe respetar los mismos datos históricos que la lista.
            qs = qs.filter(
                Q(number__icontains=term)
                | Q(supplier_invoice_number__icontains=term)
                | Q(status=PurchaseInvoiceStatus.DRAFT, supplier__name__icontains=term)
                | Q(status=PurchaseInvoiceStatus.REGISTERED, supplier_name__icontains=term)
            )
        if "status" in data:
            qs = qs.filter(status=data["status"])
        if "supplier" in data:
            qs = qs.filter(supplier_id=data["supplier"])
        if "date_from" in data:
            qs = qs.filter(registration_date__gte=data["date_from"])
        if "date_to" in data:
            qs = qs.filter(registration_date__lte=data["date_to"])
        return qs

    def _detail(self, invoice, status_code=status.HTTP_200_OK, extra=None):
        invoice = self.get_queryset().get(pk=invoice.pk)
        data = self.get_serializer_class()(invoice).data
        if extra:
            data = {**data, **extra}
        return Response(data, status=status_code)

    def retrieve(self, request, *args, **kwargs):
        invoice = self.get_object()
        data = self.get_serializer(invoice).data
        if invoice.status == PurchaseInvoiceStatus.DRAFT:
            data.update(_warnings(services.draft_notices(invoice)))
        return Response(data)

    @action(detail=False, methods=["post"])
    def preview(self, request):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        data = PurchasePreviewSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        currency, amounts, total = services.preview_purchase(
            data.validated_data["lines"], user=request.user
        )
        return Response(
            {
                "currency": currency,
                "amounts": [format_amount(value, currency) for value in amounts],
                "total": format_amount(total, currency),
            }
        )

    def create(self, request):
        return idempotency.run(
            request,
            endpoint=f"POST {url_reverse('purchase-invoice-list')}",
            handler=lambda: self._create(request),
        )

    def _create(self, request):
        data = PurchaseInvoiceCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        invoice = services.create_purchase_draft(**data.validated_data, user=request.user)
        return self._detail(
            invoice,
            status.HTTP_201_CREATED,
            extra=_warnings(services.draft_notices(invoice)),
        )

    @action(detail=True, methods=["post"])
    def edit(self, request, pk=None):
        invoice = self.get_object()  # 404 si no es de la empresa activa
        data = PurchaseInvoiceEditSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        token = request.headers.get("X-Edit-Lock")
        invoice = services.edit_purchase_draft(
            invoice, **data.validated_data, user=request.user, edit_token=token
        )
        if token:
            edit_locks.release(invoice, request.user, token)
        return self._detail(invoice, extra=_warnings(services.draft_notices(invoice)))

    @action(detail=True, methods=["get"], parser_classes=[MultiPartParser])
    def attachments(self, request, pk=None):
        invoice = self.get_object()
        return Response(
            [attachments.metadata(item) for item in attachments.active(invoice)],
            headers={"Cache-Control": "private, no-store"},
        )

    @attachments.mapping.post
    def upload_attachment(self, request, pk=None):
        invoice = self.get_object()
        # Límite previo a la lectura, con margen para la envoltura multipart.
        length = request.META.get("CONTENT_LENGTH", "")
        if not length.isdigit() or not 0 < int(length) <= MAX_ATTACHMENT_BYTES + 65536:
            raise ValidationError({"attachment": "size"})
        if (
            set(request.data) != {"file"}
            or len(request.data.getlist("file")) != 1
            or "file" not in request.FILES
        ):
            raise ValidationError({"attachment": "invalid"})
        item = attachments.add(invoice, request.FILES["file"], request.user)
        return Response(attachments.metadata(item), status=status.HTTP_201_CREATED)

    @action(
        detail=True, methods=["get"], url_path="attachments/(?P<attachment_id>[1-9][0-9]{0,18})"
    )
    def download_attachment(self, request, pk=None, attachment_id=None):
        return attachments.download(self.get_object(), attachment_id, request.user)

    @download_attachment.mapping.delete
    def remove_attachment(self, request, pk=None, attachment_id=None):
        invoice = self.get_object()
        EmptyBodySerializer(data=request.data).is_valid(raise_exception=True)
        attachments.remove(invoice, attachment_id, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def destroy(self, request, pk=None):
        invoice = self.get_object()
        data = PurchaseDeleteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.delete_purchase_draft(invoice, user=request.user, **data.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def register(self, request, pk=None):
        invoice = self.get_object()
        endpoint = f"POST {url_reverse('purchase-invoice-register', kwargs={'pk': invoice.pk})}"
        return idempotency.run(
            request, endpoint=endpoint, handler=lambda: self._register(request, invoice)
        )

    def _register(self, request, invoice):
        data = PurchaseRegisterSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        result = services.register_purchase_invoice(
            invoice, user=request.user, **data.validated_data
        )
        return self._detail(result.invoice, extra=_warnings(result.notices))


class PurchasingSettingsView(_SingletonView):
    action_roles = {
        "get": permissions.READ_ROLES,
        "post": permissions.MANAGE_PURCHASING_SETTINGS_ROLES,
    }

    read_throttle_scope = "purchasing_config_read"

    def represent(self) -> dict:
        settings = PurchasingSettings.objects.select_related(
            "purchase_journal", "payable_account", "default_expense_account", "updated_by"
        ).first()
        get = (lambda name: getattr(settings, name)) if settings else (lambda name: None)
        prefixes = list(settings.extra_expense_prefixes) if settings else []
        data = {
            "purchase_journal": _ref(get("purchase_journal"), "pk"),
            "purchase_journal_code": _ref(get("purchase_journal")),
            "payable_account": _ref(get("payable_account"), "pk"),
            "payable_account_code": _ref(get("payable_account")),
            "default_expense_account": _ref(get("default_expense_account"), "pk"),
            "default_expense_account_code": _ref(get("default_expense_account")),
            "extra_expense_prefixes": prefixes,
            # Regla de gastos: 60-63 salvo 603/609/60x9/619, más los prefijos adicionales;
            # nunca 68 ni 69 (POR VERIFICAR con el plan SYSCOHADA).
            "expense_rule": expense_rule_text(prefixes),
            "expense_rule_data": {
                "allowed_prefixes": [*DEFAULT_EXPENSE_PREFIXES, *prefixes],
                "excluded_prefixes": list(EXCLUDED_EXPENSE_PREFIXES),
                "excluded_patterns": [EXCLUDED_EXPENSE_PATTERN],
            },
            "max_amount": str(MAX_AMOUNT),
            "payable_rule": payable_rule_text(),
            "updated_at": settings.updated_at.isoformat() if settings else None,
        }
        if can_see_internal_user_emails(self.request.membership.role):
            data["updated_by_email"] = settings.updated_by.email if settings else None
        return data

    def post(self, request):
        data = PurchasingSettingsWriteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.update_purchasing_settings(**data.validated_data, user=request.user)
        return Response(self.represent())


class ReceivedInvoicesBookView(ReportView):
    """Libro registro de facturas recibidas: informe interno con control de cuadre
    (formato y columnas POR VERIFICAR, FA16)."""

    action_roles = {"get": permissions.PURCHASE_REPORT_ROLES}
    params_serializer = PurchaseBookParamsSerializer
    throttle_scope = "purchase_invoice_book"
    throttle_rate_setting = "ACCOUNTING_REPORT_THROTTLE_RATE"

    def build(self, request, **params) -> dict:
        report = purchase_reports.received_invoices_book(
            user=request.user, max_page_size=BOOK_MAX_PAGE_SIZE, **params
        )
        self.currency = report.currency
        check = report.ledger_check
        return {
            "notice": purchase_reports.BOOK_NOTICE,
            **_period(report.period),
            "currency": report.currency,
            **_snapshot(report.snapshot),
            **_page(report.page),
            "totals": {
                "count": report.count,
                "base": self.money(report.base),
                "total": self.money(report.total),
            },
            # Facturas con número FC fuera del orden de fechas (POR VERIFICAR, FA10/FA16).
            "out_of_date_order": {
                "count": report.out_of_date_order_count,
                "notice": (
                    purchase_reports.OUT_OF_DATE_ORDER_NOTICE
                    if report.out_of_date_order_count
                    else None
                ),
            },
            "ledger_check": {
                "book_total": self.money(check.book_total),
                "invoice_entries_credit": self.money(check.invoice_entries_credit),
                "difference": self.money(check.difference),
                "balanced": check.difference == 0,
                "journal_code": check.journal_code,
                "manual_movements": {
                    "journal_codes": check.manual_journal_codes,
                    "count": check.manual_movements_count,
                    "debit_total": self.money(check.manual_debit_total),
                    "credit_total": self.money(check.manual_credit_total),
                    "net": self.money(check.manual_net),
                    "truncated": check.manual_movements_count > len(check.manual_movements),
                    "results": [
                        {
                            "entry": m.entry_id,
                            "entry_number": m.entry_number,
                            "date": m.date.isoformat(),
                            "document_reference": m.document_reference,
                            "account_code": m.account_code,
                            "party_name": m.party_name,
                            "debit": self.money(m.debit),
                            "credit": self.money(m.credit),
                            "reversal_of_number": m.reversal_of_number,
                            "reversed_by_number": m.reversed_by_number,
                        }
                        for m in check.manual_movements
                    ],
                },
            },
            "results": [
                {
                    "id": row.id,
                    "number": row.number,
                    "supplier_invoice_number": row.supplier_invoice_number,
                    "supplier_invoice_date": row.supplier_invoice_date.isoformat(),
                    "registration_date": row.registration_date.isoformat(),
                    "due_date": row.due_date.isoformat(),
                    "supplier": row.supplier_id,
                    "supplier_name": row.supplier_name,
                    "supplier_tax_id": row.supplier_tax_id,
                    "base": self.money(row.base),
                    "total": self.money(row.total),
                    "supplier_total": self.money(row.supplier_total),
                    "journal_entry": row.journal_entry_id,
                    "journal_entry_number": row.journal_entry_number,
                    "out_of_date_order": row.out_of_date_order,
                }
                for row in report.results
            ],
        }
