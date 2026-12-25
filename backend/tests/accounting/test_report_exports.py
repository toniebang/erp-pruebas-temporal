"""Exportación CSV de informes (libro diario, mayor y balance de comprobación).

Formato (BOM, ``;``, coma decimal, fechas DD/MM/AAAA, ``\\r\\n``, RFC 4180), metadatos,
negativos de storno, inyección de fórmulas, aislamiento entre empresas, permisos,
auditoría, tope de líneas, idioma, nombre del archivo, límite de frecuencia y coherencia
con el informe JSON.
"""

import csv
import datetime
import io
import re

import pytest

from apps.accounting import exports
from apps.core.models import AuditAction, AuditLog, Company, Role
from apps.core.tenancy import company_context
from tests.conftest import company_host

from .helpers import line, od_journal, post, reverse_entry
from .party_data import make_party
from .report_data import EXPECTED_TOTALS, build_books, make_chart

pytestmark = pytest.mark.django_db

BASE = "/api/accounting/reports"
PERIOD = "date_from=2026-01-01&date_to=2026-03-31"
EXPORTS = {
    "general-journal": f"{BASE}/general-journal/export/?{PERIOD}",
    "ledger": f"{BASE}/ledger/export/?{PERIOD}&account_code=571",
    "trial-balance": f"{BASE}/trial-balance/export/?{PERIOD}",
}
JSON = {
    "general-journal": f"{BASE}/general-journal/?{PERIOD}",
    "ledger": f"{BASE}/ledger/?{PERIOD}&account_code=571",
    "trial-balance": f"{BASE}/trial-balance/?{PERIOD}",
}
BOM = b"\xef\xbb\xbf"
GENERATED_RE = re.compile(r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2} \(Africa/Malabo\)$")
NOTICE = "Documento de trabajo: no es el libro legal. Los borradores no se incluyen."


def _client(client_for, user, company):
    return client_for(user, company)


@pytest.fixture
def api(admin_a, company_a, client_for):
    return _client(client_for, admin_a, company_a)


@pytest.fixture
def books(company_a, admin_a):
    return build_books(company_a, admin_a)


def _rows(content: bytes) -> list[list[str]]:
    assert content.startswith(BOM)
    text = content[len(BOM) :].decode("utf-8")
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=";"))


def _get_csv(api, url):
    response = api.get(url)
    assert response.status_code == 200, response.content
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    return response


def _split(rows):
    """(metadatos como dict, encabezados, filas de la tabla)."""
    blank = rows.index([])
    meta = {row[0]: row[1:] for row in rows[:blank]}
    return meta, rows[blank + 1], rows[blank + 2 :]


def _export_audits(company):
    with company_context(company):
        return list(AuditLog.objects.filter(action=AuditAction.EXPORT).order_by("id"))


# ----------------------------------------------------------- contenido exacto


@pytest.fixture
def small(company_a, admin_a):
    """Dos asientos y un storno, con textos que intentan inyectar fórmulas."""
    with company_context(company_a):
        Company.objects.update(tax_id="NIF-123", name="Empresa A; S.A.")
        acc = make_chart(admin_a)
        e1 = post(
            admin_a,
            [
                line(acc["571"], debit="1500.00", description="@cobro"),
                line(acc["701"], credit="1500.00", description='Venta "contado"'),
            ],
            date=datetime.date(2026, 1, 10),
            description="=HYPERLINK(1)",
            document_reference="+FAC-1",
        )
        e2 = reverse_entry(e1, date=datetime.date(2026, 1, 15), user=admin_a)
        e1.refresh_from_db()
        e2.refresh_from_db()
        # ``number`` lee el diario: se carga dentro del contexto de empresa (RLS).
        assert e1.journal and e2.journal
    return {"accounts": acc, "e1": e1, "e2": e2}


