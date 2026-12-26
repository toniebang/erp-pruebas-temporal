from django.urls import path
from rest_framework.routers import SimpleRouter

from . import report_views, views
from .closing import CloseStatusView

# SimpleRouter: sin vista raíz (la de DefaultRouter no pasa por los permisos de empresa).
router = SimpleRouter()
router.register("accounts", views.AccountViewSet, basename="account")
router.register("journals", views.JournalViewSet, basename="journal")
router.register("entries", views.JournalEntryViewSet, basename="entry")
# Ejercicios y periodos (función 4a).
router.register("fiscal-years", views.FiscalYearViewSet, basename="fiscal-year")
router.register("periods", views.AccountingPeriodViewSet, basename="period")

# Informes de solo lectura (función 3).
report_urls = [
    path(
        "fiscal-years/<int:pk>/close-status/",
        CloseStatusView.as_view(),
        name="fiscal-year-close-status",
    ),
    path(
        "reports/general-journal/",
        report_views.GeneralJournalView.as_view(),
        name="report-general-journal",
    ),
    path(
        "reports/centralization/",
        report_views.CentralizationView.as_view(),
        name="report-centralization",
    ),
    path("reports/ledger/", report_views.LedgerView.as_view(), name="report-ledger"),
    path(
        "reports/trial-balance/",
        report_views.TrialBalanceView.as_view(),
        name="report-trial-balance",
    ),
    # Balance y cuenta de resultados (función 9.2).
    path(
        "reports/financial-statements/",
        report_views.FinancialStatementsView.as_view(),
        name="report-financial-statements",
    ),
    # Textos de las notas (función 9.5); las cifras van en el informe.
    path(
        "fiscal-years/<int:pk>/notes/",
        report_views.StatementNotesView.as_view(),
        name="fiscal-year-notes",
    ),
    path(
        "reports/financial-statements/export/",
        report_views.FinancialStatementsExportView.as_view(),
        name="report-financial-statements-export",
    ),
    # Exportación CSV (decisión del usuario): libro diario, mayor y balance.
    path(
        "reports/general-journal/export/",
        report_views.GeneralJournalExportView.as_view(),
        name="report-general-journal-export",
    ),
    path(
        "reports/ledger/export/",
        report_views.LedgerExportView.as_view(),
        name="report-ledger-export",
    ),
    path(
        "reports/trial-balance/export/",
        report_views.TrialBalanceExportView.as_view(),
        name="report-trial-balance-export",
    ),
    # Informes por tercero (función 5).
    path(
        "reports/party-ledger/",
        report_views.PartyLedgerView.as_view(),
        name="report-party-ledger",
    ),
    path(
        "reports/party-balance/",
        report_views.PartyBalanceView.as_view(),
        name="report-party-balance",
    ),
]

urlpatterns = router.urls + report_urls
