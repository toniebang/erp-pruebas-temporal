"""Piezas comunes de la API: resolución de la empresa activa y permisos por rol."""

from contextlib import ExitStack

from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ViewSetMixin

from . import two_factor
from .activity import note_activity
from .models import Membership
from .permissions import CompanyRolePermission
from .subdomains import company_for_request, membership_candidate
from .tenancy import company_context

NO_ACCESS_MESSAGE = "No tienes acceso a esta empresa."


def resolve_membership(request) -> Membership:
    """Membresía activa del usuario en la empresa del Host de la petición (D-111): la
    empresa sale del subdominio (``<subdominio>.<TENANT_BASE_DOMAIN>``), nunca de algo que
    elija el cliente. Host sin empresa (dominio raíz, desconocido o mal formado), empresa
    inactiva o sin membresía activa: el mismo 403, sin revelar qué empresas existen."""
    company = company_for_request(request)
    membership = None
    candidate = membership_candidate(request, request.user)
    if candidate is not None:
        # Cargada por la autenticación en esta misma petición (sin otra consulta).
        if candidate.is_active and candidate.company.is_active:
            membership = candidate
    elif company is not None:
        membership = (
            Membership.objects.select_related("company", "two_factor")
            .filter(
                user=request.user,
                company_id=company.pk,
                is_active=True,
                company__is_active=True,
            )
            .first()
        )
    if membership is None:
        raise PermissionDenied(NO_ACCESS_MESSAGE)
    return membership


class CompanyScopedMixin:
    """Para vistas de datos de una empresa: valida la membresía, comprueba el rol de la
    acción y activa la empresa (contexto Python + RLS de Postgres) durante la petición.

    Cada vista declara ``action_roles`` (acción -> roles permitidos). La acción es
    ``self.action`` en los ViewSets (si es None, p. ej. un PUT sin acción, se deniega
    sin mirar el método) y el método HTTP en minúsculas en las demás vistas, con HEAD
    tratado como GET. Lo que no esté en el mapa se deniega (``CompanyRolePermission``).

    Debe ir antes de la vista de DRF en la herencia: ``class V(CompanyScopedMixin, APIView)``.
    """

    permission_classes = [IsAuthenticated, CompanyRolePermission]
    action_roles: dict[str, tuple[str, ...]] = {}
    # Solo /api/me/ y la propia configuración de la 2FA se pueden usar con el plazo vencido.
    allow_without_two_factor = False
    # False en lo que el navegador pide solo: no es que la persona esté usando el sistema.
    counts_as_activity = True

    def get_membership(self, request) -> Membership:
        if getattr(request, "membership", None) is None:
            membership = resolve_membership(request)
            if not self.allow_without_two_factor and two_factor.setup_required(membership):
                raise PermissionDenied(
                    {
                        "detail": "Configura la verificación en dos pasos para continuar.",
                        "code": "two_factor_setup_required",
                    }
                )
            request.membership = membership
            request.company = request.membership.company
        return request.membership

    def get_action_roles(self, request) -> tuple[str, ...] | None:
        if isinstance(self, ViewSetMixin):
            key = self.action  # None: método sin acción en este ViewSet -> denegar
        else:
            key = request.method.lower()
            if key == "head":
                key = "get"
        return self.action_roles.get(key) if key else None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)  # autenticación, permisos y límites
        membership = self.get_membership(request)
        self._company_stack.enter_context(company_context(membership.company))
        # Actividad para la pantalla Usuarios (D-195): solo marca la petición; la escritura,
        # limitada y fuera de la transacción de la vista, la hace MemberActivityMiddleware.
        if self.counts_as_activity:
            note_activity(request, membership)

    def handle_exception(self, exc):
        # Sale del contexto de empresa ANTES de que el manejador marque la transacción
        # para deshacerse: así se deshace su savepoint y no se ejecuta SQL (restaurar
        # app.company_id) en una transacción ya marcada como rota.
        self._company_stack.__exit__(type(exc), exc, exc.__traceback__)
        return super().handle_exception(exc)

    def dispatch(self, request, *args, **kwargs):
        self._company_stack = ExitStack()
        try:
            response = super().dispatch(request, *args, **kwargs)
        except BaseException as exc:
            self._company_stack.__exit__(type(exc), exc, exc.__traceback__)
            raise
        self._company_stack.close()
        return response