def test_general_journal_exact_content(api, small):
    e1, e2 = small["e1"], small["e2"]
    response = _get_csv(api, EXPORTS["general-journal"])
    content = response.content
    # BOM, separador, saltos \r\n y comillas RFC 4180 (nombre con ';').
    assert content.startswith(BOM)
    assert b"\r\n" in content and b"\n" not in content.replace(b"\r\n", b"")
    assert b'"Empresa A; S.A."' in content
    rows = _rows(content)
    meta, header, table = _split(rows)
    assert meta["Empresa"] == ["Empresa A; S.A."]
    assert meta["NIF"] == ["NIF-123"]
    assert meta["Informe"] == ["Libro diario general"]
    assert meta["Periodo"] == ["01/01/2026 - 31/03/2026"]
    assert meta["Moneda"] == ["XAF"]
    assert meta["Orden"] == ["Por fecha"]
    assert GENERATED_RE.match(meta["Generado"][0])
    last = api.get(JSON["general-journal"]).json()["last_posting_number"]
    assert meta["Foto fija"] == [f"Incluye hasta el nº {last} de la numeración general"]
    assert meta["Aviso"] == [NOTICE]
    assert header == [
        "Fecha",
        "Nº de registro",
        "Ejercicio",
        "Nº de asiento",
        "Diario",
        "Justificante",
        "Concepto",
        "Cuenta",
        "Nombre de la cuenta",
        "Código del tercero",
        "Tercero",
        "Concepto de la línea",
        "Debe",
        "Haber",
        "Storno de",
    ]
    r1, r2 = str(e1.registration_number), str(e2.registration_number)
    desc2 = e2.description
    assert table == [
        ["10/01/2026", r1, "2026", e1.number, "OD", "'+FAC-1", "'=HYPERLINK(1)", "571",
         "Caja sede", "", "", "'@cobro", "1500", "0", ""],
        ["10/01/2026", r1, "2026", e1.number, "OD", "'+FAC-1", "'=HYPERLINK(1)", "701",
         "Ventas de mercaderías", "", "", 'Venta "contado"', "0", "1500", ""],
        ["15/01/2026", r2, "2026", e2.number, "OD", e2.document_reference, exports.text_cell(desc2),
         "571", "Caja sede", "", "", "'@cobro", "-1500", "0", e1.number],
        ["15/01/2026", r2, "2026", e2.number, "OD", e2.document_reference, exports.text_cell(desc2),
         "701", "Ventas de mercaderías", "", "", 'Venta "contado"', "0", "-1500", e1.number],
        ["Total", "", "", "", "", "", "", "", "", "", "", "", "0", "0", ""],
    ]  # fmt: skip
    # Comillas dobladas (RFC 4180).
    assert b'"Venta ""contado"""' in content


def test_ledger_exact_content(api, small):
    e1, e2 = small["e1"], small["e2"]
    rows = _rows(_get_csv(api, EXPORTS["ledger"]).content)
    meta, header, table = _split(rows)
    assert meta["Informe"] == ["Libro mayor"]
    assert meta["Cuenta"] == ["571", "Caja sede"]
    assert meta["Saldos"] == ["positivo = deudor, negativo = acreedor"]
    assert meta["Aviso"] == [NOTICE]
    assert header[-4:] == ["Debe", "Haber", "Saldo", "Storno de"]
    assert len(header) == 16
    blank = [""] * 16
    assert table[0] == ["Saldo inicial", *blank[1:14], "0", ""]
    assert table[1][:5] == ["10/01/2026", str(e1.registration_number), "2026", e1.number, "OD"]
    assert table[1][12:] == ["1500", "0", "1500", ""]
    assert table[2][12:] == ["-1500", "0", "0", e1.number]
    assert table[2][3] == e2.number
    assert table[3] == ["Total del periodo", *blank[1:12], "0", "0", "", ""]
    assert table[4] == ["Saldo final", *blank[1:14], "0", ""]
    assert len(table) == 5


