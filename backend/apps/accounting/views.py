"""API de contabilidad (/api/accounting/).

Las vistas solo traducen HTTP <-> servicios. Cada una declara ``action_roles``; lo que
no esté en el mapa se deniega (``apps.core.permissions.CompanyRolePermission``). No hay
PUT, PATCH ni DELETE: el código de una cuenta o de un diario es inmutable, los diarios
no se borran y los asientos son inmutables; se corrigen con una reversión.

Las escrituras (``WRITE_ACTIONS``) tienen límite de frecuencia por usuario y empresa
(``apps.core.throttling.CompanyWriteThrottle``); la lectura no.

``POST entries/`` y ``POST entries/{id}/reverse/`` admiten la cabecera opcional
``Idempotency-Key`` (``apps.core.idempotency``): el endpoint de su ámbito es el método y
la ruta normalizada con ``reverse`` (en la reversión, con el id del asiento).

Ejercicios y periodos (función 4a): lectura para todos los roles; crear ejercicios y
bloquear, desbloquear o cerrar periodos, solo el administrador. Parámetros de consulta y
campos del cuerpo estrictos (desconocidos -> 400).
"""

from django.db.models import (
    Case,
    CharField,
    Exists,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.urls import reverse as url_reverse
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.core import idempotency
from apps.core.api import CompanyScopedMixin
from apps.core.throttling import CompanyReadThrottle, WriteThrottleMixin

from . import chart_templates, permissions, reports, services
from .models import (
    Account,
    AccountingPeriod,
    FiscalYear,
    Journal,
    JournalEntry,
    JournalEntryLine,
    PeriodStatus,
    PeriodStatusChange,
    close_overdue_cutoff,
)
from .serializers import (
    ACCOUNT_MAX_PAGE_SIZE,
    ENTRY_SOURCE_PURCHASE_INVOICE,
    ENTRY_SOURCE_SALES_INVOICE,
    AccountCreateSerializer,
    AccountFilterSerializer,
    AccountRenameSerializer,
    AccountSerializer,
    ChartTemplateLoadSerializer,
    EmptyBodySerializer,
    EntryCreateSerializer,
    EntryDetailSerializer,
    EntryFilterSerializer,
    EntryReverseSerializer,
    EntrySerializer,
    FiscalYearCreateSerializer,
    FiscalYearFilterSerializer,
    FiscalYearSerializer,
    JournalCreateSerializer,
    JournalRenameSerializer,
    JournalSerializer,
    NoQueryParamsSerializer,
    PeriodDetailSerializer,
    PeriodFilterSerializer,
    PeriodSerializer,
)


class AccountPagination(PageNumberPagination):
    """Como la paginación por defecto (50), con ``page_size`` opcional hasta
    ``ACCOUNT_MAX_PAGE_SIZE``. El valor lo valida antes ``AccountFilterSerializer``
    (fuera de rango -> 400, no se ignora en silencio)."""

    page_size_query_param = "page_size"
    max_page_size = ACCOUNT_MAX_PAGE_SIZE


def _skipped_branches(plan: services.ChartTemplatePlan) -> dict:
    return {
        "accounts_omitted": plan.omitted_count,
        "skipped": [
            {"code": b.code, "name": b.name, "reason": b.reason, "omitted": list(b.omitted)}
            for b in plan.skipped
        ],
    }


class AccountViewSet(
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = AccountSerializer
    pagination_class = AccountPagination
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "create": permissions.CREATE_ACCOUNT_ROLES,
        "rename": permissions.RENAME_ACCOUNT_ROLES,
        "deactivate": permissions.SET_ACCOUNT_ACTIVE_ROLES,
        "activate": permissions.SET_ACCOUNT_ACTIVE_ROLES,
        "allow_posting": permissions.SET_ACCOUNT_POSTING_ROLES,
        "disallow_posting": permissions.SET_ACCOUNT_POSTING_ROLES,
        "require_party": permissions.SET_ACCOUNT_PARTY_ROLES,
        "unrequire_party": permissions.SET_ACCOUNT_PARTY_ROLES,
        "load_template": permissions.LOAD_CHART_TEMPLATE_ROLES,
        "preview_template": permissions.LOAD_CHART_TEMPLATE_ROLES,
        "complete_template": permissions.LOAD_CHART_TEMPLATE_ROLES,
    }
    write_actions = frozenset(
        {
            "create",
            "rename",
            "deactivate",
            "activate",
            "allow_posting",
            "disallow_posting",
            "require_party",
            "unrequire_party",
            "load_template",
            "complete_template",
        }
    )

    def get_queryset(self):
        has_children = Account.objects.filter(parent=OuterRef("pk"))
        has_entries = JournalEntryLine.objects.filter(account=OuterRef("pk"))
        qs = (
            Account.objects.select_related("parent")
            .annotate(has_children=Exists(has_children), has_entries=Exists(has_entries))
            .order_by("code")
        )
        if self.action != "list":
            return qs
        filters = AccountFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        prefix = filters.validated_data.get("code_prefix")
        is_active = filters.validated_data.get("is_active")
        if prefix:
            qs = qs.filter(code__startswith=prefix)
        if is_active is not None:
            qs = qs.filter(is_active=is_active)
        if search := filters.validated_data.get("search"):
            # Código que empieza por el texto o nombre que lo contiene (sin distinguir
            # mayúsculas). Django escapa los comodines de LIKE (% y _).
            qs = qs.filter(Q(code__startswith=search) | Q(name__icontains=search))
        return qs

    def _respond(self, account, status_code=status.HTTP_200_OK):
        account = self.get_queryset().get(pk=account.pk)  # con has_children anotado
        return Response(AccountSerializer(account).data, status=status_code)

    def create(self, request):
        data = AccountCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        account = services.create_account(**data.validated_data, user=request.user)
        return self._respond(account, status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def rename(self, request, pk=None):
        account = self.get_object()
        data = AccountRenameSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.rename_account(account, name=data.validated_data["name"], user=request.user)
        return self._respond(account)

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        account = services.set_account_active(self.get_object(), is_active=False, user=request.user)
        return self._respond(account)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        account = services.set_account_active(self.get_object(), is_active=True, user=request.user)
        return self._respond(account)

    @action(detail=True, methods=["post"], url_path="allow-posting")
    def allow_posting(self, request, pk=None):
        """La cuenta pasa a admitir movimientos (solo admin)."""
        account = services.set_account_allows_posting(
            self.get_object(), allows_posting=True, user=request.user
        )
        return self._respond(account)

    @action(detail=True, methods=["post"], url_path="disallow-posting")
    def disallow_posting(self, request, pk=None):
        """La cuenta pasa a ser solo de agrupación, si no tiene movimientos (solo admin)."""
        account = services.set_account_allows_posting(
            self.get_object(), allows_posting=False, user=request.user
        )
        return self._respond(account)

    @action(detail=True, methods=["post"], url_path="require-party")
    def require_party(self, request, pk=None):
        """Las líneas de la cuenta llevan tercero (solo admin; ninguna línea sin él)."""
        account = self.get_object()
        EmptyBodySerializer(data=request.data).is_valid(raise_exception=True)
        account = services.set_account_requires_party(
            account, requires_party=True, user=request.user
        )
        return self._respond(account)

    @action(detail=True, methods=["post"], url_path="unrequire-party")
    def unrequire_party(self, request, pk=None):
        """Las líneas de la cuenta no llevan tercero (solo admin; ninguna línea con él)."""
        account = self.get_object()
        EmptyBodySerializer(data=request.data).is_valid(raise_exception=True)
        account = services.set_account_requires_party(
            account, requires_party=False, user=request.user
        )
        return self._respond(account)

    @action(detail=False, methods=["post"], url_path="load-template")
    def load_template(self, request):
        """Carga la plantilla SYSCOHADA en un plan vacío."""
        data = ChartTemplateLoadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        language = data.validated_data["language"]
        accounts = services.load_chart_template(user=request.user, language=language, source="api")
        chart = chart_templates.load()
        return Response(
            {
                "template": chart.template,
                "version": chart.version,
                "status": chart.status,
                "language": language,
                "accounts_created": len(accounts),
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=["get"], url_path="complete-template")
    def preview_template(self, request):
        """Cuentas oficiales que le faltan a la empresa, las que no caben y las propias que
        cambiarían de sitio (solo admin). ``?language=``: idioma de los nombres oficiales."""
        data = ChartTemplateLoadSerializer(data=request.query_params)
        data.is_valid(raise_exception=True)
        language = data.validated_data["language"]
        plan = services.preview_chart_template(user=request.user, language=language)
        names = {item.code: item.names[language] for item in plan.missing}
        return Response(
            {
                "accounts_missing": len(plan.missing),
                **_skipped_branches(plan),
                "moved": [
                    {
                        "code": account.code,
                        "name": account.name,
                        "parent_code": parent,
                        "parent_name": names[parent],
                    }
                    for account, parent in plan.moved
                ],
            }
        )

    @preview_template.mapping.post
    def complete_template(self, request):
        """Añade las cuentas oficiales que faltan; no toca las que ya existen."""
        data = ChartTemplateLoadSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        language = data.validated_data["language"]
        accounts, plan = services.complete_chart_template(
            user=request.user, language=language, source="api"
        )
        return Response(
            {"language": language, "accounts_created": len(accounts), **_skipped_branches(plan)},
            status=status.HTTP_201_CREATED,
        )


class JournalViewSet(
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Diarios: todos los roles los ven; solo el administrador los crea, renombra,
    activa y desactiva. No se borran."""

    serializer_class = JournalSerializer
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "create": permissions.MANAGE_JOURNAL_ROLES,
        "rename": permissions.MANAGE_JOURNAL_ROLES,
        "deactivate": permissions.MANAGE_JOURNAL_ROLES,
        "activate": permissions.MANAGE_JOURNAL_ROLES,
    }
    write_actions = frozenset({"create", "rename", "deactivate", "activate"})

    def get_queryset(self):
        return Journal.objects.order_by("code")

    def _respond(self, journal, status_code=status.HTTP_200_OK):
        journal = self.get_queryset().get(pk=journal.pk)
        return Response(JournalSerializer(journal).data, status=status_code)

    def create(self, request):
        data = JournalCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        journal = services.create_journal(**data.validated_data, user=request.user)
        return self._respond(journal, status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def rename(self, request, pk=None):
        journal = self.get_object()
        data = JournalRenameSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.rename_journal(journal, name=data.validated_data["name"], user=request.user)
        return self._respond(journal)

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        journal = services.set_journal_active(self.get_object(), is_active=False, user=request.user)
        return self._respond(journal)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        journal = services.set_journal_active(self.get_object(), is_active=True, user=request.user)
        return self._respond(journal)


class JournalEntryViewSet(
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "create": permissions.POST_ENTRY_ROLES,
        "reverse": permissions.REVERSE_ENTRY_ROLES,
    }
    write_actions = frozenset({"create", "reverse"})

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.action in ("list", "retrieve"):
            throttles.append(CompanyReadThrottle("entry_read", "ENTRY_READ_THROTTLE_RATE"))
        return throttles

    def get_serializer_class(self):
        return EntrySerializer if self.action == "list" else EntryDetailSerializer

    def get_queryset(self):
        # Import tardío: invoicing depende de accounting (evita el import circular).
        from apps.invoicing.models import Invoice
        from apps.invoicing.purchase_models import PurchaseInvoice

        corrections = JournalEntry.objects.filter(reversal_of=OuterRef("pk"))
        reversals = corrections.filter(is_partial=False)
        line_sums = JournalEntryLine.objects.filter(entry=OuterRef("pk")).values("entry").order_by()
        qs = (
            JournalEntry.objects.select_related("journal", "reversal_of__journal")
            .annotate(
                has_partials=Exists(corrections.filter(is_partial=True)),
                reversed_by_id=Subquery(reversals.values("pk")[:1]),
                reversed_by_year=Subquery(reversals.values("year")[:1]),
                reversed_by_sequence_number=Subquery(reversals.values("sequence_number")[:1]),
                total_debit=Subquery(line_sums.annotate(s=Sum("debit")).values("s")),
                total_credit=Subquery(line_sums.annotate(s=Sum("credit")).values("s")),
                # Asiento generado al emitir una factura de venta o al registrar una de
                # compra (únicos por empresa y asiento en la base). Las reversiones no.
                source=Case(
                    When(
                        Exists(Invoice.objects.filter(journal_entry=OuterRef("pk"))),
                        then=Value(ENTRY_SOURCE_SALES_INVOICE),
                    ),
                    When(
                        Exists(PurchaseInvoice.objects.filter(journal_entry=OuterRef("pk"))),
                        then=Value(ENTRY_SOURCE_PURCHASE_INVOICE),
                    ),
                    default=None,
                    output_field=CharField(),
                ),
            )
            .order_by("year", "journal__code", "sequence_number")
        )
        if self.action != "list":
            return qs.select_related("created_by").prefetch_related(
                Prefetch(
                    "lines",
                    queryset=JournalEntryLine.objects.select_related("account", "party").order_by(
                        "line_no"
                    ),
                )
            )
        filters = EntryFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        # Un diario de otra empresa no da error: simplemente no hay asientos (RLS).
        if journal := filters.validated_data.get("journal"):
            qs = qs.filter(journal_id=journal)
        if start := filters.validated_data.get("date_from"):
            qs = qs.filter(date__gte=start)
        if end := filters.validated_data.get("date_to"):
            qs = qs.filter(date__lte=end)
        if term := filters.validated_data.get("search"):
            qs = reports.search_entries(qs, term)
        order = filters.validated_data["order"]
        if order == "registration":
            # El número de registro vuelve a 1 en cada ejercicio (migración 0021).
            qs = qs.order_by("fiscal_year__start_date", "registration_number")
        elif order == "date":
            qs = qs.order_by("date", "registration_number")
        return qs

    def _detail(self, entry, status_code):
        entry = self.get_queryset().get(pk=entry.pk)
        data = EntryDetailSerializer(entry, context=self.get_serializer_context()).data
        return Response(data, status=status_code)

    def create(self, request):
        return idempotency.run(
            request,
            endpoint=f"POST {url_reverse('entry-list')}",
            handler=lambda: self._create(request),
        )

    def _create(self, request):
        data = EntryCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        entry = services.create_entry(**data.validated_data, user=request.user)
        return self._detail(entry, status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        original = self.get_object()  # 404 si no es de la empresa activa
        # Ruta normalizada con el id real (no el texto de la URL: "007" y "7" son el mismo).
        endpoint = f"POST {url_reverse('entry-reverse', kwargs={'pk': original.pk})}"
        return idempotency.run(
            request, endpoint=endpoint, handler=lambda: self._reverse(request, original)
        )

    def _reverse(self, request, original):
        data = EntryReverseSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        reversal = services.reverse_entry(
            original,
            allocations=data.validated_data.get("allocations"),
            previous_corrections=data.validated_data.get("previous_corrections", 0),
            date=data.validated_data["date"],
            document_reference=data.validated_data["document_reference"],
            document_date=data.validated_data["document_date"],
            description=data.validated_data.get("description", ""),
            user=request.user,
        )
        return self._detail(reversal, status.HTTP_201_CREATED)


def _check_no_query_params(request) -> None:
    NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)


class FiscalYearViewSet(
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Ejercicios con sus periodos anidados. Sin PUT/PATCH/DELETE: las fechas de un
    ejercicio no cambian y no se borra."""

    serializer_class = FiscalYearSerializer
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "create": permissions.MANAGE_FISCAL_YEAR_ROLES,
    }
    write_actions = frozenset({"create"})

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "today": services.today()}

    def get_queryset(self):
        qs = (
            FiscalYear.objects.select_related("created_by")
            .prefetch_related(
                Prefetch(
                    "periods",
                    queryset=AccountingPeriod.objects.select_related("status_changed_by").order_by(
                        "start_date"
                    ),
                )
            )
            .order_by("start_date")
        )
        if self.action == "list":
            FiscalYearFilterSerializer(data=self.request.query_params).is_valid(
                raise_exception=True
            )
        else:
            _check_no_query_params(self.request)
        return qs

    def create(self, request):
        data = FiscalYearCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fiscal_year = services.create_fiscal_year(
            **data.validated_data, user=request.user, source="api"
        )
        fiscal_year = self.get_queryset().get(pk=fiscal_year.pk)
        return Response(
            FiscalYearSerializer(fiscal_year, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )


class AccountingPeriodViewSet(
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Periodos. El detalle y las acciones incluyen ``status_history`` (historial que
    escribe la base). Solo cambian de estado con acciones explícitas (solo admin):
    ``lock`` (abierto -> bloqueado), ``unlock`` (bloqueado -> abierto) y ``close``
    (definitivo, en orden cronológico). El cuerpo debe estar vacío."""

    serializer_class = PeriodSerializer
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "lock": permissions.CHANGE_PERIOD_STATUS_ROLES,
        "unlock": permissions.CHANGE_PERIOD_STATUS_ROLES,
        "close": permissions.CHANGE_PERIOD_STATUS_ROLES,
    }
    write_actions = frozenset({"lock", "unlock", "close"})

    def get_serializer_class(self):
        return PeriodSerializer if self.action == "list" else PeriodDetailSerializer

    def get_serializer_context(self):
        if not hasattr(self, "_today"):
            self._today = services.today()
        return {**super().get_serializer_context(), "today": self._today}

    def get_queryset(self):
        qs = AccountingPeriod.objects.select_related("status_changed_by").order_by("start_date")
        if self.action != "list":
            _check_no_query_params(self.request)
            return qs.prefetch_related(
                Prefetch(
                    "status_changes",
                    queryset=PeriodStatusChange.objects.select_related("changed_by").order_by("id"),
                )
            )
        filters = PeriodFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        overdue = filters.validated_data.get("overdue")
        if overdue is not None:
            cutoff = close_overdue_cutoff(self.get_serializer_context()["today"])
            late = Q(end_date__lt=cutoff) & ~Q(status=PeriodStatus.CLOSED)
            qs = qs.filter(late) if overdue else qs.exclude(late)
        # Un ejercicio de otra empresa no da error: simplemente no hay periodos (RLS).
        if fiscal_year := filters.validated_data.get("fiscal_year"):
            qs = qs.filter(fiscal_year_id=fiscal_year)
        if period_status := filters.validated_data.get("status"):
            qs = qs.filter(status=period_status)
        return qs

    def _change(self, request, change):
        period = self.get_object()  # 404 si no es de la empresa activa
        EmptyBodySerializer(data=request.data).is_valid(raise_exception=True)
        period = change(period, user=request.user)
        period = self.get_queryset().get(pk=period.pk)
        return Response(PeriodDetailSerializer(period, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"])
    def lock(self, request, pk=None):
        return self._change(request, services.lock_period)

    @action(detail=True, methods=["post"])
    def unlock(self, request, pk=None):
        return self._change(request, services.unlock_period)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """Cierre definitivo (clôture informatique, AUDCIF art. 22, POR VERIFICAR)."""
        return self._change(request, services.close_period)
