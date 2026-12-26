"""Notas a los estados financieros (función 9.5): cuadre con los estados, variaciones, qué
notas se aplican, textos, declaración, permisos y exportación."""

import random
from decimal import Decimal
from time import perf_counter

import pytest
from django.db import DatabaseError, transaction

from apps.accounting import (
    chart_templates,
    note_exports,
    note_layout,
    notes,
    services,
    statement_exports,
    statement_layout,
    statements,
)
from apps.accounting.models import StatementNote
from apps.core.models import AuditLog, Role
from apps.core.tenancy import company_context

from .test_statement_exports import Sheets, pages
from .test_statements import LAST_YEAR, Books, _party

pytestmark = pytest.mark.django_db

D = Decimal
REPORT = "/api/accounting/reports/financial-statements/"


@pytest.fixture
def books(company_a, admin_a):
    return Books(company_a, admin_a)


@pytest.fixture
def api(books, admin_a, client_for):
    return client_for(admin_a, books.company)


def build(books, year=2026):
    report = books.report(year)
    with company_context(books.company):
        return report, notes.build(report)


def note(built, code):
    return next(item for item in built.notes if item.note.code == code)


def amounts(item, table=0):
    return {
        row.text.es: (row.current, row.previous)
        for row in item.tables[table].rows
        if row.current or row.previous
    }


def fetch(api, books, language="es"):
    response = api.get(REPORT, {"fiscal_year": books.year(2026).pk, "language": language})
    assert response.status_code == 200, response.data
    return response.json()


def save(api, books, section, text="", version=0, **extra):
    body = {"section": section, "version": version, "text": text, **extra}
    url = f"/api/accounting/fiscal-years/{books.year(2026).pk}/notes/"
    return api.post(url, body, format="json")


def declare(api, books, version=0):
    """Declara lo que se ve ahora."""
    basis = fetch(api, books)["declaration"]["basis"]
    return save(api, books, "2A", version=version, declared=True, basis=basis)


# ---------------------------------------------------------------------- cálculo


def check_totals(report, built):
    """El total de cada tabla es el de sus líneas del balance o de los resultados."""
    lines = {i.row.ref: i for i in (*report.assets, *report.liabilities, *report.income)}
    seen = 0
    for item in built.notes:
        for block, table in zip(item.note.blocks, item.tables, strict=False):
            totals = [row for row in table.rows if row.kind == statement_layout.TOTAL]
            rows = totals[-1:] or table.rows
            for column in ("current", "previous"):
                expected = sum(getattr(lines[r], column).value for r in block.lines) * block.sign
                assert sum(getattr(row, column) for row in rows) == expected, item.note.code
            seen += 1
    return seen


def test_every_table_adds_up_to_its_statement_lines(books):
    """Asientos al azar con todas las familias de cuentas, también las que el modelo no
    cita y las subcuentas."""
    rng = random.Random(9)  # noqa: S311
    prefixes = "31 32 38 391 485 488 498 4811 4813 484 501 505 590 511 518 591 521 525 53 "
    prefixes += "536 54 55 571 581 592 564 565 561 566 105 1051 111 113 1138 118 121 129 "
    prefixes += "612 618 61 621 637 638 632 641 645 648 6511 656 657 6588 659 661 662 668 "
    prefixes += "671 6778 6771 679 771 775 779 831 833 851 871 841 843 861 881"
    codes = [code + rng.choice(["", "1", "09"]) for code in prefixes.split()]
    # Una cuenta con movimientos no admite subcuentas.
    codes = [c for c in codes if not any(o != c and o.startswith(c) for o in codes)]
    for code in dict.fromkeys(codes):
        for date in (LAST_YEAR, None):
            amount = rng.randrange(1, 9_000_000) * rng.choice([1, -1])
            books.move(code, "101", amount, **({"date": date} if date else {}))
    report, built = build(books)
    assert check_totals(report, built) == sum(len(n.blocks) for n in note_layout.COMPUTED)


