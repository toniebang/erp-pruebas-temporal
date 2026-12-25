from rest_framework import serializers

from . import two_factor
from .models import Membership


class MeCompanySerializer(serializers.ModelSerializer):
    """Empresa del Host en ``/api/me/``: solo los datos que necesita la interfaz."""

    id = serializers.IntegerField(source="company.id")
    name = serializers.CharField(source="company.name")
    subdomain = serializers.CharField(source="company.subdomain")
    base_currency = serializers.CharField(source="company.base_currency")

    class Meta:
        model = Membership
        fields = ["id", "name", "subdomain", "base_currency"]


class MeSerializer(serializers.ModelSerializer):
    """``/api/me/`` (D-111): el usuario, la empresa del Host y su rol en ella. Cada
    dirección es una zona aislada: NO se listan las demás empresas del usuario. Se
    serializa una ``Membership`` activa (la de ``resolve_membership``)."""

    id = serializers.IntegerField(source="user.id")
    email = serializers.EmailField(source="user.email")
    full_name = serializers.CharField(source="user.full_name")
    company = serializers.SerializerMethodField()
    # Acceso EFECTIVO al dashboard de Inicio (D-186): true para los administradores y
    # para quien lo tenga concedido. La interfaz decide con él qué Inicio muestra; el
    # backend lo vuelve a exigir en /api/dashboard/.
    can_view_dashboard = serializers.BooleanField(source="has_dashboard_access")

    class Meta:
        model = Membership
        fields = ["id", "email", "full_name", "company", "role", "can_view_dashboard"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["two_factor"] = two_factor.summary(instance)
        if instance.can_manage_payroll:
            data["can_manage_payroll"] = True
        return data

    def get_company(self, membership):
        return MeCompanySerializer(membership).data
