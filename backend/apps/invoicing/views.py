"""API de facturación (``/api/invoicing/``), función 6a.

- ``invoices/``: ``GET`` lista (filtros ``search``, ``status``, ``customer``,
  ``date_from``, ``date_to`` sobre la fecha de emisión; paginada) y detalle con líneas:
  todos los roles,
  con límite de lectura (``CompanyReadThrottle``, ámbito ``invoice_read``,
  ``INVOICE_READ_THROTTLE_RATE``), como la lista de terceros. Van en la transacción de la
  petición (comparten URL con escrituras): una lectura con error (400, 404) no cuenta.
  ``POST`` crear borrador, ``POST {id}/edit/``, ``DELETE {id}/`` (solo borradores) y
  ``POST {id}/issue/``: administrador y contador. ``POST`` crear e ``issue`` admiten la
  cabecera opcional ``Idempotency-Key``.
- Concurrencia optimista (hallazgo menor 5 de la F6): lista y detalle llevan ``version``.
  ``edit``, ``issue`` y ``DELETE`` exigen ``expected_version`` (entero de JSON) en el
  cuerpo. Si no coincide con la versión actual: 409
  ``{"code": "version_conflict", "field": "expected_version", "current_version": N,
  "detail": ...}`` sin aplicar nada. Un reintento de ``issue`` con la misma
  ``Idempotency-Key`` y el mismo cuerpo repite la respuesta guardada (sin 409).
- ``GET invoices/{id}/pdf/``: PDF de la factura (emitida, o vista previa de un
  borrador con marca de borrador): mismos roles que el detalle, límite propio (ámbito
  ``invoice_pdf``, ``ACCOUNTING_REPORT_THROTTLE_RATE``). ``attachment`` por defecto;
  ``?inline=1`` para verlo en el navegador. Si faltan datos del emisor, el PDF se genera
  con la cabecera ``X-Issuer-Data-Missing`` (códigos separados por comas) y, en el
  borrador, un aviso visible; igual con los del cliente (NIF y dirección de una persona
  jurídica) y la cabecera ``X-Customer-Data-Missing``. Ver ``apps.invoicing.printing``.
- ``POST`` crear, ``edit`` e ``issue`` devuelven ``warnings`` (avisos que no bloquean,
  p. ej. vencimiento ya pasado en un borrador sin fecha de emisión) y ``warning_codes``
  (códigos estables en el mismo orden). En la emisión, además del IVA, ``late_invoice``
  o ``delivery_date_missing`` (fecha de entrega, P30; plazo POR VERIFICAR, 8.1). El
  detalle lleva ese mismo aviso en ``delivery_notice``.
- ``settings/`` y ``company-profile/``: ``GET`` con límite de lectura propio.
- ``settings/``: ``GET`` todos los roles; ``POST`` (cambiar diario, cuentas y prefijos de
  ingresos adicionales) administrador y contador.
- ``company-profile/``: datos fiscales del emisor; ``GET`` todos; ``POST`` solo admin.
- ``reports/issued-invoices/``: libro registro de facturas emitidas como informe interno,
  con control de cuadre frente a la contabilidad (todos los roles, límite de informes,
  foto fija; ver ``apps.invoicing.reports``).

Sin PUT ni PATCH; lo no mapeado -> 403. Escrituras con el límite de frecuencia de
escrituras. El lector no ve la dirección del cliente en el detalle (D-065) ni los datos
internos: observaciones de la factura y emails de usuarios internos (decisión del
usuario; ``permissions.VIEW_INTERNAL_DATA_ROLES``).
"""

from django.db.models import F, Prefetch, Q
from django.http import HttpResponse
from django.urls import reverse as url_reverse
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.report_views import ReportView, _page, _period, _snapshot
from apps.core import idempotency
from apps.core.api import CompanyScopedMixin
from apps.core.fields import NoQueryParamsSerializer
from apps.core.models import Company
from apps.core.permissions import can_see_internal_user_emails
from apps.core.throttling import CompanyReadThrottle, CompanyWriteThrottle, WriteThrottleMixin

