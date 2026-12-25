from rest_framework.routers import SimpleRouter

from . import views

# SimpleRouter: sin vista raíz (la de DefaultRouter no pasa por los permisos de empresa).
router = SimpleRouter()
router.register("parties", views.PartyViewSet, basename="party")

urlpatterns = router.urls