def test_trial_balance_exact_content(api, small):
    rows = _rows(_get_csv(api, EXPORTS["trial-balance"]).content)
    meta, header, table = _split(rows)
    assert meta["Informe"] == ["Balance de comprobación"]
    assert meta["Cuentas sin saldo ni movimientos"] == ["No"]
    assert meta["Nivel máximo (dígitos)"] == ["Todos"]
    assert header == [
        "Código",
        "Nombre",
        "Nivel",
        "Saldo inicial deudor",
        "Saldo inicial acreedor",
        "Movimientos Debe",
        "Movimientos Haber",
        "Saldo final deudor",
        "Saldo final acreedor",
    ]
    # Storno: los movimientos del periodo son netos (0) pero las cuentas siguen saliendo.
    assert table == [
        ["5", "Cuentas financieras", "1", "0", "0", "0", "0", "0", "0"],
        ["57", "Caja", "2", "0", "0", "0", "0", "0", "0"],
        ["571", "Caja sede", "3", "0", "0", "0", "0", "0", "0"],
        ["7", "Ingresos", "1", "0", "0", "0", "0", "0", "0"],
        ["70", "Ventas", "2", "0", "0", "0", "0", "0", "0"],
        ["701", "Ventas de mercaderías", "3", "0", "0", "0", "0", "0", "0"],
        ["Total", "", "", "0", "0", "0", "0", "0", "0"],
    ]


def test_negative_amounts_and_decimal_comma_in_eur(company_eur, ledger_eur, admin_a, client_for):
    """Moneda con decimales: coma decimal, sin miles, signo menos en el storno."""
    with company_context(company_eur):
        e1 = post(
            admin_a,
            [
                line(ledger_eur["571"], debit="1234567.89"),
                line(ledger_eur["701"], credit="1234567.89"),
            ],
            date=datetime.date(2026, 2, 1),
        )
        reverse_entry(e1, date=datetime.date(2026, 2, 2), user=admin_a)
    api = client_for(admin_a, company_eur)
    _, _, table = _split(_rows(_get_csv(api, EXPORTS["general-journal"]).content))
    amounts = [row[12:14] for row in table]
    assert amounts == [
        ["1234567,89", "0,00"],
        ["0,00", "1234567,89"],
        ["-1234567,89", "0,00"],
        ["0,00", "-1234567,89"],
        ["0,00", "0,00"],
    ]


# ------------------------------------------------------------- inyección


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_formula_prefixes_are_neutralized(prefix):
    assert exports.text_cell(f"{prefix}1+1") == f"'{prefix}1+1"


def test_safe_text_and_generated_values_are_untouched():
    assert exports.text_cell("Venta") == "Venta"
    assert exports.text_cell(None) == ""
    from decimal import Decimal

    assert exports.amount_cell(Decimal("-1500.00"), "XAF") == "-1500"
    content = exports.render([[exports.amount_cell(Decimal("-2.50"), "EUR"), "-x"]])
    assert content == BOM + b"-2,50;'-x\r\n"


def test_injection_in_account_and_party_names(api, company_a, admin_a):
    from apps.accounting import services

    with company_context(company_a):
        acc = make_chart(admin_a, [("4", "Terceros"), ("7", "I"), ("701", "@Ventas")])
        acc["411"] = services.create_account(
            code="411", name="=Clientes", user=admin_a, requires_party=True
        )
        party = make_party(admin_a, name="-Cliente malicioso")
        post(
            admin_a,
            [line(acc["411"], debit="10", party=party), line(acc["701"], credit="10")],
            date=datetime.date(2026, 1, 5),
        )
    _, _, table = _split(_rows(_get_csv(api, EXPORTS["general-journal"]).content))
    assert table[0][8] == "'=Clientes"
    assert table[0][10] == "'-Cliente malicioso"
    assert table[1][8] == "'@Ventas"
    _, _, balance = _split(_rows(_get_csv(api, EXPORTS["trial-balance"]).content))
    assert ["411", "'=Clientes"] in [row[:2] for row in balance]


