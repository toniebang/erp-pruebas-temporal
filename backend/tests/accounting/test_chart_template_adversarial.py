"""Pruebas adversariales de la plantilla del plan de cuentas y de load_chart_template
(complementan test_chart_template.py).

- JSON manipulado: claves extra (p. ej. un "parent" que contradiga el código), idiomas
  que faltan en el título, tipos erróneos, caracteres de control e invisibles.
- Atomicidad: un fallo a mitad de la carga no deja cuentas ni auditoría.
- Comando: superusuario sin membresía, membresía inactiva, idioma con espacios.
"""

import copy
import json

import pytest
from django.core.management import CommandError, call_command

from apps.accounting import chart_templates, services
from apps.accounting.chart_templates import ChartTemplateError
from apps.accounting.models import Account
from apps.core.models import AuditLog, Membership, Role, TenantQuerySet
from apps.core.tenancy import company_context
from tests.conftest import company_host

pytestmark = pytest.mark.django_db

TEMPLATE_FILE = chart_templates.TEMPLATES_DIR / "syscohada_2017.json"


@pytest.fixture(scope="module")
def raw():
    return json.loads(TEMPLATE_FILE.read_text(encoding="utf-8"))


def _mutated(raw, fn):
    data = copy.deepcopy(raw)
    fn(data)
    return data


def _account(data, code):
    return next(a for a in data["accounts"] if a["code"] == code)


def _codes(company):
    with company_context(company):
        return list(Account.objects.order_by("code").values_list("code", flat=True))


# --------------------------------------------------------------------- JSON manipulado


@pytest.mark.parametrize(
    "mutation, message",
    [
        # Un "parent" explícito que contradiga el código no se admite: el padre sale
        # siempre del código.
        (lambda d: _account(d, "52").__setitem__("parent", "6"), "code y name"),
        (lambda d: d["title"].pop("fr"), "exactamente los idiomas"),
        (lambda d: _account(d, "52")["name"].pop("fr"), "exactamente los idiomas"),
        (lambda d: _account(d, "52").__setitem__("code", 52), "no válido"),
        (lambda d: _account(d, "52").__setitem__("code", " 52"), "no válido"),
        (lambda d: _account(d, "52").__setitem__("code", "-5"), "no válido"),
        (lambda d: _account(d, "52").__setitem__("code", ""), "no válido"),
        (lambda d: _account(d, "52")["name"].__setitem__("fr", "Banques‮"), "control"),
        (lambda d: _account(d, "52")["name"].__setitem__("fr", "﻿Banques"), "control"),
        (lambda d: _account(d, "52")["name"].__setitem__("fr", "Ban\x00ques"), "control"),
        (lambda d: _account(d, "52")["name"].__setitem__("fr", "Ban\tques"), "control"),
        (lambda d: _account(d, "52")["name"].__setitem__("es", 52), "vacío"),
        (lambda d: _account(d, "52")["name"].__setitem__("es", " "), "espacios"),
        (lambda d: d["title"].__setitem__("es", "Plan\x1b[31m"), "control"),
        (lambda d: d.__setitem__("version", 1), "version"),
        (lambda d: d.__setitem__("status", "borrador\n"), "status"),
        (lambda d: d.__setitem__("languages", []), "languages"),
        (lambda d: d.__setitem__("languages", "es"), "languages"),
        (lambda d: d.__setitem__("accounts", []), "accounts"),
        (lambda d: d.__setitem__("sources", []), "sources"),
        (lambda d: d.__setitem__("date", "2026-02-30"), "AAAA-MM-DD"),
        (lambda d: d.__setitem__("date", None), "AAAA-MM-DD"),
    ],
    ids=[
        "parent-explicito",
        "titulo-sin-fr",
        "cuenta-sin-fr",
        "codigo-numero",
        "codigo-espacio",
        "codigo-negativo",
        "codigo-vacio",
        "bidi-202e",
        "bom",
        "nul",
        "tab",
        "nombre-no-texto",
        "solo-nbsp",
        "escape-ansi-titulo",
        "version-numero",
        "status-salto",
        "idiomas-vacio",
        "idiomas-texto",
        "cuentas-vacio",
        "fuentes-vacio",
        "fecha-inexistente",
        "fecha-nula",
    ],
)
def test_parser_rejects_manipulated_templates(raw, mutation, message):
    with pytest.raises(ChartTemplateError, match=message):
        chart_templates.parse(_mutated(raw, mutation), expected_name="syscohada_2017")


def test_parser_rejects_a_child_whose_class_is_missing(raw):
    """Sin la clase 5 en la plantilla, sus cuentas 5x no se pueden colgar de nada."""
    data = _mutated(
        raw, lambda d: d.__setitem__("accounts", [a for a in d["accounts"] if a["code"] != "5"])
    )
    with pytest.raises(ChartTemplateError, match="clase 5"):
        chart_templates.parse(data, expected_name="syscohada_2017")


def test_children_listed_before_their_class_are_loaded_after_it(
    raw, company_a, admin_a, monkeypatch
):
    """El orden del archivo no importa: las clases se crean antes que sus cuentas."""
    data = copy.deepcopy(raw)
    data["accounts"].reverse()
    chart = chart_templates.parse(data, expected_name="syscohada_2017")
    monkeypatch.setattr(chart_templates, "load", lambda name="syscohada_2017": chart)
    with company_context(company_a):
        services.load_chart_template(user=admin_a)
        assert Account.objects.get(code="52").parent.code == "5"


