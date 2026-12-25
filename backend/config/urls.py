from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from apps.accounting.dashboard_views import DashboardView
from apps.core.middleware import ADMIN_URL

urlpatterns = [
    path("api/", include("apps.core.urls")),
    path("api/accounting/", include("apps.accounting.urls")),
    # Dashboard de Inicio (función C): /api/dashboard/ (la actividad, en apps.core.urls).
    path("api/dashboard/", DashboardView.as_view(), name="dashboard"),
    # Terceros (función 5): /api/parties/
    path("api/", include("apps.parties.urls")),
    path("api/payroll/", include("apps.payroll.urls")),
    # Facturación (función 6a): /api/invoicing/
    path("api/invoicing/", include("apps.invoicing.urls")),
]

if settings.ADMIN_ENABLED:
    # Solo responde en settings.ADMIN_HOST (apps.core.middleware.AdminHostMiddleware).
    urlpatterns.append(path(ADMIN_URL, admin.site.urls))
