"""Plantilla del plan de cuentas SYSCOHADA (carga en una empresa sin cuentas).

Decisiones del usuario: carga a petición del administrador (API y comando); las clases 1 a
8 con las cuentas oficiales de 2, 3 y 4 cifras de
docs/normativa/plan-cuentas-syscohada-oficial.csv (la clase 9, optativa, queda fuera); las
cuentas con subcuentas solo agrupan y las demás admiten movimientos; nombres en español por
defecto (traducción de trabajo), con el francés oficial; un idioma solo se acepta si está
en el archivo para todas las cuentas; un registro de auditoría con todos los códigos y el
origen de la carga. Completar un plan que ya tiene cuentas: test_chart_template_complete.
"""

import copy
import csv
import json
import re
import unicodedata
from decimal import Decimal

import pytest
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from apps.accounting import chart_templates, services
from apps.accounting.chart_templates import ChartTemplateError
from apps.accounting.models import Account, Journal
from apps.accounting.services import AccountingError
from apps.core.exceptions import NotAuthorizedError
from apps.core.models import AuditAction, AuditLog, Company, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

pytestmark = pytest.mark.django_db

URL = "/api/accounting/accounts/load-template/"
TEMPLATE_FILE = chart_templates.TEMPLATES_DIR / "syscohada_2017.json"

CLASSES = [str(n) for n in range(1, 9)]  # sin la clase 9
# Cuentas de 2 dígitos de docs/normativa/plan-cuentas-syscohada.md (con nombre completo).
MAIN_ACCOUNTS = (
    [str(n) for n in range(10, 20)]
    + [str(n) for n in range(21, 30)]
    + [str(n) for n in range(31, 40)]
    + [str(n) for n in range(40, 50)]
    + [str(n) for n in range(50, 60)]
    + [str(n) for n in range(60, 70)]
    + ["70", "71", "72", "73", "75", "77", "78", "79"]
    + [str(n) for n in range(81, 90)]
)
# No existen en el plan oficial. La clase 9 (optativa) queda fuera por decisión del usuario.
NOT_OFFICIAL = ["20", "30", "74", "76", "80", "9", *[str(n) for n in range(90, 100)]]
# Subcuentas de ejemplo del libro («Marchandises A1»...): cada empresa pone las suyas.
EXAMPLES = {
    f"{parent}{n}"
    for parent in ("311", "312", "341", "342", "343", "344", "351", "352", "371")
    for n in (1, 2)
}
TOTAL = 1340
GROUPS = 284  # con subcuentas: solo agrupan


def _official() -> dict[str, str]:
    """Código -> nombre en francés de la lista oficial (2 cifras o más, clases 1 a 8)."""
    from django.conf import settings

    path = settings.BASE_DIR.parent / "docs/normativa/plan-cuentas-syscohada-oficial.csv"
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file, delimiter=";"))
    return {
        r["codigo"]: r["nombre_frances"]
        for r in rows
        if not r["codigo"].startswith("9") and len(r["codigo"]) > 1
    }


def _codes(company):
    with company_context(company):
        return list(Account.objects.order_by("code").values_list("code", flat=True))


def _load(company, user, **kwargs):
    with company_context(company):
        return services.load_chart_template(user=user, **kwargs)


def _client(client_for, user, company):
    client = client_for(user)
    client.credentials(
        HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
        HTTP_HOST=company_host(company),
    )
    return client


# --------------------------------------------------------------------- carga correcta


def test_load_creates_the_official_accounts_with_hierarchy(company_a, admin_a):
    accounts = _load(company_a, admin_a)
    assert len(accounts) == TOTAL
    expected = set(CLASSES) | (set(_official()) - EXAMPLES)
    assert set(_codes(company_a)) == expected
    assert set(CLASSES + MAIN_ACCOUNTS) <= expected
    with company_context(company_a):
        by_code = {a.code: a for a in Account.objects.select_related("parent")}
    for code, account in by_code.items():
        assert (account.parent.code if account.parent else "") == code[:-1]
    for code in NOT_OFFICIAL:
        assert code not in by_code
    assert all(a.is_active for a in by_code.values())


