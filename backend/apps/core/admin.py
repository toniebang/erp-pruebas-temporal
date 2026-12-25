from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .access_log import access_change
from .models import AccessEvent, Company, Membership, User
from .tenancy import company_context


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ["email"]
    list_display = ["email", "full_name", "is_active", "is_staff"]
    list_filter = ["is_active", "is_staff"]
    search_fields = ["email", "full_name"]
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Datos", {"fields": ("full_name",)}),
        ("Permisos", {"fields": ("is_active", "is_staff", "is_superuser")}),
        ("Fechas", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),)

    # Todo cambio hecho aquí queda en el registro de accesos con la persona del equipo que lo
    # hizo, y en la auditoría de las empresas afectadas con el origen «admin» (D-268).
    def changeform_view(self, request, *args, **kwargs):
        with access_change("admin", actor=request.user):
            return super().changeform_view(request, *args, **kwargs)

    def changelist_view(self, request, *args, **kwargs):
        with access_change("admin", actor=request.user):  # acciones sobre varias cuentas
            return super().changelist_view(request, *args, **kwargs)

    def delete_view(self, request, *args, **kwargs):
        with access_change("admin", actor=request.user):
            return super().delete_view(request, *args, **kwargs)

    def user_change_password(self, request, *args, **kwargs):
        with access_change("admin", actor=request.user):
            return super().user_change_password(request, *args, **kwargs)


@admin.register(AccessEvent)
class AccessEventAdmin(admin.ModelAdmin):
    """Solo lectura: lo escribe la base de datos."""

    list_display = ["created_at", "object_type", "action", "user_id", "company_id", "source"]
    list_filter = ["source", "object_type", "action"]
    search_fields = ["=user_id", "=company_id"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    # Rol, estado y acceso al dashboard solo se cambian con los servicios
    # (apps.core.memberships, apps.core.dashboard_access), que validan las reglas (último
    # administrador, can_view_dashboard a False al cambiar de rol o retirar el acceso) y
    # dejan auditoría. El admin de Django no las aplica: aquí, solo lectura.
    readonly_fields = ("user", "role", "is_active", "can_view_dashboard", "can_manage_payroll")

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        # Sin rol editable, una membresía nueva no tendría rol válido: se crean por
        # invitación (apps.core.invitations).
        return False

    def has_delete_permission(self, request, obj=None):
        return False  # una membresía se desactiva (is_active), no se borra


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ["name", "subdomain", "tax_id", "base_currency", "is_active", "created_at"]
    search_fields = ["name", "subdomain", "tax_id"]
    inlines = [MembershipInline]

    def has_delete_permission(self, request, obj=None):
        return False  # una empresa se desactiva (is_active), no se borra

    def get_readonly_fields(self, request, obj=None):
        # La moneda base de una empresa existente solo se cambia con
        # apps.accounting.services.change_base_currency (que lo impide si hay asientos).
        # El subdominio es fijo (D-111): solo se cambia con el comando interno
        # change_company_subdomain (rol dueño, con auditoría).
        readonly = list(super().get_readonly_fields(request, obj))
        return [*readonly, "base_currency", "subdomain"] if obj is not None else readonly

    def save_model(self, request, obj, form, change):
        # RLS de core_company (migración core 0006): solo se modifica la empresa activa.
        if change:
            with company_context(obj):
                super().save_model(request, obj, form, change)
        else:
            super().save_model(request, obj, form, change)