def test_note_amounts_signs_and_variation(books):
    books.move("6324", "521", 100_000, date=LAST_YEAR)
    books.move("6324", "521", 130_000)
    books.move("6221", "521", 105_000, date=LAST_YEAR)
    books.move("6221", "521", 100_000)
    books.move("631", "521", 7_000)
    _, built = build(books)
    services = note(built, "24")
    assert services.status == notes.INCLUDED
    # Los gastos van en positivo.
    assert amounts(services) == {
        "Honorarios de intermediarios y asesores": (130_000, 100_000),
        "Alquileres y gastos de arrendamiento": (100_000, 105_000),
        "Gastos bancarios": (7_000, 0),
        "Total": (237_000, 205_000),
    }
    rows = {row.text.es: row for row in services.tables[0].rows}
    fees = rows["Honorarios de intermediarios y asesores"]
    assert (fees.variation, fees.notable) == (D("30.0"), True)
    rent = rows["Alquileres y gastos de arrendamiento"]
    assert (rent.variation, rent.notable) == (D("-4.8"), False)
    # Sin importe anterior no hay porcentaje, pero se señala.
    assert (rows["Gastos bancarios"].variation, rows["Gastos bancarios"].notable) == (None, True)


def test_first_year_has_no_variation(books):
    year = books.first_year()
    books.move("6324", "521", 100_000, date=year.start_date)
    _, built = build(books, year.start_date.year)
    rows = note(built, "24").tables[0].rows
    assert {(row.variation, row.notable) for row in rows} == {(None, False)}


def test_impairment_is_shown_apart(books):
    books.move("311", "401", 500_000)
    books.move("6593", "391", 40_000)
    _, built = build(books)
    assert amounts(note(built, "6")) == {
        "Mercancías": (500_000, 0),
        "Total bruto": (500_000, 0),
        "Deterioros": (-40_000, 0),
        "Total neto de deterioros": (460_000, 0),
    }


def test_impairment_that_grows_has_a_positive_percentage(books):
    books.move("311", "401", 500_000, date=LAST_YEAR)
    books.move("6593", "391", 40_000, date=LAST_YEAR)
    books.move("6593", "391", 20_000)
    _, built = build(books)
    row = next(row for row in note(built, "6").tables[0].rows if row.text.es == "Deterioros")
    assert (row.current, row.previous, row.variation) == (-60_000, -40_000, 50)
    assert row.notable


def test_accounts_outside_the_template_are_not_hidden(books):
    books.move("6371", "521", 60_000)
    _, built = build(books)
    row = next(r for r in note(built, "24").tables[0].rows if r.text is note_layout.OTHER)
    assert row.current == 60_000 and [a.code for a in row.accounts] == ["6371"]


def test_reserves_change_in_amount_and_retained_result(books):
    books.move("521", "111", 200_000, date=LAST_YEAR)
    books.move("521", "701", 900_000, date=LAST_YEAR)  # resultado de 2025, sin aplicar
    books.move("521", "111", 50_000)
    report, built = build(books)
    reserves = note(built, "14")
    legal = reserves.tables[1].rows[0]
    assert (legal.current, legal.variation, legal.notable) == (250_000, 50_000, True)
    assert amounts(reserves, 2)["Resultados anteriores pendientes de aplicación"][0] == 900_000
    check_totals(report, built)


def test_expenses_are_subtracted_from_income(books):
    books.move("6711", "521", 80_000)
    books.move("521", "7712", 30_000)
    _, built = build(books)
    assert note(built, "29").tables[1].rows[-1].current == -50_000


def test_which_notes_apply(books, admin_a):
    books.move("2441", "521", 900_000)
    books.move("411", "701", 300_000)
    with company_context(books.company):
        year = books.year(2026).pk
        notes.save(user=admin_a, fiscal_year=year, section="16C", version=0, text="Un litigio.")
        notes.save(user=admin_a, fiscal_year=year, section="6", version=0, text="Sin existencias.")
    _, built = build(books)
    status = {item.note.code: item.status for item in built.notes}
    assert status["3A"] == status["7"] == status["21"] == notes.SEPARATE
    assert status["17"] == status["9"] == status["3C"] == notes.EMPTY
    assert status["20"] == notes.INCLUDED  # el banco queda en descubierto
    assert status["16C"] == notes.TEXT_ONLY
    assert status["6"] == notes.INCLUDED
    assert status["1"] == notes.UNKNOWN
    assert status["2"] == notes.MISSING
    assert [item.note.code for item in built.notes][:4] == ["1", "2", "3A", "3B"]