def test_names_are_loaded_in_spanish_by_default(company_a, admin_a):
    _load(company_a, admin_a)
    with company_context(company_a):
        names = dict(Account.objects.values_list("code", "name"))
    assert names["1"] == "Cuentas de recursos duraderos"
    assert names["4"] == "Cuentas de terceros"
    assert names["52"] == "Bancos"
    assert names["57"] == "Caja"
    assert names["70"] == "Ventas"
    assert names["44"] == "Estado y otras administraciones públicas"
    assert names["571"] == "Caja de la sede social"


def test_english_names_can_be_loaded(company_a, admin_a):
    _load(company_a, admin_a, language="en")
    with company_context(company_a):
        assert Account.objects.get(code="52").name == "Banks"
        assert Account.objects.get(code="41").name == "Customers and related accounts"


def test_french_names_can_be_loaded(company_a, admin_a):
    _load(company_a, admin_a, language="fr")
    with company_context(company_a):
        names = dict(Account.objects.values_list("code", "name"))
    assert names["57"] == "Caisse"
    assert names["44"] == "État et collectivités publiques"
    assert names["8"] == "Comptes des autres charges et des autres produits"


def test_groups_only_group_and_the_rest_admit_entries(company_a, admin_a, client_for):
    """Se contabiliza en las cuentas sin subcuentas; las demás solo agrupan."""
    _load(company_a, admin_a)
    with company_context(company_a):
        accounts = list(Account.objects.all())
    parents = {a.parent_id for a in accounts}
    assert all(a.allows_posting == (a.pk not in parents) for a in accounts)
    assert sum(not a.allows_posting for a in accounts) == GROUPS
    response = _client(client_for, admin_a, company_a).get(
        "/api/accounting/accounts/", {"code_prefix": "57"}
    )
    rows = {row["code"]: row["accepts_entries"] for row in response.json()["results"]}
    assert rows["57"] is False and rows["571"] is False
    assert rows["5711"] is True


def test_customer_and_supplier_accounts_require_a_party(company_a, admin_a):
    """Las subcuentas de 401 y 411 y las de anticipos (409 y 419): el SYSCOHADA pide cuenta
    individual y, sin el indicador, la línea no puede llevar tercero. Las demás de terceros
    (402, 404, 412...) están POR VERIFICAR: las marca el administrador."""
    _load(company_a, admin_a)
    with company_context(company_a):
        codes = list(Account.objects.filter(requires_party=True).values_list("code", flat=True))
        leaves = Account.objects.filter(code__regex=r"^(401|409|411|419).$").values_list(
            "code", flat=True
        )
        assert codes and set(codes) == set(leaves)


def test_an_entry_can_be_posted_right_after_the_load(company_a, admin_a):
    """El plan cargado sirve sin crear ninguna subcuenta."""
    _load(company_a, admin_a)
    with company_context(company_a):
        cash = Account.objects.get(code="5711")
        capital = Account.objects.get(code="1013")
        entry = services.create_entry(
            journal=Journal.objects.first(),
            date=services.today(),
            description="Aportación",
            document_reference="APORT-1",
            lines=[
                services.LineInput(account=cash, debit=Decimal(1000)),
                services.LineInput(account=capital, credit=Decimal(1000)),
            ],
            user=admin_a,
        )
        assert entry.pk


def test_accounts_created_after_the_load_hang_from_the_template(company_a, admin_a):
    _load(company_a, admin_a)
    with company_context(company_a):
        sub = services.create_account(code="52111", name="Banco local", user=admin_a)
        assert sub.parent.code == "5211"


def test_load_uses_few_queries(company_a, admin_a, django_assert_max_num_queries):
    """Un INSERT por nivel, no uno por cuenta."""
    chart_templates.load()
    with company_context(company_a), django_assert_max_num_queries(20):
        services.load_chart_template(user=admin_a)