from . import edit_locks, permissions, printing, reports, services
from .models import (
    CompanyFiscalProfile,
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    InvoicingSettings,
    revenue_rule_text,
)
from .serializers import (
    BOOK_MAX_PAGE_SIZE,
    BookParamsSerializer,
    FiscalProfileWriteSerializer,
    InvoiceCreateSerializer,
    InvoiceDeleteSerializer,
    InvoiceEditSerializer,
    InvoiceFilterSerializer,
    InvoiceInternalListSerializer,
    InvoiceIssueSerializer,
    InvoicePdfParamsSerializer,
    InvoiceSerializer,
    InvoicingSettingsWriteSerializer,
    _money,
    invoice_detail_serializer_class,
)


class PdfRenderer(BaseRenderer):
    """Solo para la negociación de contenido de ``pdf/`` (``Accept: application/pdf``):
    la acción devuelve un ``HttpResponse`` con los bytes y los errores se fuerzan a JSON
    (``InvoiceViewSet.finalize_response``)."""

    media_type = "application/pdf"
    format = "pdf"
    charset = None
    render_style = "binary"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


ISSUER_DATA_MISSING_HEADER = "X-Issuer-Data-Missing"
CUSTOMER_DATA_MISSING_HEADER = "X-Customer-Data-Missing"


def _warnings(notices) -> dict:
    """Avisos no bloqueantes: ``warnings`` (mensajes) y ``warning_codes`` (códigos
    estables, en el mismo orden), como en las compras."""
    return {
        "warnings": [item.message for item in notices],
        "warning_codes": [item.code for item in notices],
    }