@pytest.mark.parametrize(
    "moves, asked, silent",
    [
        # Deterioro de inmovilizado sin amortizaciones.
        ([("6914", "2931", 500)], "28", "3C"),
        ([("521", "4191", 2_000)], "7", "17"),
        # Personal externo sin plantilla propia.
        ([("6371", "521", 5_000)], "27B", "28"),
        # Un bien comprado, amortizado y dado de baja en el año: el balance queda a cero.
        (
            [
                ("2441", "521", 1_000),
                ("6813", "28441", 100),
                ("28441", "2441", 100),
                ("812", "2441", 900),
            ],
            "3A 3C 3D",
            "28",
        ),
        ([("6594", "491", 300), ("491", "7594", 300)], "28", "7"),
    ],
)
def test_the_sheet_sees_what_the_balance_nets(books, moves, asked, silent):
    for debit, credit, amount in moves:
        books.move(debit, credit, amount)
    status = {item.note.code: item.status for item in build(books)[1].notes}
    assert {status[code] for code in asked.split()} == {notes.SEPARATE}
    assert status[silent] == notes.EMPTY


def test_opposite_balances_that_cancel_out_still_ask_for_their_note(books):
    """Un cliente debe 500 y otro tiene 500 a favor: la línea vale cero, pero hay saldos."""
    parties = [_party(books, c, is_customer=True, is_supplier=True) for c in ("C1", "C2")]
    with company_context(books.company):
        for code in ("4111", "4011"):
            books.account(code, requires_party=True)
    books.entry(("4111", 500, parties[0]), ("4111", -500, parties[1]))
    books.entry(("4011", 300, parties[0]), ("4011", -300, parties[1]))
    status = {item.note.code: item.status for item in build(books)[1].notes}
    assert status["7"] == status["17"] == notes.SEPARATE


# ----------------------------------------------------------------------- textos


def test_texts_are_versioned_and_audited_without_their_content(api, books, admin_a):
    books.move("6324", "521", 100_000)
    first = save(api, books, "24", "  Suben los honorarios.\r\nNuevo asesor.  ")
    assert first.status_code == 200, first.data
    assert first.json()["text"] == "Suben los honorarios.\nNuevo asesor."
    assert (first.json()["version"], first.json()["author"]) == (1, admin_a.email)
    # Con la versión que ya no es la última no se pisa nada.
    stale = save(api, books, "24", "Otro texto", version=0)
    assert stale.status_code == 409 and stale.json()["current_version"] == 1
    assert save(api, books, "24", "", version=1).json()["version"] == 2
    item = next(n for n in fetch(api, books)["notes"] if n["code"] == "24")
    assert item["text"]["text"] == "" and item["text"]["version"] == 2
    with company_context(books.company):
        assert StatementNote.objects.count() == 2
        logs = AuditLog.objects.filter(object_type="accounting.StatementNote").order_by("id")
        assert [log.action for log in logs] == ["create", "update"]
        assert logs[0].changes == {
            "text_changed": ["text"],
            "section": "24",
            "end_date": "2026-12-31",
        }


def test_same_text_does_not_make_a_new_version(api, books):
    save(api, books, "24", "Igual")
    assert save(api, books, "24", "Igual ", version=1).json()["version"] == 1
    assert save(api, books, "23", "").json()["version"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"section": "2", "text": "a"},
        {"section": "99", "text": "a"},
        {"section": "24", "text": "a\u202eb"},
        {"section": "24", "text": "a\x00b"},
        {"section": "24", "text": "a" * 5001},
        {"section": "24", "text": 5},
        {"section": "24", "text": "a", "other": 1},
        {"section": "2A", "declared": "yes"},
    ],
)
def test_invalid_texts_are_rejected(api, books, body):
    assert save(api, books, **{"text": "", **body}).status_code == 400
    with company_context(books.company):
        assert not StatementNote.objects.exists()


def test_only_an_administrator_declares_compliance(api, books, user_with_role, client_for, admin_a):
    accountant = client_for(user_with_role(Role.ACCOUNTANT), books.company)
    viewer = client_for(user_with_role(Role.VIEWER), books.company)
    assert save(accountant, books, "2B", "Coste histórico.").status_code == 200
    assert save(accountant, books, "2A", declared=True).status_code == 403
    assert save(viewer, books, "2B", "x", version=1).status_code == 403
    assert declare(api, books).json()["declared"] is True
    parts = {part["section"]: part for part in fetch(viewer, books)["mandatory"]}
    assert parts["2A"]["declared"] and parts["2B"]["text"] == "Coste histórico."
    # El lector no recibe los correos de los usuarios (D-093).
    assert not any("author" in part for part in parts.values())
    assert admin_a.email not in str(fetch(viewer, books))
    assert save(api, books, "2A", version=1, declared=False).json()["version"] == 2
    status = {n["code"]: n["status"] for n in fetch(api, books)["notes"]}
    assert status["2"] == notes.MISSING


