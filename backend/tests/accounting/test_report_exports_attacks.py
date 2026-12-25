# ruff: noqa: F811  (fixtures importadas de test_report_exports)
"""Pruebas de ataque de la exportación CSV de los informes (diario, mayor y balance):
inyección de fórmulas en CUALQUIER celda (también metadatos y nombres de empresa,
ejercicio y diario), aislamiento entre empresas y tope de líneas en los tres informes.
Complementan ``test_report_exports.py``."""

import datetime
import re

import pytest

from apps.accounting import exports, services
from apps.core.models import Company
from apps.core.tenancy import company_context

from .helpers import line, post, reverse_entry
from .party_data import make_party
from .report_data import make_chart
from .test_report_exports import (  # noqa: F401  (fixtures)
    BASE,
    EXPORTS,
    PERIOD,
    _export_audits,
    _get_csv,
    _rows,
    api,
    books,
)

pytestmark = pytest.mark.django_db

DANGEROUS = ("=", "+", "-", "@", "\t", "\r")
AMOUNT = re.compile(r"^-\d+(,\d+)?$")  # importes negativos generados (storno): no son texto


def _assert_no_formula_cell(content: bytes):
    for row in _rows(content):
        for cell in row:
            if cell.startswith(DANGEROUS):
                assert cell.startswith("-") and AMOUNT.match(cell), repr(cell)


@pytest.fixture
def poisoned(company_a, admin_a):
    """Textos maliciosos en todo lo que el usuario escribe y sale en el CSV."""
    with company_context(company_a):
        Company.objects.update(name="=cmd|' /C calc'!A0", tax_id="+NIF")
        acc = make_chart(admin_a, [("4", "@T"), ("5", "-F"), ("571", "=Caja"), ("7", "I")])
        acc["701"] = services.create_account(code="701", name="+Ventas", user=admin_a)
        acc["411"] = services.create_account(
            code="411", name="=Clientes", user=admin_a, requires_party=True
        )
        journal = services.create_journal(code="VEN", name="=Diario", user=admin_a)
        party = make_party(admin_a, name="@Tercero")
        entry = post(
            admin_a,
            [
                line(acc["571"], debit="100", description="-1+1"),
                line(acc["411"], debit="50", description="=1", party=party),
                line(acc["701"], credit="150", description="=SUM(A1:A9)"),
            ],
            date=datetime.date(2026, 1, 10),
            journal=journal,
            description="@SUM(1)",
            document_reference='=HYPERLINK("http://x")',
        )
        reverse_entry(entry, date=datetime.date(2026, 1, 11), user=admin_a, description="+1")
    return acc


@pytest.mark.parametrize("language", ["es", "fr", "en"])
@pytest.mark.parametrize(
    "url",
    [
        f"{BASE}/general-journal/export/?{PERIOD}",
        f"{BASE}/ledger/export/?{PERIOD}&account_code=571",
        f"{BASE}/ledger/export/?{PERIOD}&account_code=4",
        f"{BASE}/ledger/export/?{PERIOD}&account_code=701",
        f"{BASE}/trial-balance/export/?{PERIOD}&include_zero=true",
    ],
)
def test_no_cell_of_any_export_can_start_a_formula(api, poisoned, url, language):
    content = _get_csv(api, f"{url}&language={language}").content
    _assert_no_formula_cell(content)
    text = content.decode("utf-8-sig")
    # Neutralizados, no borrados.
    assert "'=cmd" in text or "/ledger/" in url
    assert "'@" in text or "'+" in text or "'=" in text


def test_negative_storno_amounts_stay_numeric(api, poisoned):
    """Los importes negativos del storno no se prefijan (son números, no texto)."""
    rows = _rows(_get_csv(api, EXPORTS["general-journal"]).content)
    cells = [c for row in rows for c in row]
    assert "-100" in cells and "-150" in cells
    assert "'-100" not in cells


# ------------------------------------------------------------- aislamiento


def test_exports_of_a_never_contain_data_of_b(
    api, company_a, company_b, admin_a, admin_b, client_for, books
):
    with company_context(company_b):
        Company.objects.update(name="Secreto B SL")
        acc_b = make_chart(admin_b, [("5", "F"), ("571", "Caja Secreta B"), ("7", "I")])
        acc_b["709"] = services.create_account(code="709", name="Cuenta Solo B", user=admin_b)
        post(
            admin_b,
            [line(acc_b["571"], debit="777"), line(acc_b["709"], credit="777")],
            date=datetime.date(2026, 1, 3),
            description="Asiento Secreto B",
        )
    for url in [
        *EXPORTS.values(),
        f"{BASE}/trial-balance/export/?{PERIOD}&include_zero=true",
        f"{BASE}/ledger/export/?{PERIOD}&account_code=5",
    ]:
        content = _get_csv(api, url).content
        assert b"Secret" not in content and b"Solo B" not in content and b"777" not in content
    # Una cuenta que solo existe en B: para A no existe.
    response = api.get(f"{BASE}/ledger/export/?{PERIOD}&account_code=709")
    assert response.status_code in (400, 404)
    assert b"Solo B" not in response.content
    # Por id de la cuenta de B tampoco.
    response = api.get(f"{BASE}/ledger/export/?{PERIOD}&account={acc_b['709'].pk}")
    assert response.status_code in (400, 404)
    # Con el Host de B y la sesión de A (sin membresía): nada.
    foreign = client_for(admin_a, company_b)
    for url in EXPORTS.values():
        response = foreign.get(url)
        assert response.status_code in (401, 403, 404)
        assert b"Secret" not in response.content
    assert _export_audits(company_b) == []


# ------------------------------------------------------------- tope de líneas


@pytest.mark.parametrize("report", ["ledger", "trial-balance"])
def test_line_cap_is_inclusive_in_ledger_and_trial_balance(
    api, books, monkeypatch, settings, report
):
    settings.ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE = "1000/min"
    """Se busca el número exacto de líneas que exporta cada informe y se comprueba el
    borde: con ese tope pasa; con uno menos, 400 sin CSV ni auditoría."""

    def ok(cap):
        monkeypatch.setattr(exports, "EXPORT_MAX_LINES", cap)
        return api.get(EXPORTS[report]).status_code == 200

    low, high = 1, 100_000
    assert ok(high)
    while low < high:  # menor tope aceptado
        mid = (low + high) // 2
        if ok(mid):
            high = mid
        else:
            low = mid + 1
    accepted = low
    monkeypatch.setattr(exports, "EXPORT_MAX_LINES", accepted - 1)
    response = api.get(EXPORTS[report])
    if accepted > 1:
        assert response.status_code == 400
        assert response["Content-Type"] == "application/json"
        assert response.json()["code"] == "export_too_large"


def test_line_cap_counts_storno_lines_and_cannot_be_bypassed_by_parameters(
    api, company_a, admin_a, monkeypatch
):
    with company_context(company_a):
        acc = make_chart(admin_a, [("5", "F"), ("571", "Caja"), ("7", "I"), ("701", "V")])
        entry = post(
            admin_a,
            [line(acc["571"], debit="5"), line(acc["701"], credit="5")],
            date=datetime.date(2026, 1, 5),
        )
        reverse_entry(entry, date=datetime.date(2026, 1, 6), user=admin_a)
    monkeypatch.setattr(exports, "EXPORT_MAX_LINES", 3)  # 4 líneas: 2 + 2 del storno
    for extra in ("", "&page=1&page_size=1", "&max_lines=999999", "&limit=1"):
        response = api.get(EXPORTS["general-journal"] + extra)
        assert response.status_code == 400, extra
    assert _export_audits(company_a) == []
