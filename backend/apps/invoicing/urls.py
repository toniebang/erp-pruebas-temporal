from django.urls import path
from rest_framework.routers import SimpleRouter

from . import purchase_views, views

# SimpleRouter: sin vista raíz (la de DefaultRouter no pasa por los permisos de empresa).
router = SimpleRouter()
router.register("invoices", views.InvoiceViewSet, basename="invoice")
router.register(
    "purchase-invoices", purchase_views.PurchaseInvoiceViewSet, basename="purchase-invoice"
)

urlpatterns = [
    path("settings/", views.InvoicingSettingsView.as_view(), name="invoicing-settings"),
    path(
        "company-profile/",
        views.CompanyFiscalProfileView.as_view(),
        name="invoicing-company-profile",
    ),
    path(
        "reports/issued-invoices/",
        views.IssuedInvoicesBookView.as_view(),
        name="invoicing-issued-invoices-book",
    ),
    path(
        "purchase-settings/",
        purchase_views.PurchasingSettingsView.as_view(),
        name="invoicing-purchase-settings",
    ),
    path(
        "reports/received-invoices/",
        purchase_views.ReceivedInvoicesBookView.as_view(),
        name="invoicing-received-invoices-book",
    ),
    *router.urls,
]