def test_the_declaration_expires_when_figures_or_texts_change(api, books):
    def state():
        report = fetch(api, books)
        status = next(n["status"] for n in report["notes"] if n["code"] == "2")
        found = report["declaration"]
        assert (status == notes.INCLUDED) is found["valid"]
        return found["valid"], found["expired"]

    books.move("6222", "521", 1_000)
    assert state() == (False, False)
    assert declare(api, books).status_code == 200
    assert state() == (True, False)
    # Otra empresa, otro idioma o un asiento de otro ejercicio posterior no la tocan.
    assert fetch(api, books, "fr")["declaration"]["valid"]

    entry = books.move("6222", "521", 500)
    assert state() == (False, True)
    texts = note_exports.TEXTS["es"]
    export = {"fiscal_year": books.year(2026).pk, "file_type": "pdf"}
    printed = " ".join(" ".join(pages(api.get(REPORT + "export/", export))).split())
    assert texts["not_declared"] in printed
    assert "La empresa declara" not in printed

    # Lo que importa son las cifras: al anular el gasto vuelven a ser las declaradas.
    with company_context(books.company):
        services.reverse_entry(
            entry,
            user=books.user,
            date=entry.date,
            document_reference="X",
            document_date=entry.date,
        )
    assert state() == (True, False)

    save(api, books, "24", "Sube el alquiler.")
    assert state() == (False, True)
    again = declare(api, books, version=1)
    assert (again.status_code, again.json()["version"]) == (200, 2)
    assert state() == (True, False)
    with company_context(books.company):
        log = AuditLog.objects.filter(object_type="accounting.StatementNote").order_by("-pk")[0]
    assert log.changes["declared"] == [False, True]
    assert "basis" not in log.changes


def test_last_year_figures_are_part_of_the_declaration(api, books):
    books.move("6222", "521", 1_000)
    declare(api, books)
    books.move("6222", "521", 700, date=LAST_YEAR)
    assert fetch(api, books)["declaration"]["expired"]


def test_only_what_was_seen_can_be_declared(api, books):
    seen = fetch(api, books)["declaration"]["basis"]
    books.move("6222", "521", 1_000)
    response = save(api, books, "2A", declared=True, basis=seen)
    assert (response.status_code, response.json()["code"]) == (409, "figures_changed")
    assert save(api, books, "2A", declared=True).status_code == 409
    assert not fetch(api, books)["declaration"]["valid"]


def test_another_company_cannot_read_or_write(api, books, company_b, admin_b, client_for):
    save(api, books, "24", "Privado de A")
    other = client_for(admin_b, company_b)
    assert save(other, books, "24", "Intruso", version=1).status_code == 404
    with company_context(company_b):
        assert not StatementNote.objects.exists()


def test_saved_texts_cannot_be_changed_in_the_database(api, books):
    save(api, books, "24", "Original")
    with company_context(books.company):
        for change in (lambda q: q.update(text="Otro"), lambda q: q.delete()):
            with pytest.raises(DatabaseError), transaction.atomic():
                change(StatementNote.objects.all())
        with pytest.raises(DatabaseError), transaction.atomic():
            row = StatementNote.objects.get()
            row.pk, row.section, row.declared = None, "25", True
            row.save(force_insert=True)


def test_layout_is_consistent():
    codes = [item.code for item in note_layout.ALL]
    assert len(codes) == len(set(codes)) and max(map(len, note_layout.SECTIONS)) <= 4
    known = {
        row.ref
        for table in (
            statement_layout.ASSETS,
            statement_layout.LIABILITIES,
            statement_layout.INCOME,
        )
        for row in table
    }
    plan = {account.code for account in chart_templates.load().accounts}
    for item in note_layout.ALL:
        for clue in item.clues:
            if clue.startswith("!"):
                assert clue[1:] in statements.YearChecks.__dataclass_fields__
            elif clue[0].isdigit():
                assert clue in plan, clue
            else:
                assert clue.partition(".")[0] in known
        for block in item.blocks:
            assert set(block.lines) <= known
            prefixes = [p for i in block.items for p in i.accounts.split()]
            assert len(prefixes) == len(set(prefixes))