def test_load_is_audited_with_one_record_that_lists_every_account(company_a, admin_a):
    with company_context(company_a):
        before = AuditLog.objects.count()
    _load(company_a, admin_a)
    chart = chart_templates.load()
    with company_context(company_a):
        (row,) = AuditLog.objects.order_by("id")[before:]
    assert row.action == AuditAction.LOAD_TEMPLATE
    assert row.object_type == "core.Company"
    assert row.object_id == str(company_a.pk)
    assert row.user_id == admin_a.pk
    changes = row.changes
    assert set(changes["codes"]) == {a.code for a in chart.accounts}
    assert changes["accounts_created"] == TOTAL
    assert len(changes["grouping_codes"]) == GROUPS
    assert "4111" in changes["party_codes"]
    assert changes["template"] == "syscohada_2017"
    assert changes["version"] == chart.version
    assert changes["status"] == chart.status
    assert changes["language"] == "es"
    assert changes["mode"] == "load"
    assert changes["omitted"] == {} and changes["adopted_children"] == {}
    assert changes["source"] == "service"  # llamada directa al servicio
    assert changes["os_user"] is None


# --------------------------------------------------------------------- rechazos


def test_second_load_is_rejected(company_a, admin_a):
    _load(company_a, admin_a)
    with company_context(company_a):
        audit_before = AuditLog.objects.count()
    with pytest.raises(AccountingError, match="ya tiene cuentas"):
        _load(company_a, admin_a)
    assert len(_codes(company_a)) == TOTAL
    with company_context(company_a):
        assert AuditLog.objects.count() == audit_before


def test_company_with_any_account_is_rejected(company_a, admin_a):
    with company_context(company_a):
        services.create_account(code="999", name="Cuenta previa", user=admin_a)
    with pytest.raises(AccountingError, match="ya tiene cuentas"):
        _load(company_a, admin_a)
    assert _codes(company_a) == ["999"]


def test_company_with_only_inactive_accounts_is_rejected(company_a, admin_a):
    with company_context(company_a):
        account = services.create_account(code="999", name="Cuenta previa", user=admin_a)
        services.set_account_active(account, is_active=False, user=admin_a)
    with pytest.raises(AccountingError, match="ya tiene cuentas"):
        _load(company_a, admin_a)


@pytest.mark.parametrize("language", ["de", "pt", "ES", "", "es-ES"])
def test_unavailable_language_is_rejected(company_a, admin_a, language):
    with pytest.raises(AccountingError, match="no está disponible"):
        _load(company_a, admin_a, language=language)
    assert _codes(company_a) == []


# --------------------------------------------------------------------- permisos


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_service_requires_admin(company_a, user_with_role, role):
    with pytest.raises(NotAuthorizedError):
        _load(company_a, user_with_role(role))
    assert _codes(company_a) == []


def test_service_rejects_user_without_membership(company_a, admin_b):
    with pytest.raises(NotAuthorizedError):
        _load(company_a, admin_b)
    assert _codes(company_a) == []


def test_api_admin_loads_the_template(company_a, admin_a, client_for):
    response = _client(client_for, admin_a, company_a).post(URL, {}, format="json")
    assert response.status_code == 201, response.content
    chart = chart_templates.load()
    assert response.json() == {
        "template": "syscohada_2017",
        "version": chart.version,
        "status": chart.status,
        "language": "es",
        "accounts_created": TOTAL,
    }
    assert len(_codes(company_a)) == TOTAL


def test_api_without_body_uses_spanish(company_a, admin_a, client_for):
    response = _client(client_for, admin_a, company_a).post(URL)
    assert response.status_code == 201, response.content
    assert response.json()["language"] == "es"


def test_api_language_fr(company_a, admin_a, client_for):
    response = _client(client_for, admin_a, company_a).post(URL, {"language": "fr"}, format="json")
    assert response.status_code == 201
    with company_context(company_a):
        assert Account.objects.get(code="52").name == "Banques"


@pytest.mark.parametrize(
    "body, message",
    [
        ({"language": "de"}, "no está disponible"),
        ({"language": "español"}, "código de 2 letras"),
        ({"language": "es", "extra": 1}, "Campo no admitido"),
    ],
)
def test_api_rejects_bad_requests(company_a, admin_a, client_for, body, message):
    response = _client(client_for, admin_a, company_a).post(URL, body, format="json")
    assert response.status_code == 400
    assert message in json.dumps(response.json(), ensure_ascii=False)
    assert _codes(company_a) == []


