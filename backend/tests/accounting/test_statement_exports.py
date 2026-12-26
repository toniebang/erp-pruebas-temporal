"""Balance y cuenta de resultados en PDF y Excel (función 9.3): mismas cifras que el
informe, avisos, textos seguros, permisos, auditoría y límite de frecuencia."""

import datetime
import io
import re
import zipfile
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from pypdf import PdfReader

from apps.accounting import note_exports, services, statement_exports, statements
from apps.accounting.models import AccountingPeriod, FiscalYear
from apps.accounting.report_views import ReportExportView
from apps.core.models import AuditAction, AuditLog, Role
from apps.core.tenancy import company_context

from .test_statements import END_LAST_YEAR, LAST_YEAR, Books, _party

pytestmark = pytest.mark.django_db

D = Decimal
URL = "/api/accounting/reports/financial-statements/export/"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


@pytest.fixture
def books(company_a, admin_a):
    return Books(company_a, admin_a)


@pytest.fixture
def api(books, admin_a, client_for):
    return client_for(admin_a, books.company)


@pytest.fixture
def trading(books):
    """Dos ejercicios de una pyme, con inmovilizado, clientes, proveedores y personal."""
    books.move("521", "101", 50_000_000, date=LAST_YEAR)
    books.move("2441", "521", 12_000_000, date=LAST_YEAR)
    books.move("601", "401", 18_500_000, date=LAST_YEAR)
    books.move("411", "701", 31_250_000, date=LAST_YEAR)
    books.move("6813", "28441", 2_400_000, date=END_LAST_YEAR)
    # Cierre de 2025 y reparto a resultados anteriores en 2026.
    books.entry(
        ("701", 31_250_000),
        ("601", -18_500_000),
        ("6813", -2_400_000),
        ("131", -10_350_000),
        date=END_LAST_YEAR,
    )
    books.move("131", "121", 10_350_000)
    books.move("521", "411", 25_000_000)
    books.move("401", "521", 15_000_000)
    books.move("601", "401", 22_750_000)
    books.move("411", "701", 40_100_000)
    books.move("661", "422", 6_300_000)
    books.move("622", "521", 3_600_000)
    books.move("571", "521", 850_000)
    books.move("6813", "28441", 2_400_000)
    return books


def get(api, year, **params):
    query = {"fiscal_year": year.pk, "file_type": "pdf", **params}
    return api.get(URL, query)


def pages(response) -> list[str]:
    reader = PdfReader(io.BytesIO(response.content))
    return [re.sub(r"[\s\u00a0\u202f]+", " ", page.extract_text()) for page in reader.pages]


def _xml(content: bytes):
    return ElementTree.fromstring(content)  # noqa: S314  (archivo que acabamos de generar)


class Sheets:
    """Lectura directa del XML del libro: valor y tipo exactos de cada celda."""

    def __init__(self, content: bytes):
        self.zip = zipfile.ZipFile(io.BytesIO(content))
        root = _xml(self.zip.read("xl/sharedStrings.xml"))
        self.strings = ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")) for si in root]
        book = _xml(self.zip.read("xl/workbook.xml"))
        self.names = [sheet.get("name") for sheet in book.find("m:sheets", NS)]

    def rows(self, name: str) -> list[list]:
        path = f"xl/worksheets/sheet{self.names.index(name) + 1}.xml"
        root = _xml(self.zip.read(path))
        assert not list(root.iter(f"{{{NS['m']}}}f")), "sin fórmulas"
        result = []
        for row in root.iter(f"{{{NS['m']}}}row"):
            cells = []
            for cell in row:
                value = cell.find("m:v", NS)
                if value is None:
                    cells.append(None)
                elif cell.get("t") == "s":
                    cells.append(self.strings[int(value.text)])
                else:
                    cells.append(D(value.text))
            result.append(cells)
        return result

    def line(self, name: str, ref: str) -> list:
        return next(row for row in self.rows(name) if row and row[0] == ref)


# ------------------------------------------------------------------------ cifras


def test_pdf_has_every_statement_with_heading_on_every_page(api, trading):
    response = get(api, trading.year(2026))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Cache-Control"].startswith("no-store")
    assert re.search(
        r'filename="[a-z0-9-]+_estados-financieros_2026-01-01_2026-12-31\.pdf"',
        response["Content-Disposition"],
    )
    texts = pages(response)
    # Los cuatro estados, la ficha R4 y las notas (``test_notes``).
    assert "Ficha R4" in texts[4] and "Notas a los estados financieros" in texts[5]
    for text, title in zip(
        texts,
        ("Balance: activo", "Balance: pasivo", "Cuenta de resultados", "Flujos de tesorería"),
        strict=False,
    ):
        assert title in text
        assert trading.company.name in text
        assert "termina el 31/12/2026" in text
        assert "Duración en meses: 12" in text
        assert "Importes en XAF" in text
        assert "PROVISIONAL" in text
        assert "31/12/2025" in text  # el ejercicio anterior, al lado