# ------------------------------------------------------- coherencia con el JSON


def test_totals_match_json_reports(api, books):
    _, _, journal = _split(_rows(_get_csv(api, EXPORTS["general-journal"]).content))
    data = api.get(JSON["general-journal"]).json()
    assert journal[-1][12:14] == [data["totals"]["debit"], data["totals"]["credit"]]
    line_count = sum(len(e["lines"]) for e in data["results"])
    assert len(journal) - 1 == line_count  # todas (menos de una página en JSON)

    _, _, ledger = _split(_rows(_get_csv(api, EXPORTS["ledger"]).content))
    data = api.get(JSON["ledger"]).json()
    assert ledger[0][14] == data["opening_balance"]
    assert ledger[-2][12:14] == [data["totals"]["debit"], data["totals"]["credit"]]
    assert ledger[-1][14] == data["closing_balance"]
    assert [row[14] for row in ledger[1:-2]] == [r["balance"] for r in data["results"]]

    _, _, balance = _split(_rows(_get_csv(api, EXPORTS["trial-balance"]).content))
    data = api.get(JSON["trial-balance"]).json()
    assert tuple(balance[-1][3:]) == EXPECTED_TOTALS
    assert [row[0] for row in balance[:-1]] == [r["code"] for r in data["rows"]]
    # Advertencia de resultados de años anteriores, como el JSON.
    meta, _, _ = _split(_rows(_get_csv(api, EXPORTS["trial-balance"]).content))
    assert ("Advertencia" in meta) == (data["warning"] is not None)


def test_journal_export_is_not_paginated(api, company_a, admin_a, monkeypatch):
    """Más asientos que el tamaño máximo de página del JSON: salen todos."""
    monkeypatch.setattr("apps.accounting.reports.EXPORT_CHUNK_SIZE", 7)
    with company_context(company_a):
        acc = make_chart(admin_a, [("5", "F"), ("571", "Caja"), ("7", "I"), ("701", "Ventas")])
        for day in range(1, 26):
            for _ in range(5):
                post(
                    admin_a,
                    [line(acc["571"], debit="1"), line(acc["701"], credit="1")],
                    date=datetime.date(2026, 1, day),
                )
    _, _, table = _split(_rows(_get_csv(api, EXPORTS["general-journal"]).content))
    assert len(table) == 125 * 2 + 1
    assert table[-1][12:14] == ["125", "125"]
    dates = [row[0] for row in table[:-1]]
    parsed = [datetime.datetime.strptime(d, "%d/%m/%Y") for d in dates]
    assert parsed == sorted(parsed)
    _, _, ledger = _split(_rows(_get_csv(api, EXPORTS["ledger"]).content))
    assert len(ledger) == 125 + 3
    assert ledger[-1][14] == "125"


def test_registration_order(api, books):
    url = EXPORTS["general-journal"] + "&order=registration"
    meta, _, table = _split(_rows(_get_csv(api, url).content))
    assert meta["Orden"] == ["Por ejercicio y número de registro"]
    numbers = [int(row[1]) for row in table[:-1]]
    assert numbers == sorted(numbers)


# ----------------------------------------------------------- tope de líneas


@pytest.mark.parametrize("report", list(EXPORTS))
def test_line_cap(api, books, company_a, monkeypatch, report):
    monkeypatch.setattr(exports, "EXPORT_MAX_LINES", 2)
    response = api.get(EXPORTS[report])
    assert response.status_code == 400
    assert response["Content-Type"] == "application/json"
    assert response.json()["code"] == "export_too_large"
    assert "máximo para exportar es 2" in response.json()["detail"]
    assert _export_audits(company_a) == []


