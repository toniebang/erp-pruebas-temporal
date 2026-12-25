"""API de terceros (``/api/parties/``).

- ``GET`` lista (filtros ``is_customer``, ``is_supplier``, ``is_active``, ``search``;
  paginada) y detalle: todos los roles.
- ``POST`` crear, ``POST {id}/edit/`` (campos editables, solo los indicados),
  ``POST {id}/activate/`` y ``{id}/deactivate/``: administrador y contador.
- Sin PUT, PATCH ni DELETE (los terceros no se borran); lo no mapeado -> 403.
- Escrituras con límite de frecuencia por usuario y empresa (``CompanyWriteThrottle``) y
  auditoría con los valores anteriores y nuevos (en el servicio; de los datos de
  contacto, solo qué campo cambió: D-064).
- La lista tiene además límite de lectura (``CompanyReadThrottle``, ámbito
  ``party_list``, ``PARTY_LIST_THROTTLE_RATE``): la búsqueda recorre la tabla.
- ``POST`` crear admite la cabecera opcional ``Idempotency-Key``
  (``apps.core.idempotency``), como los asientos.
- Datos de contacto (email, teléfono, dirección, notas) solo para administrador y
  contador; el lector recibe la ficha sin ellos (D-065). La serialización depende del rol
  de la petición en todas las respuestas, también en las de escritura.
"""

from django.db.models import Q
from django.urls import reverse as url_reverse
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import idempotency
from apps.core.api import CompanyScopedMixin
from apps.core.fields import EmptyBodySerializer, NoQueryParamsSerializer
from apps.core.throttling import CompanyReadThrottle, WriteThrottleMixin

from . import permissions, services
from .models import Party
from .serializers import (
    PartyCreateSerializer,
    PartyEditSerializer,
    PartyFilterSerializer,
    party_serializer_class,
)


class PartyViewSet(
    CompanyScopedMixin,
    WriteThrottleMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    action_roles = {
        "list": permissions.READ_ROLES,
        "retrieve": permissions.READ_ROLES,
        "create": permissions.MANAGE_PARTY_ROLES,
        "edit": permissions.MANAGE_PARTY_ROLES,
        "activate": permissions.MANAGE_PARTY_ROLES,
        "deactivate": permissions.MANAGE_PARTY_ROLES,
    }
    write_actions = frozenset({"create", "edit", "activate", "deactivate"})

    def get_throttles(self):
        throttles = super().get_throttles()
        if self.action == "list":
            throttles.append(CompanyReadThrottle("party_list", "PARTY_LIST_THROTTLE_RATE"))
        return throttles

    def get_serializer_class(self):
        # Después de los permisos: la membresía (y su rol) ya está resuelta.
        return party_serializer_class(self.request.membership.role)

    def get_queryset(self):
        qs = Party.objects.select_related("created_by").order_by("name", "id")
        if self.action != "list":
            NoQueryParamsSerializer(data=self.request.query_params).is_valid(raise_exception=True)
            return qs
        filters = PartyFilterSerializer(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        for flag in ("is_customer", "is_supplier", "is_active"):
            value = filters.validated_data.get(flag)
            if value is not None:
                qs = qs.filter(**{flag: value})
        search = (filters.validated_data.get("search") or "").strip()
        if search:
            condition = Q(name__icontains=search) | Q(trade_name__icontains=search)
            condition |= Q(code__icontains=search)
            tax_id = services.normalize_tax_id(search)
            if tax_id:
                condition |= Q(tax_id__icontains=tax_id)
            qs = qs.filter(condition)
        return qs

    def _respond(self, party, status_code=status.HTTP_200_OK):
        party = Party.objects.select_related("created_by").get(pk=party.pk)
        return Response(self.get_serializer_class()(party).data, status=status_code)

    def create(self, request):
        return idempotency.run(
            request,
            endpoint=f"POST {url_reverse('party-list')}",
            handler=lambda: self._create(request),
        )

    def _create(self, request):
        data = PartyCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        party = services.create_party(**data.validated_data, user=request.user)
        return self._respond(party, status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def edit(self, request, pk=None):
        party = self.get_object()  # 404 si no es de la empresa activa
        data = PartyEditSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        party = services.edit_party(party, **data.validated_data, user=request.user)
        return self._respond(party)

    def _set_active(self, request, is_active):
        party = self.get_object()
        EmptyBodySerializer(data=request.data).is_valid(raise_exception=True)
        party = services.set_party_active(party, is_active=is_active, user=request.user)
        return self._respond(party)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        return self._set_active(request, True)

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        return self._set_active(request, False)