def test_api_rejects_company_with_accounts(company_a, admin_a, client_for):
    with company_context(company_a):
        services.create_account(code="571", name="Caja", user=admin_a)
    response = _client(client_for, admin_a, company_a).post(URL, {}, format="json")
    assert response.status_code == 400
    assert response.json() == {
        "code": "chart_not_empty",
        "detail": "La empresa ya tiene cuentas: la plantilla solo se carga en un plan de "
        "cuentas vacío.",
    }


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_api_denies_non_admin_roles(company_a, user_with_role, client_for, role):
    response = _client(client_for, user_with_role(role), company_a).post(URL, {}, format="json")
    assert response.status_code == 403
    assert response.json() == {"detail": "Tu rol no permite esta acción."}
    assert _codes(company_a) == []


def test_api_denies_users_of_other_companies(company_a, admin_b, client_for):
    response = _client(client_for, admin_b, company_a).post(URL, {}, format="json")
    assert response.status_code == 403
    assert _codes(company_a) == []


def test_api_requires_authentication(company_a):
    client = APIClient()
    client.credentials(HTTP_HOST=company_host(company_a))
    assert client.post(URL, {}, format="json").status_code == 401


@pytest.mark.parametrize("method", ["get", "put", "patch", "delete"])
def test_api_other_methods_are_denied(company_a, admin_a, client_for, method):
    response = getattr(_client(client_for, admin_a, company_a), method)(URL)
    assert response.status_code == 403
    assert _codes(company_a) == []


def test_api_load_is_throttled(company_a, admin_a, client_for, settings):
    from django.core.cache import cache

    settings.ACCOUNTING_WRITE_THROTTLE_RATE = "1/min"
    cache.clear()
    client = _client(client_for, admin_a, company_a)
    assert client.post(URL, {}, format="json").status_code == 201
    assert client.post(URL, {}, format="json").status_code == 429


# --------------------------------------------------------------------- aislamiento


def test_load_only_affects_the_active_company(company_a, company_b, admin_a, admin_b):
    with company_context(company_b):
        services.create_account(code="571", name="Caja B", user=admin_b)
    _load(company_a, admin_a)
    assert _codes(company_b) == ["571"]
    with company_context(company_b):
        assert not AuditLog.objects.filter(action=AuditAction.LOAD_TEMPLATE).exists()


def test_each_company_loads_its_own_chart(company_a, company_b, admin_a, admin_b):
    _load(company_a, admin_a)
    _load(company_b, admin_b, language="fr")
    assert _codes(company_a) == _codes(company_b)
    with company_context(company_a):
        assert Account.objects.get(code="52").name == "Bancos"
    with company_context(company_b):
        assert Account.objects.get(code="52").name == "Banques"
        assert Account.objects.filter(company_id=company_a.pk).count() == 0


def test_api_with_header_of_another_company_does_not_load_there(
    company_a, company_b, admin_a, client_for
):
    response = _client(client_for, admin_a, company_b).post(URL, {}, format="json")
    assert response.status_code == 403
    assert _codes(company_a) == _codes(company_b) == []


# --------------------------------------------------------------------- comando


def test_command_loads_the_template(company_a, admin_a, capsys):
    call_command("load_chart_template", company=company_a.pk, user="ADMIN.A@example.com")
    assert f"{TOTAL} cuentas" in capsys.readouterr().out
    assert len(_codes(company_a)) == TOTAL


def test_command_with_language(company_a, admin_a):
    call_command("load_chart_template", company=company_a.pk, user=admin_a.email, language="fr")
    with company_context(company_a):
        assert Account.objects.get(code="57").name == "Caisse"


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_command_requires_admin_role(company_a, user_with_role, role):
    user = user_with_role(role)
    with pytest.raises(CommandError, match="rol"):
        call_command("load_chart_template", company=company_a.pk, user=user.email)
    assert _codes(company_a) == []