def test_pdf_and_excel_show_the_figures_of_the_report(api, trading):
    year = trading.year(2026)
    report = trading.report()
    text = " ".join(pages(get(api, year)))
    book = Sheets(get(api, year, file_type="xlsx").content)
    assert book.names[:4] == ["Activo", "Pasivo", "Resultados", "Flujos"]
    assert book.names[4:] == ["Ficha R4", "Notas", "Detalle por cuenta"]
    for statement, sheet in zip(statement_exports.STATEMENTS, book.names, strict=False):
        for item in getattr(report, statement):
            values = [item.current.value, item.previous.value]
            if statement == "assets":
                values = [item.current.gross, item.current.contra, *values]
            total = item.row.kind in statement_exports.SUMS
            if not any(values) and not total:
                assert item.row.ref not in [row[0] for row in book.rows(sheet) if row]
                continue
            shown = book.line(sheet, item.row.ref)
            assert shown[1] == item.row.es
            assert shown[2:] == [value if value or total else None for value in values]
            for value in values:
                if value:
                    assert f"{value:,.0f}".replace(",", ".") in text


def test_accounts_sheet_adds_up_to_the_lines(api, trading):
    book = Sheets(get(api, trading.year(2026), file_type="xlsx").content)
    details = [row for row in book.rows("Detalle por cuenta") if len(row) == 9][1:]
    assert ["Activo", "AM"] in [row[:2] for row in details]
    for sheet in ("Activo", "Pasivo", "Resultados"):
        for ref in {row[1] for row in details if row[0] == sheet}:
            net = sum((row[7] or 0) for row in details if row[:2] == [sheet, ref])
            shown = book.line(sheet, ref)[4 if sheet == "Activo" else 2]
            assert net == (shown or 0), ref


def test_first_year_has_no_previous_column(api, trading):
    year = trading.first_year()
    assert trading.report(year.start_date.year).previous_year is None
    book = Sheets(get(api, year, file_type="xlsx").content)
    assert len(book.line("Activo", "BZ")) == 5
    assert len(book.line("Pasivo", "DZ")) == 3
    assert get(api, year).status_code == 200


def test_lines_without_amount_only_on_request(api, trading):
    year = trading.year(2026)
    short = Sheets(get(api, year, file_type="xlsx").content)
    full = Sheets(get(api, year, file_type="xlsx", include_zero="true").content)
    refs = [item.row.ref for item in trading.report().assets]
    assert [row[0] for row in full.rows("Activo") if row and row[0] in refs] == refs
    assert len(short.rows("Activo")) < len(full.rows("Activo"))
    assert "Fondo de comercio" in " ".join(pages(get(api, year, include_zero="true")))
    assert "Fondo de comercio" not in " ".join(pages(get(api, year)))


def test_closed_year_without_notices_is_not_provisional(api, trading):
    year = trading.year(2025)
    with company_context(trading.company):
        # Los cierres van en orden: también los de los años anteriores.
        periods = AccountingPeriod.objects.filter(end_date__lte=year.end_date)
        for period in periods.order_by("start_date"):
            services.close_period(period, user=trading.user)
    text = " ".join(pages(get(api, year)))
    assert "PROVISIONAL" not in text and "Avisos" not in text
    assert "Ejercicio cerrado el 31/12/2025" in text


def test_notices_go_apart_and_every_page_says_so(api, trading):
    trading.move("185", "521", 100)  # con línea
    trading.move("475", "521", 700)  # sin línea en el SYSCOHADA
    trading.move("521", "411", 90_000_000)  # clientes con saldo a su favor
    texts = pages(get(api, trading.year(2026)))
    assert all("Hay puntos por revisar" in text for text in texts)
    assert "Avisos" in texts[-1] and "475 Cuenta 475: 700 XAF" in texts[-1]
    assert "no cuadra" in texts[-1] and "419" in texts[-1]
    assert not any("475 Cuenta" in text for text in texts[:-1])
    book = Sheets(get(api, trading.year(2026), file_type="xlsx").content)
    assert book.names[-1] == "Avisos"
    assert any("475 Cuenta 475" in row[0] for row in book.rows("Avisos") if row)