@pytest.mark.parametrize("separator", [" ", " "])
def test_parser_rejects_unicode_line_separators(raw, separator):
    data = _mutated(
        raw, lambda d: _account(d, "52")["name"].__setitem__("fr", f"Ban{separator}ques")
    )
    with pytest.raises(ChartTemplateError, match="control"):
        chart_templates.parse(data, expected_name="syscohada_2017")


# --------------------------------------------------------------------- atomicidad


def _fail_on_the_third_level(monkeypatch):
    """La carga inserta por niveles: falla en el tercero, con dos ya insertados."""
    original = TenantQuerySet.bulk_create
    calls = []

    def flaky(self, objs, *args, **kwargs):
        calls.append(len(objs))
        if len(calls) == 3:
            raise RuntimeError("fallo simulado a mitad")
        return original(self, objs, *args, **kwargs)

    monkeypatch.setattr(TenantQuerySet, "bulk_create", flaky)
    return calls


def test_failure_in_the_middle_of_the_load_leaves_nothing(company_a, admin_a, monkeypatch):
    with company_context(company_a):
        audit_before = AuditLog.objects.count()
    with monkeypatch.context() as patch:
        calls = _fail_on_the_third_level(patch)
        with pytest.raises(RuntimeError), company_context(company_a):
            services.load_chart_template(user=admin_a)
    assert len(calls) == 3
    assert _codes(company_a) == []
    with company_context(company_a):
        assert AuditLog.objects.count() == audit_before
        # Y después se puede cargar con normalidad.
        assert len(services.load_chart_template(user=admin_a)) == len(
            chart_templates.load().accounts
        )


def test_api_failure_in_the_middle_of_the_load_is_500_and_leaves_nothing(
    company_a, admin_a, client_for, monkeypatch
):
    calls = _fail_on_the_third_level(monkeypatch)
    client = client_for(admin_a)
    response = client.post(
        "/api/accounting/accounts/load-template/",
        {},
        format="json",
        HTTP_HOST=company_host(company_a),
    )
    assert response.status_code == 500
    assert len(calls) == 3
    assert "fallo simulado" not in response.content.decode()
    assert _codes(company_a) == []


def test_template_cache_is_not_poisoned_by_a_load(company_a, admin_a):
    """La plantilla está en caché (lru_cache): cargarla no altera el objeto en caché."""
    before = copy.deepcopy([(a.code, dict(a.names)) for a in chart_templates.load().accounts])
    with company_context(company_a):
        services.load_chart_template(user=admin_a, language="fr")
    after = [(a.code, dict(a.names)) for a in chart_templates.load().accounts]
    assert after == before


# --------------------------------------------------------------------- comando


def test_command_rejects_superuser_without_membership(company_a, make_user):
    root = make_user("root@example.com", is_superuser=True, is_staff=True)
    with pytest.raises(CommandError, match="acceso"):
        call_command("load_chart_template", company=company_a.pk, user=root.email)
    assert _codes(company_a) == []


def test_command_rejects_admin_with_inactive_membership(company_a, admin_a):
    Membership.objects.filter(user=admin_a, company=company_a).update(is_active=False)
    with pytest.raises(CommandError, match="acceso"):
        call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    assert _codes(company_a) == []


def test_command_rejects_inactive_user(company_a, admin_a):
    admin_a.is_active = False
    admin_a.save(update_fields=["is_active"])
    with pytest.raises(CommandError, match="No existe un usuario activo"):
        call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    assert _codes(company_a) == []


@pytest.mark.parametrize("language", ["es ", "fr\n", "ES", "e"])
def test_command_rejects_language_not_exactly_in_the_template(company_a, admin_a, language):
    with pytest.raises(CommandError, match="no está disponible"):
        call_command(
            "load_chart_template", company=company_a.pk, user=admin_a.email, language=language
        )
    assert _codes(company_a) == []


@pytest.mark.parametrize("company", [0, -1])
def test_command_rejects_non_positive_company_ids(admin_a, company):
    with pytest.raises(CommandError, match="No existe la empresa"):
        call_command("load_chart_template", company=company, user=admin_a.email)


def test_command_admin_of_b_cannot_load_into_a_even_if_member_of_a_as_viewer(
    company_a, company_b, admin_b
):
    Membership.objects.create(user=admin_b, company=company_a, role=Role.VIEWER)
    with pytest.raises(CommandError, match="rol"):
        call_command("load_chart_template", company=company_a.pk, user=admin_b.email)
    assert _codes(company_a) == []
    assert _codes(company_b) == []


def test_command_loads_only_into_the_target_company(company_a, company_b, admin_a):
    Membership.objects.create(user=admin_a, company=company_b, role=Role.ADMIN)
    call_command("load_chart_template", company=company_b.pk, user=admin_a.email)
    assert _codes(company_a) == []
    assert len(_codes(company_b)) == len(chart_templates.load().accounts)


def test_account_name_with_unicode_line_separator_is_rejected(company_a, admin_a):
    with company_context(company_a), pytest.raises(services.AccountingError):
        services.create_account(code="521", name="Banco local", user=admin_a)