def test_line_cap_is_inclusive(api, small, monkeypatch):
    monkeypatch.setattr(exports, "EXPORT_MAX_LINES", 4)  # 4 líneas exactas
    assert api.get(EXPORTS["general-journal"]).status_code == 200
    monkeypatch.setattr(exports, "EXPORT_MAX_LINES", 3)
    assert api.get(EXPORTS["general-journal"]).status_code == 400


# --------------------------------------------------------------- idioma


def test_french_headers_and_metadata(api, small):
    meta, header, table = _split(
        _rows(_get_csv(api, EXPORTS["general-journal"] + "&language=fr").content)
    )
    assert meta["Rapport"] == ["Journal général"]
    assert meta["Période"] == ["01/01/2026 - 31/03/2026"]
    assert meta["Avertissement"][0].startswith("Document de travail")
    assert header[:2] == ["Date", "N° d’enregistrement"]
    assert header[12:14] == ["Débit", "Crédit"]
    assert table[0][8] == "Caja sede"  # los datos, tal cual
    assert table[0][12] == "1500"  # mismo formato numérico


def test_english_and_invalid_language(api, small):
    meta, header, _ = _split(
        _rows(_get_csv(api, EXPORTS["trial-balance"] + "&language=en").content)
    )
    assert meta["Report"] == ["Trial balance"]
    assert header[0] == "Code"
    response = api.get(EXPORTS["trial-balance"] + "&language=de")
    assert response.status_code == 400
    assert "language" in response.json()


def test_every_language_has_every_text():
    keys = set(exports.TEXTS["es"])
    for language in exports.LANGUAGES:
        assert set(exports.TEXTS[language]) == keys


# ------------------------------------------------------------ nombre del archivo


@pytest.mark.parametrize(
    ("report", "language", "expected"),
    [
        ("general-journal", "es", "empresa-a_libro-diario_2026-01-01_2026-03-31.csv"),
        ("ledger", "es", "empresa-a_libro-mayor-571_2026-01-01_2026-03-31.csv"),
        ("trial-balance", "es", "empresa-a_balance-comprobacion_2026-01-01_2026-03-31.csv"),
        ("general-journal", "fr", "empresa-a_journal-general_2026-01-01_2026-03-31.csv"),
        ("trial-balance", "en", "empresa-a_trial-balance_2026-01-01_2026-03-31.csv"),
    ],
)
def test_filename(api, books, report, language, expected):
    response = _get_csv(api, f"{EXPORTS[report]}&language={language}")
    assert response["Content-Disposition"] == f'attachment; filename="{expected}"'
    assert "no-store" in response["Cache-Control"]


def test_filename_is_ascii_safe():
    from apps.accounting.reports import Period

    period = Period(datetime.date(2026, 1, 1), datetime.date(2026, 1, 31))
    name = exports.filename('a"b/ñ', exports.REPORT_JOURNAL, "es", period)
    assert name == "ab_libro-diario_2026-01-01_2026-01-31.csv"


# ------------------------------------------------------------- auditoría


def test_each_export_is_audited(api, books, company_a, admin_a):
    _get_csv(api, EXPORTS["ledger"] + "&language=fr")
    _get_csv(api, EXPORTS["trial-balance"] + "&max_level=2&include_zero=true")
    _get_csv(api, EXPORTS["general-journal"])
    ledger, balance, journal = _export_audits(company_a)
    assert ledger.user_id == admin_a.pk
    assert ledger.object_type == "core.Company"
    assert ledger.object_id == str(company_a.pk)
    accounts = books["accounts"]
    assert ledger.changes == {
        "report": "ledger",
        "format": "csv",
        "date_from": "2026-01-01",
        "date_to": "2026-03-31",
        "filters": {"account": accounts["571"].pk, "account_code": "571"},
        "language": "fr",
        "last_posting_number": ledger.changes["last_posting_number"],
        "rows": 4,
    }
    assert ledger.changes["last_posting_number"] >= 9
    assert balance.changes["report"] == "trial_balance"
    assert balance.changes["filters"] == {"include_zero": True, "max_level": 2}
    assert journal.changes["filters"] == {"order": "date"}
    assert journal.changes["rows"] == 14  # 7 asientos del periodo