def test_cash_flow_notices(api, books):
    books.move("585", "521", 700)
    mixed = books.entry(("2441", 100), ("521", -20), ("162", -80))
    text = pages(get(api, books.year(2026)))[-1]
    assert "no coincide con la del balance. Diferencia: -700 XAF" in text
    assert f"movimientos del año: {mixed.number}." in text
    book = Sheets(get(api, books.year(2026), file_type="xlsx").content)
    assert book.line("Flujos", "FG")[2:] == [D(-100), None]


def test_line_cited_by_a_notice_is_printed_even_at_zero(api, books):
    first, second = (_party(books, name, is_customer=True) for name in ("C1", "C2"))
    with company_context(books.company):
        books.account("4111", requires_party=True)
    books.entry(("4111", 100, first), ("701", -100))
    books.entry(("521", 100), ("4111", -100, second))
    book = Sheets(get(api, books.year(2026), file_type="xlsx").content)
    assert book.line("Activo", "BI")[1:] == ["Clientes", None, None, None, None]
    notices = [row[0] for row in book.rows("Avisos") if row]
    assert any("restados de «Clientes»" in text for text in notices)


def test_notice_says_when_the_list_of_entries_is_cut(api, books, monkeypatch):
    monkeypatch.setattr(statements, "MAX_LISTED_ENTRIES", 2)
    books.move("521", "701", 1_000)
    for _ in range(3):
        books.move("701", "121", 100)
    text = " ".join(pages(get(api, books.year(2026))))
    assert "La lista se limita a los 2 primeros asientos." in text


def test_notices_are_computed_once_per_file(api, books, monkeypatch):
    """Rehacerlos en cada página costaría páginas x cuentas sin línea."""
    calls = []
    original = statement_exports._Document.cited_lines
    monkeypatch.setattr(
        statement_exports._Document,
        "cited_lines",
        lambda self: calls.append(1) or original(self),
    )
    books.move("585", "701", 1_000)
    texts = pages(get(api, books.year(2026)))
    # Cuatro estados, la ficha R4, las notas y los avisos.
    assert len(texts) == 7
    # Una por cada estado, otra para contar las filas de cada uno y una para los avisos.
    assert len(calls) == 9


def test_long_statement_repeats_the_heading(api, trading, monkeypatch):
    monkeypatch.setattr(statement_exports, "LEADING", 40.0)
    texts = pages(get(api, trading.year(2026), include_zero="true"))
    texts = texts[: next(n for n, text in enumerate(texts) if "Ficha R4" in text)]
    assert len(texts) > 4
    assert all("Importes en XAF" in text and "Ref." in text for text in texts)
    refs = [item.row.ref for item in trading.report().income]
    income = " ".join(text for text in texts if "Cuenta de resultados" in text)
    assert all(re.search(rf"\b{ref}\b", income) for ref in refs)


# ------------------------------------------------------------------------ textos


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_languages(api, trading, language):
    texts = statement_exports.TEXTS[language]
    response = get(api, trading.year(2026), language=language)
    assert texts["income"] in pages(response)[2].replace(" :", " :")
    book = Sheets(get(api, trading.year(2026), language=language, file_type="xlsx").content)
    assert book.names == [
        texts[key] for key in (f"{statement}_sheet" for statement in statement_exports.STATEMENTS)
    ] + [
        note_exports.TEXTS[language]["list_sheet"],
        note_exports.TEXTS[language]["notes_sheet"],
        texts["accounts_sheet"],
    ]


def test_every_language_has_every_text_and_valid_sheet_names():
    keys = {language: set(texts) for language, texts in statement_exports.TEXTS.items()}
    assert set(keys) == {"es", "fr", "en"}
    assert keys["es"] == keys["fr"] == keys["en"]
    for texts in statement_exports.TEXTS.values():
        names = [text for key, text in texts.items() if key.endswith("_sheet")] + [texts["notices"]]
        assert len({name.lower() for name in names}) == len(names)
        assert all(len(name) <= 31 and not re.search(r"[\[\]:*?/\\]", name) for name in names)
        assert "&" not in texts["footer"]  # el pie de Excel usa & como código


