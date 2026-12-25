"""Reservas breves de edición. La fila de factura serializa cada operación.

La caché de PostgreSQL comparte la transacción de la factura. No se mantiene
una conexión abierta entre peticiones ni se cambia la versión para renovar.
"""

from django.core.cache import cache
from django.db import transaction
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from apps.core.exceptions import ConflictError
from apps.core.fields import NoQueryParamsSerializer, StrictFieldsMixin

TTL = 120


def _key(invoice):
    return f"draft-editor:{invoice.company_id}:{invoice._meta.label_lower}:{invoice.pk}"


def _check(owner, user, token):
    if owner and (owner["user"] != user.pk or owner["token"] != token):
        raise ConflictError(
            "El borrador se está editando en otra sesión.",
            code="invoice_locked",
            extra={"editor": owner["name"], "own": owner["user"] == user.pk},
        )


def check_write(invoice, user, token=None):
    """Siempre tras bloquear la factura. Una reserva caducada exige volver a adquirirla."""
    owner = cache.get(_key(invoice))
    _check(owner, user, token)
    if token is not None and not owner:
        raise ConflictError("La reserva de edición ha caducado.", code="edit_lock_expired")


def release(invoice, user, token):
    key = _key(invoice)
    owner = cache.get(key)
    if owner and owner["user"] == user.pk and owner["token"] == token:
        cache.delete(key)


class LockInput(StrictFieldsMixin, serializers.Serializer):
    operation = serializers.ChoiceField(choices=["acquire", "renew", "release"])
    token = serializers.UUIDField()


class EditLockMixin:
    @action(detail=True, methods=["post"], url_path="edit-lock")
    @transaction.atomic
    def edit_lock(self, request, pk=None):
        NoQueryParamsSerializer(data=request.query_params).is_valid(raise_exception=True)
        data = LockInput(data=request.data)
        data.is_valid(raise_exception=True)
        operation = data.validated_data["operation"]
        token = str(data.validated_data["token"])
        qs = self.get_queryset().select_related(None).prefetch_related(None)
        invoice = get_object_or_404(qs.select_for_update(no_key=True), pk=pk)
        self.check_object_permissions(request, invoice)
        if operation == "release":
            release(invoice, request.user, token)
            return Response(status=204)
        if invoice.status != "draft":
            raise ConflictError("La factura ya no es un borrador.", code="not_draft")
        key = _key(invoice)
        owner = cache.get(key)
        _check(owner, request.user, token)
        if not owner and operation == "renew":
            raise ConflictError("La reserva de edición ha caducado.", code="edit_lock_expired")
        entry = {
            "user": request.user.pk,
            "token": token,
            "name": request.user.full_name.strip() or request.user.email,
        }
        cache.set(key, entry, timeout=TTL)
        if cache.get(key) != entry:
            raise ConflictError("No se pudo reservar el borrador.", code="edit_lock_failed")
        return Response({"ttl": TTL})
