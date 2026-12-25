"""URLconf de pruebas con el admin montado (en pruebas DJANGO_ADMIN_ENABLED está
desactivado y config.urls no lo incluye)."""

from django.contrib import admin
from django.urls import path

from apps.core.middleware import ADMIN_URL
from config.urls import urlpatterns as base_urlpatterns

urlpatterns = [*base_urlpatterns, path(ADMIN_URL, admin.site.urls)]