def test_failed_export_leaves_no_audit(api, books, company_a):
    assert api.get(f"{BASE}/ledger/export/?account_code=999999").status_code == 404
    assert api.get(EXPORTS["general-journal"] + "&page=2").status_code == 400
    assert _export_audits(company_a) == []


# --------------------------------------------------------- permisos y aislamiento


@pytest.mark.parametrize("report", list(EXPORTS))
@pytest.mark.parametrize("role", [Role.ADMIN, Role.ACCOUNTANT, Role.VIEWER])
def test_every_role_can_export(books, company_a, admin_a, user_with_role, client_for, role, report):
    user = admin_a if role == Role.ADMIN else user_with_role(role)
    _get_csv(_client(client_for, user, company_a), EXPORTS[report])


@pytest.mark.parametrize("report", list(EXPORTS))
def test_other_company_is_denied(books, company_a, admin_b, client_for, report):
    response = _client(client_for, admin_b, company_a).get(EXPORTS[report])
    assert response.status_code == 403
    assert response["Content-Type"] == "application/json"


@pytest.mark.parametrize("report", list(EXPORTS))
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_other_methods_are_denied(api, books, report, method):
    assert getattr(api, method)(EXPORTS[report], {}, format="json").status_code == 403


def test_isolation_between_companies(books, company_a, company_b, admin_b, client_for):
    """Cada empresa exporta solo lo suyo; una cuenta de otra empresa da 404."""
    with company_context(company_b):
        acc_b = make_chart(admin_b, [("5", "F"), ("571", "Caja B"), ("7", "I"), ("701", "V")])
        post(
            admin_b,
            [line(acc_b["571"], debit="9"), line(acc_b["701"], credit="9")],
            date=datetime.date(2026, 1, 3),
            journal=od_journal(),
            description="Solo de B",
        )
    api_b = client_for(admin_b, company_b)
    _, _, table = _split(_rows(_get_csv(api_b, EXPORTS["general-journal"]).content))
    assert [row[6] for row in table[:-1]] == ["Solo de B", "Solo de B"]
    assert table[-1][12:14] == ["9", "9"]
    other = books["accounts"]["571"].pk
    assert api_b.get(f"{BASE}/ledger/export/?account={other}").status_code == 404
    assert _get_csv(api_b, EXPORTS["ledger"]).content.count(b"Caja B") == 2  # metadatos y línea
    assert len(_export_audits(company_a)) == 0
    assert len(_export_audits(company_b)) == 2


def test_csv_accept_header_and_json_errors(api, books):
    response = api.get(EXPORTS["trial-balance"], HTTP_ACCEPT="text/csv")
    assert response.status_code == 200
    response = api.get(EXPORTS["trial-balance"] + "&foo=1", HTTP_ACCEPT="text/csv")
    assert response.status_code == 400
    assert response.json()["foo"] == ["Parámetro no admitido."]


def test_host_of_company_is_required(admin_a, client_for):
    assert client_for(admin_a).get(EXPORTS["trial-balance"]).status_code == 401


# ------------------------------------------------------------ límite de frecuencia


def test_export_has_its_own_throttle(api, books, settings):
    settings.ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE = "2/min"
    assert api.get(EXPORTS["trial-balance"]).status_code == 200
    assert api.get(EXPORTS["general-journal"]).status_code == 200
    assert api.get(EXPORTS["ledger"]).status_code == 429
    # Contador propio: el informe en pantalla sigue disponible.
    assert api.get(JSON["ledger"]).status_code == 200


def test_default_export_rate():
    from django.conf import settings

    assert settings.ACCOUNTING_REPORT_EXPORT_THROTTLE_RATE == "10/min"


def test_company_host_helper_used(company_a):
    assert company_host(company_a).startswith("empresa-a.")
