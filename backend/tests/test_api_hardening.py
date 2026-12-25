"""Endurecimiento de la API (revisión de seguridad de la 2b-1).

- Tamaño máximo del cuerpo de las peticiones (413).
- Throttle de login con cuerpo JSON que no es un objeto (400, no 500).
- Tiempos máximos de la conexión de la aplicación y su validación.
- Company sin acceso masivo por descuido (manager que exige empresa activa).
- Permiso por acción: HEAD como GET en APIViews; acción None en ViewSets denegada.
- Admin: no se borran empresas ni membresías.
"""

import importlib
import inspect
import json

import pytest
from django.conf import settings
from django.contrib import admin
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from rest_framework import serializers as drf_serializers
from rest_framework.test import APIClient

from apps.core.models import Company, Membership
from apps.core.tenancy import NoActiveCompanyError, company_context
from tests.conftest import HOST_A, company_host

pytestmark = pytest.mark.django_db

ACCOUNTS = "/api/accounting/accounts/"


def _company_client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


# ------------------------------------------------------------------ tamaño de petición


def test_body_larger_than_limit_by_content_length_gives_413(admin_a, company_a, client_for):
    client = _company_client(client_for, admin_a, company_a)
    body = json.dumps({"code": "9", "name": "x" * settings.API_MAX_BODY_BYTES})
    response = client.post(ACCOUNTS, body, content_type="application/json")
    assert response.status_code == 413
    assert response.json() == {"detail": "La petición es demasiado grande."}


def test_body_with_understated_content_length_is_rejected_without_500(
    admin_a, company_a, client_for
):
    """Django solo lee lo declarado en Content-Length: el cuerpo queda truncado (400)."""
    client = _company_client(client_for, admin_a, company_a)
    body = json.dumps({"code": "9", "name": "x" * settings.API_MAX_BODY_BYTES})
    response = client.post(ACCOUNTS, body, content_type="application/json", CONTENT_LENGTH="100")
    assert response.status_code == 400


@pytest.mark.parametrize("declared", [None, "", "abc", "10"])
def test_parser_stops_reading_at_the_limit(declared):
    """Sin Content-Length fiable (chunked, ASGI, cabecera falsa) se corta al leer."""
    import io

    from rest_framework.test import APIRequestFactory

    from apps.core.parsers import RequestTooLarge, SizeLimitedJSONParser

    request = APIRequestFactory().post("/")
    if declared is None:
        request.META.pop("CONTENT_LENGTH", None)
    else:
        request.META["CONTENT_LENGTH"] = declared
    big = io.BytesIO(json.dumps(["x" * settings.API_MAX_BODY_BYTES]).encode())
    with pytest.raises(RequestTooLarge):
        SizeLimitedJSONParser().parse(big, parser_context={"request": request})
    small = io.BytesIO(b'{"a": 1}')
    assert SizeLimitedJSONParser().parse(small, parser_context={"request": request}) == {"a": 1}


def test_worst_case_entry_of_500_lines_fits_in_the_limit():
    """500 líneas con todos los campos al máximo y conceptos que JSON escapa (\\uXXXX)."""
    line = {
        "account": 2**63 - 1,
        "debit": "9" * 18 + ".99",
        "credit": "0",
        "description": "é" * 255,
        "currency": "EUR",
        "amount_currency": "9" * 18 + ".99",
        "exchange_rate": "9" * 10 + "." + "9" * 8,
    }
    body = {"date": "2026-03-02", "description": "é" * 255, "lines": [line] * 500}
    size = len(json.dumps(body).encode())  # ensure_ascii: el peor caso
    assert size < settings.API_MAX_BODY_BYTES * 0.9


def test_form_encoded_bodies_are_not_accepted(admin_a, company_a, client_for):
    client = _company_client(client_for, admin_a, company_a)
    response = client.post(ACCOUNTS, {"code": "9", "name": "X"})  # multipart
    assert response.status_code == 415


@pytest.mark.parametrize("body", ["[]", '["a@example.com"]', '"texto"', "3"])
def test_login_with_non_object_json_gives_400(body):
    response = APIClient(HTTP_HOST=HOST_A).post(
        "/api/auth/login/", body, content_type="application/json"
    )
    assert response.status_code == 400


# --------------------------------------------------------------------------- timeouts


def test_app_connection_has_all_timeouts():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_setting('lock_timeout'), current_setting('statement_timeout'), "
            "current_setting('idle_in_transaction_session_timeout')"
        )
        assert cursor.fetchone() == ("5s", "30s", "1min")


@pytest.mark.parametrize("value", ["5", "5 s", "5s; DROP", "-5s", "5h", "", "5s -c x=1"])
def test_invalid_timeout_values_are_rejected_at_startup(value):
    base = importlib.import_module("config.settings.base")
    with pytest.raises(ImproperlyConfigured):
        base.pg_duration("DB_LOCK_TIMEOUT", value)


