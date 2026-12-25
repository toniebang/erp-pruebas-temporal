from rest_framework.routers import SimpleRouter

from .advances import AdvanceViewSet, LoanViewSet
from .incidents import IncidentViewSet
from .monthly_views import MonthlyViewSet
from .payroll_settings import PayrollSettingsViewSet
from .views import EmployeeViewSet

router = SimpleRouter()
router.register("employees", EmployeeViewSet, basename="payroll-employee")
router.register("incidents", IncidentViewSet, basename="payroll-incident")
router.register("advances", AdvanceViewSet, basename="payroll-advance")
router.register("loans", LoanViewSet, basename="payroll-loan")
router.register("monthly", MonthlyViewSet, basename="payroll-monthly")
router.register("settings", PayrollSettingsViewSet, basename="payroll-settings")
urlpatterns = router.urls