class InvoiceViewSet(
    edit_locks.EditLockMixin,
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "create": permissions.MANAGE_INVOICE_ROLES,
        "edit": permissions.MANAGE_INVOICE_ROLES,
        "edit_lock": permissions.MANAGE_INVOICE_ROLES,
        "destroy": permissions.MANAGE_INVOICE_ROLES,
        "issue": permissions.ISSUE_INVOICE_ROLES,
        "pdf": permissions.READ_ROLES,
    }
    write_actions = frozenset({"create", "edit", "edit_lock", "destroy", "issue"})

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.action in ("list", "retrieve"):
            throttles.append(CompanyReadThrottle("invoice_read", "INVOICE_READ_THROTTLE_RATE"))
        elif self.action == "pdf":
            # Generar el PDF cuesta más que leer el detalle: límite de los informes, con
            # su propio contador. En la transacción de la petición: no cuentan el
            # 400 ni el 404 (``CompanyReadThrottle``).
            throttles.append(CompanyReadThrottle("invoice_pdf", "ACCOUNTING_REPORT_THROTTLE_RATE"))
        return throttles

    def check_permissions(self, request):
        # ``pdf/`` solo admite GET y HEAD: otro método de un usuario autenticado da 405
        # (no el 403 genérico de "acción sin rol" de ``CompanyRolePermission``). El resto
        # de URLs del ViewSet no cambia.
        if (
            self.action is None
            and "pdf" in (getattr(self, "action_map", None) or {}).values()
            and request.method != "OPTIONS"
            and request.user is not None
            and request.user.is_authenticated
        ):
            raise MethodNotAllowed(request.method)
        super().check_permissions(request)

    def get_renderers(self):
        if getattr(self, "action", None) == "pdf":
            return [JSONRenderer(), PdfRenderer()]
        return super().get_renderers()

    def finalize_response(self, request, response, *args, **kwargs):
        # Los errores de ``pdf/`` (403, 404, 429...) siempre en JSON, aunque se pidiera PDF.
        if getattr(self, "action", None) == "pdf" and isinstance(response, Response):
            request.accepted_renderer = JSONRenderer()
            request.accepted_media_type = JSONRenderer.media_type
        return super().finalize_response(request, response, *args, **kwargs)

    def get_serializer_class(self):
        if self.action == "list":
            if can_see_internal_user_emails(self.request.membership.role):
                return InvoiceInternalListSerializer
            return InvoiceSerializer
        return invoice_detail_serializer_class(self.request.membership.role)

    def get_queryset(self):
        qs = Invoice.objects.select_related("customer", "journal_entry__journal").order_by(
            F("issue_date").desc(nulls_first=True), "-id"
        )
        if self.action == "pdf":
            params = InvoicePdfParamsSerializer(data=self.request.query_params)
            params.is_valid(raise_exception=True)
            self.pdf_params = params.validated_data
        elif self.action != "list":
            NoQueryParamsSerializer(data=self.request.query_params).is_valid(raise_exception=True)
        if self.action != "list":
            return qs.select_related("created_by", "issued_by").prefetch_related(
                Prefetch("lines", queryset=InvoiceLine.objects.select_related("account"))
            )
        if can_see_internal_user_emails(self.request.membership.role):
            qs = qs.select_related("created_by", "issued_by")
        filters = InvoiceFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        data = filters.validated_data
        if "search" in data:
            term = data["search"]
            # Como en compras: una factura emitida se busca por el nombre que quedó en ella.
            qs = qs.filter(
                Q(number__icontains=term)
                | Q(status=InvoiceStatus.DRAFT, customer__name__icontains=term)
                | Q(status=InvoiceStatus.ISSUED, customer_name__icontains=term)
            )
        if "status" in data:
            qs = qs.filter(status=data["status"])
        if "customer" in data:
            qs = qs.filter(customer_id=data["customer"])
        if "date_from" in data:
            qs = qs.filter(issue_date__gte=data["date_from"])
        if "date_to" in data:
            qs = qs.filter(issue_date__lte=data["date_to"])
        return qs

    def _detail(self, invoice, status_code=status.HTTP_200_OK, extra=None):
        invoice = self.get_queryset().get(pk=invoice.pk)
        data = self.get_serializer_class()(invoice).data
        if extra:
            data = {**data, **extra}
        return Response(data, status=status_code)

    def create(self, request):
        return idempotency.run(
            request,
            endpoint=f"POST {url_reverse('invoice-list')}",
            handler=lambda: self._create(request),
        )

    def _create(self, request):
        data = InvoiceCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        invoice = services.create_draft(**data.validated_data, user=request.user)
        return self._detail(
            invoice, status.HTTP_201_CREATED, extra=_warnings(services.draft_notices(invoice))
        )

    @action(detail=True, methods=["post"])
    def edit(self, request, pk=None):
        invoice = self.get_object()  # 404 si no es de la empresa activa
        data = InvoiceEditSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        token = request.headers.get("X-Edit-Lock")
        invoice = services.edit_draft(
            invoice, **data.validated_data, user=request.user, edit_token=token
        )
        if token:
            edit_locks.release(invoice, request.user, token)
        return self._detail(invoice, extra=_warnings(services.draft_notices(invoice)))

    def destroy(self, request, pk=None):
        invoice = self.get_object()
        data = InvoiceDeleteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.delete_draft(invoice, user=request.user, **data.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def issue(self, request, pk=None):
        invoice = self.get_object()
        endpoint = f"POST {url_reverse('invoice-issue', kwargs={'pk': invoice.pk})}"
        return idempotency.run(
            request, endpoint=endpoint, handler=lambda: self._issue(request, invoice)
        )

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        invoice = self.get_object()  # 404 si no es de la empresa activa
        document = printing.invoice_pdf(invoice, user=request.user)
        response = HttpResponse(document.content, content_type="application/pdf")
        disposition = "inline" if self.pdf_params.get("inline") else "attachment"
        # Nombre solo con ASCII seguro (``printing.pdf_filename``): sin comillas que escapar.
        response["Content-Disposition"] = f'{disposition}; filename="{document.filename}"'
        if document.missing_issuer_data:
            response[ISSUER_DATA_MISSING_HEADER] = ",".join(document.missing_issuer_data)
        if document.missing_customer_data:
            response[CUSTOMER_DATA_MISSING_HEADER] = ",".join(document.missing_customer_data)
        return response

    def _issue(self, request, invoice):
        data = InvoiceIssueSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        result = services.issue_invoice(invoice, user=request.user, **data.validated_data)
        return self._detail(result.invoice, extra=_warnings(result.notices))


class _SingletonView(CompanyScopedMixin, APIView):
    """GET para todos los roles, con su propio límite de lectura (ámbito
    ``invoicing_config_read``, ``INVOICING_CONFIG_READ_THROTTLE_RATE``); POST con el
    límite de escrituras. Las subclases pueden cambiar el ámbito del contador de lecturas
    (``read_throttle_scope``)."""

    read_throttle_scope = "invoicing_config_read"

    def get_throttles(self):
        # Los límites generales de la API (``super()``) más el propio del método. En la
        # transacción de la petición: solo cuentan las lecturas que acaban bien (ver
        # ``apps.core.throttling.CompanyReadThrottle``).
        throttles = list(super().get_throttles())
        if self.request.method == "POST":
            throttles.append(CompanyWriteThrottle())
        else:
            throttles.append(
                CompanyReadThrottle(self.read_throttle_scope, "INVOICING_CONFIG_READ_THROTTLE_RATE")
            )
        return throttles

    def get(self, request):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        return Response(self.represent())


def _ref(obj, label="code"):
    return None if obj is None else getattr(obj, label)


class InvoicingSettingsView(_SingletonView):
    action_roles = {
        "get": permissions.READ_ROLES,
        "post": permissions.MANAGE_INVOICING_SETTINGS_ROLES,
    }

    def represent(self) -> dict:
        settings = InvoicingSettings.objects.select_related(
            "sales_journal", "receivable_account", "default_revenue_account", "updated_by"
        ).first()
        get = (lambda name: getattr(settings, name)) if settings else (lambda name: None)
        data = {
            "sales_journal": _ref(get("sales_journal"), "pk"),
            "sales_journal_code": _ref(get("sales_journal")),
            "receivable_account": _ref(get("receivable_account"), "pk"),
            "receivable_account_code": _ref(get("receivable_account")),
            "default_revenue_account": _ref(get("default_revenue_account"), "pk"),
            "default_revenue_account_code": _ref(get("default_revenue_account")),
            "extra_revenue_prefixes": list(settings.extra_revenue_prefixes) if settings else [],
            # Regla de ingresos: 70 salvo 709 y 70x9, más los prefijos adicionales.
            "revenue_rule": revenue_rule_text(settings.extra_revenue_prefixes if settings else []),
            "updated_at": settings.updated_at.isoformat() if settings else None,
        }
        # Email de un usuario interno: no para el lector (decisión del usuario).
        if can_see_internal_user_emails(self.request.membership.role):
            data["updated_by_email"] = settings.updated_by.email if settings else None
        return data

    def post(self, request):
        data = InvoicingSettingsWriteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.update_invoicing_settings(**data.validated_data, user=request.user)
        return Response(self.represent())


class CompanyFiscalProfileView(_SingletonView):
    action_roles = {
        "get": permissions.READ_ROLES,
        "post": permissions.MANAGE_FISCAL_PROFILE_ROLES,
    }

    def represent(self) -> dict:
        company = Company.objects.get()  # solo la empresa activa
        profile = CompanyFiscalProfile.objects.first()
        values = services.profile_values(company, profile)
        values["share_capital"] = _money(values["share_capital"], company.base_currency)
        return {
            **values,
            "currency": company.base_currency,
            # Lo que falta para poder emitir facturas (razón social, NIF, domicilio).
            "missing_for_issue": services._missing_issuer_data(company, profile),
            "updated_at": profile.updated_at.isoformat() if profile else None,
        }

    def post(self, request):
        data = FiscalProfileWriteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.update_fiscal_profile(**data.validated_data, user=request.user)
        return Response(self.represent())


class IssuedInvoicesBookView(ReportView):
    """Libro registro de facturas emitidas: informe interno con control de cuadre
    (formato oficial POR VERIFICAR, FA16)."""

    action_roles = {"get": permissions.REPORT_ROLES}
    params_serializer = BookParamsSerializer
    throttle_scope = "invoice_book"
    throttle_rate_setting = "ACCOUNTING_REPORT_THROTTLE_RATE"

    def build(self, request, **params) -> dict:
        report = reports.issued_invoices_book(
            user=request.user, max_page_size=BOOK_MAX_PAGE_SIZE, **params
        )
        self.currency = report.currency
        check = report.ledger_check
        return {
            "notice": reports.BOOK_NOTICE,
            **_period(report.period),
            "currency": report.currency,
            **_snapshot(report.snapshot),
            **_page(report.page),
            "totals": {"count": report.count, "total": self.money(report.total)},
            # Cuadre por la clave factura -> asiento y, aparte, movimientos manuales a
            # cuentas 41 en el diario de ventas para revisar (ver apps.invoicing.reports).
            "ledger_check": {
                "book_total": self.money(check.book_total),
                "invoice_entries_debit": self.money(check.invoice_entries_debit),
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
                    "issue_date": row.issue_date.isoformat(),
                    "due_date": row.due_date.isoformat(),
                    "customer": row.customer_id,
                    "customer_name": row.customer_name,
                    "customer_tax_id": row.customer_tax_id,
                    "total": self.money(row.total),
                    "journal_entry": row.journal_entry_id,
                    "journal_entry_number": row.journal_entry_number,
                }
                for row in report.results
            ],
        }