@pytest.mark.parametrize("value", ["500ms", "5s", "2min"])
def test_valid_timeout_values_are_accepted(value):
    base = importlib.import_module("config.settings.base")
    assert base.pg_duration("DB_LOCK_TIMEOUT", value) == value


# ------------------------------------------------------------------- Company protegida


def test_company_objects_without_active_company_fails(company_a, company_b):
    with pytest.raises(NoActiveCompanyError):
        list(Company.objects.all())


def test_company_objects_only_sees_the_active_company(company_a, company_b):
    with company_context(company_a):
        assert list(Company.objects.values_list("pk", flat=True)) == [company_a.pk]


def test_company_all_objects_is_explicit(company_a, company_b):
    assert {company_a.pk, company_b.pk} <= set(Company.all_objects.values_list("pk", flat=True))


def _api_serializer_classes():
    for module_name in ("apps.core.serializers", "apps.accounting.serializers"):
        module = importlib.import_module(module_name)
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, drf_serializers.BaseSerializer) and cls.__module__ == module_name:
                yield cls


def _walk(serializer):
    for field in serializer.fields.values():
        yield field
        child = getattr(field, "child", None) or getattr(field, "child_relation", None)
        if isinstance(field, drf_serializers.BaseSerializer) and hasattr(field, "fields"):
            yield from _walk(field)
        elif isinstance(child, drf_serializers.BaseSerializer) and hasattr(child, "fields"):
            yield from _walk(child)


@pytest.mark.parametrize("cls", list(_api_serializer_classes()), ids=lambda c: c.__name__)
def test_no_api_serializer_exposes_a_company_queryset(cls):
    """Ningún serializer de la API es de Company ni tiene un campo relacional con un
    queryset de Company (permitiría elegir o enumerar empresas ajenas)."""
    assert getattr(getattr(cls, "Meta", None), "model", None) is not Company
    with company_context(Company.all_objects.create(name="Contexto")):
        for field in _walk(cls()):
            queryset = getattr(field, "queryset", None)
            assert queryset is None or queryset.model is not Company, (cls, field)


# ------------------------------------------------------------------ permiso por acción


def test_head_on_apiview_is_treated_as_get(admin_a, company_a, client_for):
    client = _company_client(client_for, admin_a, company_a)
    assert client.head("/api/audit-log/").status_code == 200


def test_viewset_action_none_is_denied_even_if_method_name_is_mapped(
    admin_a, company_a, client_for, monkeypatch
):
    """En un ViewSet, un método sin acción (PUT) no puede colarse por el nombre del método."""
    from apps.accounting.views import AccountViewSet

    monkeypatch.setitem(AccountViewSet.action_roles, "put", ("admin",))
    client = _company_client(client_for, admin_a, company_a)
    assert client.put(ACCOUNTS, {}, format="json").status_code == 403


# --------------------------------------------------------------------------- admin


def test_admin_cannot_delete_companies_or_memberships():
    company_admin = admin.site._registry[Company]
    assert company_admin.has_delete_permission(request=None) is False
    inlines = [i(Company, admin.site) for i in company_admin.inlines]
    membership_inline = next(i for i in inlines if i.model is Membership)
    assert membership_inline.has_delete_permission(request=None) is False


# ------------------------------------------------------------------ JSON muy anidado


def test_deeply_nested_json_gives_400(admin_a, company_a, client_for):
    client = _company_client(client_for, admin_a, company_a)
    body = "[" * 100_000 + "]" * 100_000  # cabe en el límite de tamaño
    response = client.post(ACCOUNTS, body, content_type="application/json")
    assert response.status_code == 400
    assert response.json() == {"detail": "JSON demasiado anidado."}


# ------------------------------------------------------- límite de escrituras: formato


@pytest.mark.parametrize("value", ["60", "60/minute", "60 /min", "-1/min", "60/min;x", ""])
def test_invalid_write_throttle_rate_is_rejected_at_startup(value):
    base = importlib.import_module("config.settings.base")
    with pytest.raises(ImproperlyConfigured):
        base.throttle_rate("ACCOUNTING_WRITE_THROTTLE_RATE", value)


@pytest.mark.parametrize("value", ["60/min", "1/s", "100/hour", "1000/day", "5/m", "2/sec"])
def test_valid_write_throttle_rates_are_accepted(value):
    base = importlib.import_module("config.settings.base")
    assert base.throttle_rate("ACCOUNTING_WRITE_THROTTLE_RATE", value) == value


def test_cache_cannot_cull_throttle_counters():
    options = settings.CACHES["default"].get("OPTIONS", {})
    assert options.get("MAX_ENTRIES", 300) >= 1_000_000