def test_command_rejects_user_of_another_company(company_a, admin_b):
    with pytest.raises(CommandError, match="acceso"):
        call_command("load_chart_template", company=company_a.pk, user=admin_b.email)


def test_command_rejects_unknown_user_and_company(company_a, admin_a):
    with pytest.raises(CommandError, match="No existe un usuario"):
        call_command("load_chart_template", company=company_a.pk, user="nadie@example.com")
    with pytest.raises(CommandError, match="No existe la empresa"):
        call_command("load_chart_template", company=10**9, user=admin_a.email)


def test_command_rejects_company_with_accounts_and_bad_language(company_a, admin_a):
    with pytest.raises(CommandError, match="no está disponible"):
        call_command("load_chart_template", company=company_a.pk, user=admin_a.email, language="de")
    call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    with pytest.raises(CommandError, match="ya tiene cuentas"):
        call_command("load_chart_template", company=company_a.pk, user=admin_a.email)


def test_command_rejects_inactive_company(company_a, admin_a):
    # La RLS de core_company solo deja modificar la empresa activa.
    with company_context(company_a):
        assert Company.objects.update(is_active=False) == 1
    with pytest.raises(CommandError, match="acceso"):
        call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    assert _codes(company_a) == []


def test_command_requires_its_arguments():
    with pytest.raises(CommandError):
        call_command("load_chart_template")


# --------------------------------------------------------------------- archivo JSON


@pytest.fixture(scope="module")
def raw():
    return json.loads(TEMPLATE_FILE.read_text(encoding="utf-8"))


def test_file_is_valid_and_matches_its_name(raw):
    chart = chart_templates.load("syscohada_2017")
    assert chart.template == raw["template"] == TEMPLATE_FILE.stem
    assert "syscohada_2017" in chart_templates.available_templates()


def test_file_metadata(raw):
    assert "traducciones POR VERIFICAR" in raw["status"]
    assert raw["version"]
    assert raw["date"]
    assert raw["sources"] and all(s["url"].startswith("https://") for s in raw["sources"])
    assert raw["languages"] == ["es", "fr", "en"]


def test_file_codes_are_the_official_ones_without_gaps(raw):
    codes = [a["code"] for a in raw["accounts"]]
    assert len(codes) == len(set(codes)) == TOTAL
    assert all(re.fullmatch(r"[1-8][0-9]{0,3}", c) for c in codes)
    assert all(len(c) == 1 or c[:-1] in codes for c in codes)
    assert {c for c in codes if len(c) == 1} == set(CLASSES)
    assert {c for c in codes if len(c) == 2} == set(MAIN_ACCOUNTS)
    assert {c for c in codes if len(c) > 1} == set(_official()) - EXAMPLES


def test_file_has_every_declared_language_without_control_characters(raw):
    languages = raw["languages"]
    texts = [raw["title"]] + [a["name"] for a in raw["accounts"]]
    for names in texts:
        assert set(names) == set(languages)
        for text in names.values():
            assert text and text == text.strip() and len(text) <= 200
            assert not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in text)
    meta = [raw["version"], raw["status"], raw["notes"]] + [
        s[k] for s in raw["sources"] for k in ("title", "url")
    ]
    assert not any(unicodedata.category(ch) in ("Cc", "Cf") for text in meta for ch in text)


def _stems(text: str) -> set[str]:
    """Comienzo de cada palabra larga, sin tildes ni mayúsculas (el libro escribe muchas
    cuentas en mayúsculas, sin acentos y con el singular y el plural mezclados)."""
    text = unicodedata.normalize("NFD", text.lower().replace("œ", "oe"))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return {word[:5] for word in re.findall(r"[a-z]+", text) if len(word) > 3}


# Erratas del libro corregidas en la plantilla.
FRENCH_FIXES = {
    "130": "Résultat en instance d'affectation",  # «insance»
    "393": "Dépréciations des stocks d'autres approvisionnements",  # «appovisionnements»
    "3352": "Emballages récupérables non identifiables",  # «rcupérables»
    "4794": "Diminution des dettes financières",  # repite el nombre de la 4793
}