@pytest.mark.parametrize("name", ["=1+1", "@SUM(A1)", "http://example.com", "{=1}", "+34"])
def test_account_names_never_become_formulas_or_links(api, books, name):
    with company_context(books.company):
        books.accounts["571"] = services.create_account(code="571", name=name, user=books.user)
    books.move("571", "101", 5)
    content = get(api, books.year(2026), file_type="xlsx").content
    book = Sheets(content)  # ``rows`` comprueba que no hay fórmulas
    assert name in [row[4] for row in book.rows("Detalle por cuenta") if len(row) == 9]
    assert not any("hyperlink" in part.lower() for part in book.zip.namelist())
    assert b"<hyperlink" not in book.zip.read("xl/worksheets/sheet4.xml")


def test_amount_beyond_excel_precision_is_text_not_rounded(api, books):
    books.move("521", "101", D("1234567890123456"))
    books.move("501", "101", D("999999999999999"))
    details = Sheets(get(api, books.year(2026), file_type="xlsx").content).rows(
        "Detalle por cuenta"
    )
    by_code = {row[3]: row for row in details if len(row) == 9}
    assert by_code["521"][7] == "1.234.567.890.123.456"
    assert by_code["501"][7] == D("999999999999999")
    text = " ".join(pages(get(api, books.year(2026))))
    assert "1.234.567.890.123.456" in text


# ------------------------------------------------------ permisos, auditoría, límites


@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
def test_same_roles_as_the_report(trading, user_with_role, client_for, role):
    user = user_with_role(role)
    assert get(client_for(user, trading.company), trading.year(2026)).status_code == 200


def test_payroll_role_and_other_companies_are_denied(
    trading, user_with_role, client_for, admin_b, company_b
):
    year = trading.year(2026)
    hr = user_with_role(Role.HR)
    assert get(client_for(hr, trading.company), year).status_code == 403
    assert get(client_for(admin_b, trading.company), year).status_code == 403
    # Ejercicio de otra empresa: el mismo 404 que uno que no existe.
    other = client_for(admin_b, company_b)
    foreign, missing = get(other, year), other.get(URL, {"fiscal_year": 999999, "file_type": "pdf"})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


@pytest.mark.parametrize("file_type", ["pdf", "xlsx"])
def test_each_export_is_audited(api, trading, file_type):
    year = trading.year(2026)
    get(api, year, file_type=file_type)
    with company_context(trading.company):
        entry = AuditLog.objects.filter(action=AuditAction.EXPORT).get()
    assert entry.changes["report"] == "financial_statements"
    assert entry.changes["format"] == file_type
    assert entry.changes["filters"] == {"fiscal_year": year.pk, "include_zero": False}


def test_failed_export_leaves_no_audit(api, trading):
    assert get(api, trading.year(2026), fiscal_year=999999).status_code == 404
    with company_context(trading.company):
        assert not AuditLog.objects.filter(action=AuditAction.EXPORT).exists()


@pytest.mark.parametrize(
    "params",
    [
        {"file_type": "csv"},
        {"file_type": ""},
        {"language": "de"},
        {"include_zero": "quizá"},
        {"otro": "1"},
        {"fiscal_year": "abc"},
    ],
)
def test_invalid_parameters(api, trading, params):
    response = get(api, trading.year(2026), **params)
    assert response.status_code == 400
    assert response["Content-Type"] == "application/json"


def test_file_type_is_required(api, trading):
    assert api.get(URL, {"fiscal_year": trading.year(2026).pk}).status_code == 400


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_other_methods_are_denied(api, method):
    assert getattr(api, method)(URL).status_code == 403


@pytest.mark.parametrize("accept", ["application/pdf", XLSX_TYPE, "application/json", "*/*"])
def test_accept_headers(api, trading, accept):
    response = api.get(
        URL, {"fiscal_year": trading.year(2026).pk, "file_type": "xlsx"}, HTTP_ACCEPT=accept
    )
    assert response.status_code == 200
    assert response["Content-Type"] == XLSX_TYPE


def test_shares_the_export_throttle():
    assert statement_exports.CONTENT_TYPES["xlsx"] == XLSX_TYPE
    from apps.accounting.report_views import FinancialStatementsExportView as View

    assert View.throttle_scope == ReportExportView.throttle_scope == "report_export"


def test_draft_like_data_is_read_only(trading):
    """Exportar no toca la contabilidad: el informe de después es idéntico."""
    before = trading.report()
    with company_context(trading.company):
        year = FiscalYear.objects.get(start_date=datetime.date(2026, 1, 1))
        for file_type in ("pdf", "xlsx"):
            statement_exports.export(user=trading.user, fiscal_year=year.pk, file_type=file_type)
    after = trading.report()
    assert (after.assets, after.liabilities, after.income) == (
        before.assets,
        before.liabilities,
        before.income,
    )
    assert isinstance(after, statements.FinancialStatements)