# ------------------------------------------------------------------ API y archivos


def test_api_matches_the_calculation(api, books):
    books.move("6324", "521", 100_000, date=LAST_YEAR)
    books.move("6324", "521", 130_000)
    item = next(n for n in fetch(api, books, "fr")["notes"] if n["code"] == "24")
    assert item["label"] == "Services extérieurs" and item["percent"] is True
    row = next(r for r in item["tables"][0]["rows"] if r["amount"] == "130000")
    assert row["label"] == "Rémunérations d'intermédiaires et de conseils"
    assert (row["previous"], row["variation"], row["notable"]) == ("100000", "30.0", True)
    assert [(a["code"], a["amount"], a["previous"]) for a in row["accounts"]] == [
        ("6324", "130000", "100000")
    ]


@pytest.mark.parametrize("language", ["es", "fr", "en"])
def test_files_carry_the_notes(api, books, language):
    texts = note_exports.TEXTS[language]
    books.move("6324", "521", 100_000, date=LAST_YEAR)
    books.move("6324", "521", 130_000)
    save(api, books, "24", "=1+1 Nuevo asesor.\nSegundo párrafo.")
    params = {"fiscal_year": books.year(2026).pk, "language": language}
    pdf = api.get(REPORT + "export/", {**params, "file_type": "pdf"})
    assert pdf.status_code == 200
    text = " ".join(pages(pdf))
    for expected in (
        texts["list"],
        texts["not_declared"],
        texts["comment"],
        "=1+1 Nuevo asesor.",
        "Segundo párrafo.",
    ):
        assert expected in text
    declare(api, books)
    excel = api.get(REPORT + "export/", {**params, "file_type": "xlsx"})
    book = Sheets(excel.content)
    cells = [str(cell) for row in book.rows(texts["notes_sheet"]) for cell in row]
    assert "=1+1 Nuevo asesor." in cells
    assert texts["not_declared"] not in cells
    assert "24" in [row[0] for row in book.rows(texts["list_sheet"]) if row]


def test_every_language_has_every_text_and_its_own_sheet_names():
    keys = {language: set(texts) for language, texts in note_exports.TEXTS.items()}
    assert keys["es"] == keys["fr"] == keys["en"]
    for language, texts in note_exports.TEXTS.items():
        both = [*texts.items(), *statement_exports.TEXTS[language].items()]
        names = [text.lower() for key, text in both if key.endswith("_sheet")]
        assert len(set(names)) == len(names) and max(map(len, names)) <= 31


def test_a_long_comment_flows_over_pages(api, books):
    long = "\n".join(f"Párrafo {n} " + "palabra " * 10 for n in range(52))
    assert save(api, books, "2B", long).status_code == 200
    params = {"fiscal_year": books.year(2026).pk, "file_type": "pdf"}
    response = api.get(REPORT + "export/", params)
    assert response.status_code == 200
    text = " ".join(pages(response))
    assert all(f"Párrafo {n} " in text for n in range(52))


def test_every_note_at_its_line_limit_still_prints_quickly(api, books, admin_a):
    """El texto más largo en páginas: todos los apartados con el máximo de líneas cortas."""
    year = books.year(2026)
    assert save(api, books, "2B", "\n".join("a" * (notes.MAX_LINES + 1))).status_code == 400
    sections = [key for key in note_layout.SECTIONS if key != note_layout.DECLARATION]
    with company_context(books.company):
        for section in sections:
            text = "\n".join("a" * notes.MAX_LINES)
            notes.save(user=admin_a, fiscal_year=year.pk, section=section, version=0, text=text)
    start = perf_counter()
    response = api.get(REPORT + "export/", {"fiscal_year": year.pk, "file_type": "pdf"})
    assert response.status_code == 200
    print("SEG", perf_counter() - start, len(pages(response)))
    assert perf_counter() - start < 10
    assert len(pages(response)) < 200


def test_statements_do_not_change(books):
    """Las notas se calculan sobre el informe sin tocarlo."""
    books.move("6324", "521", 130_000)
    report, _ = build(books)
    assert isinstance(report, statements.FinancialStatements)
    assert books.report().income == report.income