def test_file_french_names_keep_the_words_of_the_official_list(raw):
    """El libro abrevia muchas subcuentas (1411 «État»): la plantilla puede completar el
    nombre con el de su cuenta, pero no perder ninguna palabra del oficial."""
    official = _official()
    names = {a["code"]: a["name"]["fr"] for a in raw["accounts"] if len(a["code"]) > 1}
    lost = {
        code: (name, official[code])
        for code, name in names.items()
        if not _stems(official[code]) <= _stems(name)
    }
    assert {code: names[code] for code in lost} == FRENCH_FIXES


def _extra(code):
    return {"code": code, "name": {"es": "x", "fr": "x", "en": "x"}}


def _mutated(raw, fn):
    data = copy.deepcopy(raw)
    fn(data)
    return data


@pytest.mark.parametrize(
    "mutation, message",
    [
        (lambda d: d["accounts"].append(_extra("52")), "repetido"),
        (lambda d: d["accounts"].append(_extra("521")), "repetido"),
        (lambda d: d["accounts"].append(_extra("52111")), "1 al 9"),
        (lambda d: d["accounts"].append(_extra("7611")), "su cuenta 761"),
        (lambda d: d["accounts"].append(_extra("999")), "su cuenta 99"),
        (lambda d: d["accounts"][0].__setitem__("requires_party", True), "solo agrupa"),
        (lambda d: d["accounts"][-1].__setitem__("requires_party", False), "solo puede ser true"),
        (lambda d: d["accounts"][-1].__setitem__("extra", True), "code y name"),
        (lambda d: d["accounts"].append(_extra("0")), "1 al 9"),
        (lambda d: d["accounts"].append(_extra("9")), "sin ninguna cuenta"),
        (lambda d: d.__setitem__("date", "2026-12-5"), "AAAA-MM-DD"),
        (lambda d: d.__setitem__("date", "20261205"), "AAAA-MM-DD"),
        (lambda d: d.__setitem__("date", "2026-W49-6"), "AAAA-MM-DD"),
        (lambda d: d.__setitem__("date", "２０２６-12-05"), "AAAA-MM-DD"),
        (lambda d: d.__setitem__("date", 20261205), "AAAA-MM-DD"),
        (lambda d: d["accounts"].append(_extra("５")), "no válido"),
        (
            lambda d: d["accounts"].__setitem__(0, {"code": "1", "name": {"es": "Cuentas"}}),
            "exactamente los idiomas",
        ),
        (
            lambda d: d["accounts"][9]["name"].__setitem__("de", "Capital"),
            "exactamente los idiomas",
        ),
        (lambda d: d["accounts"][9]["name"].__setitem__("es", "Capi​tal"), "control"),
        (lambda d: d["accounts"][9]["name"].__setitem__("es", "Capital\n"), "espacios"),
        (lambda d: d["accounts"][9]["name"].__setitem__("es", ""), "vacío"),
        (lambda d: d["accounts"][9]["name"].__setitem__("es", "x" * 201), "200"),
        (lambda d: d["accounts"].pop(0), "clase 1"),
        (lambda d: d["languages"].append("es"), "languages"),
        (lambda d: d.pop("version"), "Faltan"),
        (lambda d: d.__setitem__("date", "05/12/2026"), "AAAA-MM-DD"),
        (lambda d: d["sources"].append({"title": "x", "url": "http://x"}), "https"),
        (lambda d: d.__setitem__("template", "otra"), "archivo"),
    ],
)
def test_parser_rejects_invalid_templates(raw, mutation, message):
    with pytest.raises(ChartTemplateError, match=message):
        chart_templates.parse(_mutated(raw, mutation), expected_name="syscohada_2017")


@pytest.mark.parametrize("name", ["../settings", "SYSCOHADA", "no_existe", ""])
def test_unknown_or_unsafe_template_names_are_rejected(name):
    with pytest.raises(ChartTemplateError):
        chart_templates.load(name)


def test_adding_a_language_needs_no_code_change(raw, company_a, admin_a, monkeypatch):
    """Con "de" en el archivo (declarado y en todas las cuentas), el servicio lo acepta."""
    data = copy.deepcopy(raw)
    data["languages"].append("de")
    data["title"]["de"] = "SYSCOHADA chart of accounts"
    for account in data["accounts"]:
        account["name"]["de"] = f"Account {account['code']}"
    chart = chart_templates.parse(data, expected_name="syscohada_2017")
    monkeypatch.setattr(chart_templates, "load", lambda name="syscohada_2017": chart)
    _load(company_a, admin_a, language="de")
    with company_context(company_a):
        assert Account.objects.get(code="52").name == "Account 52"


# --------------------------------------------------------------------- revisión 2b-2b


@pytest.mark.parametrize(
    "code, name",
    [
        ("12", "Resultados de ejercicios anteriores pendientes de aplicación"),
        ("16", "Préstamos y deudas asimiladas"),
        ("17", "Deudas por arrendamiento financiero (location-acquisition)"),
        ("44", "Estado y otras administraciones públicas"),
        ("50", "Valores negociables a corto plazo (títulos de colocación)"),
        ("51", "Efectos y valores al cobro"),
        ("58", "Cajas de anticipos, acreditivos y traspasos internos de fondos"),
        ("78", "Traspasos de gastos"),
    ],
)
def test_translations_decided_by_the_user(code, name):
    chart = chart_templates.load()
    assert next(a for a in chart.accounts if a.code == code).names["es"] == name


def test_cached_template_is_immutable():
    chart = chart_templates.load()
    account = chart.accounts[0]
    with pytest.raises(TypeError):
        account.names["es"] = "Otro"
    with pytest.raises(TypeError):
        chart.title["es"] = "Otro"
    with pytest.raises(TypeError):
        chart.sources[0]["url"] = "https://otra"
    with pytest.raises(AttributeError):
        account.code = "99"
    assert chart_templates.load() is chart
    assert chart_templates.load().accounts[0].names["es"] == account.names["es"]


def test_api_load_audits_source_api(company_a, admin_a, client_for):
    assert _client(client_for, admin_a, company_a).post(URL, {}, format="json").status_code == 201
    with company_context(company_a):
        row = AuditLog.objects.get(action=AuditAction.LOAD_TEMPLATE)
    assert row.changes["source"] == "api"
    assert row.changes["os_user"] is None


def test_command_audits_source_and_os_user(company_a, admin_a, monkeypatch):
    import getpass

    monkeypatch.setattr(getpass, "getuser", lambda: "operador-servidor")
    call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    with company_context(company_a):
        row = AuditLog.objects.get(action=AuditAction.LOAD_TEMPLATE)
    assert row.changes["source"] == "command"
    assert row.changes["os_user"] == "operador-servidor"
    assert row.user_id == admin_a.pk


def test_command_survives_an_unknown_os_user(company_a, admin_a, monkeypatch):
    import getpass

    def fail():
        raise OSError("sin usuario")

    monkeypatch.setattr(getpass, "getuser", fail)
    call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    with company_context(company_a):
        row = AuditLog.objects.get(action=AuditAction.LOAD_TEMPLATE)
    assert row.changes["os_user"] == "desconocido"


@pytest.mark.parametrize("content", ["{no es json", '{"template": "syscohada_2017"}', "￾"])
def test_command_with_corrupt_template_is_a_command_error(
    company_a, admin_a, tmp_path, monkeypatch, content
):
    (tmp_path / "syscohada_2017.json").write_text(content, encoding="utf-8")
    monkeypatch.setattr(chart_templates, "TEMPLATES_DIR", tmp_path)
    chart_templates.load.cache_clear()
    try:
        with pytest.raises(CommandError, match="plantilla"):
            call_command("load_chart_template", company=company_a.pk, user=admin_a.email)
    finally:
        chart_templates.load.cache_clear()
    assert _codes(company_a) == []


def test_service_rejects_unknown_source(company_a, admin_a):
    with pytest.raises(ValueError, match="Origen"):
        _load(company_a, admin_a, source="cron")
    assert _codes(company_a) == []
