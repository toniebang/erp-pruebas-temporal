"""Pruebas adversariales de los servicios de facturas de compra (función 6b).

Complementan ``test_purchase_services.py`` intentando romper: la normalización del número
del proveedor (Unicode, NFKC, mayúsculas especiales, separadores, invisibles, longitud),
los duplicados (borrador frente a registrada, otro proveedor, otra empresa), la
numeración FC sin huecos (errores después de tomar el número, ejercicio largo, cambio de
año), las fechas (futuras, periodo bloqueado o cerrado, orden de la serie), las cuentas
(regla de gastos, prefijos adicionales, cuenta desactivada, de agrupación, con
subcuentas, de otra empresa), la cuenta de proveedores, el proveedor (inactivo, no
proveedor, de otra empresa), la inmutabilidad en el servicio, la reversión del asiento,
la moneda base, el libro registro con su control de cuadre y que la 6a (ventas) no cambió.

El defecto encontrado (eszett mayúscula) se marcaba ``xfail(strict=True)``; está corregido
y su prueba es normal. La prueba de las cifras de otras escrituras se invirtió: ahora "F-١"
y "F-1" son el mismo número (corrección pedida en la revisión).
"""

import datetime

import pytest

from apps.accounting import services as accounting
from apps.accounting.models import AccountingPeriod, JournalEntry, JournalEntryLine
from apps.accounting.services import AccountingError
from apps.core.models import Company
from apps.core.tenancy import company_context
from apps.invoicing import purchase_reports
from apps.invoicing import purchase_services as services
from apps.invoicing import reports as sales_reports
from apps.invoicing import services as sales
from apps.invoicing.models import (
    Invoice,
    PurchaseInvoice,
    PurchaseInvoiceSequence,
    PurchaseInvoiceStatus,
)
from apps.invoicing.purchase_models import (
    SUPPLIER_NUMBER_MAX_LENGTH,
    normalize_supplier_invoice_number,
)
from apps.invoicing.services import InvoiceLineInput, InvoicingError
from apps.parties import services as party_services

from .purchase_helpers import DAY, SUPPLIER_DAY, D, build_purchase_scene, pdraft, pln, register

pytestmark = pytest.mark.django_db

MARCH = {"date_from": datetime.date(2026, 3, 1), "date_to": datetime.date(2026, 3, 31)}


@pytest.fixture
def ctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


def _supplier(ctx, name="Proveedor Dos SL", **extra):
    return party_services.create_party(
        user=ctx.admin, name=name, kind="company", is_supplier=True, tax_id="P-2", **extra
    )


def _registered_numbers():
    return list(
        PurchaseInvoice.objects.filter(status=PurchaseInvoiceStatus.REGISTERED)
        .order_by("fiscal_year__start_date", "sequence_number")
        .values_list("number", flat=True)
    )


def _sequence_value(year_start: datetime.date):
    row = PurchaseInvoiceSequence.objects.filter(fiscal_year__start_date=year_start).first()
    return row.last_value if row else None


# ============================================================ normalización (puro)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("FV-2026/001", "fv 2026 001"),
        ("ＦＶ－２０２６－００１", "FV-2026-001"),  # ancho completo, también el guion
        ("F\u2010001", "F-001"),  # guion U+2010
        ("F\u2212001", "F 001"),  # signo menos U+2212
        ("F\xa0001", "F001"),  # espacio de no separación
        ("F\u3000001", "F001"),  # espacio ideográfico
        ("F\u2009001", "F001"),  # espacio fino
        ("F\xb7001", "F001"),  # punto medio
        ("F#001", "F001"),
        ("F_001", "F001"),
        ("\u2460\u2461", "12"),  # cifras en círculo (NFKC)
        ("F\xb9", "F1"),  # superíndice
        ("\U0001d7cf\U0001d7d0", "12"),  # cifras matemáticas
        ("\u216b-1", "XII1"),  # número romano (Nl) -> letras
        ("\ufb00-1", "FF1"),  # ligadura
        ("straße", "STRASSE"),
        ("\u0131-1", "I1"),  # i sin punto turca -> I
        ("\u017f1", "S1"),  # s larga
        ("\u212a1", "K1"),  # signo Kelvin
        ("a\u0308-1", "ä1"),  # diéresis combinante = precompuesta
        ("\u01c61", "\u01c41"),  # dígrafo minúscula / título / mayúscula
        ("\u01c51", "\u01c41"),
        ("ς1", "Σ1"),  # sigma final
        ("σ1", "Σ1"),
    ],
)
def test_normalization_treats_variants_as_the_same_number(a, b):
    assert normalize_supplier_invoice_number(a) == normalize_supplier_invoice_number(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("001", "1"),  # ceros a la izquierda: cuentan (decisión del usuario)
        ("F-01", "F-1"),
        ("F-0", "F-O"),  # cero y letra O
        ("F-1", "F-I"),  # uno y letra I
        ("F-1", "F-l"),  # uno y ele
        ("\u01301", "I1"),  # I con punto turca: otra letra
    ],
)
def test_normalization_keeps_really_different_numbers_apart(a, b):
    assert normalize_supplier_invoice_number(a) != normalize_supplier_invoice_number(b)


@pytest.mark.parametrize(
    "value",
    [
        "FV-2026/001",
        "ＦＶ２０２６",
        "straße",
        "\u01c5",
        "\u0390",
        "\u01f0",
        "\ufdfa",
        "\u1fb3",
        "\u0345",
        "\u337f",
        "\u0149",
        "\u0661\u0662\u0663",
    ],
)
def test_normalization_is_idempotent_and_has_the_database_shape(value):
    once = normalize_supplier_invoice_number(value)
    assert normalize_supplier_invoice_number(once) == once
    assert not any(c.isascii() and not c.isalnum() for c in once)
    assert not any("a" <= c <= "z" for c in once)


def test_capital_sharp_s_is_the_same_number_as_lowercase_sharp_s():
    assert normalize_supplier_invoice_number("STRA\u1e9eE-1") == normalize_supplier_invoice_number(
        "straße-1"
    )


def test_normalization_drops_combining_marks_that_do_not_compose():
    """Documenta el comportamiento: las marcas combinantes que NFKC no puede componer se
    descartan (solo se conservan letras y cifras), así que estas parejas son el mismo
    número. Es la regla escrita (categorías L y N); se deja constancia para el
    contador."""
    assert normalize_supplier_invoice_number(
        "A\u0301\u0302-1"
    ) == normalize_supplier_invoice_number("Á-1")
    assert normalize_supplier_invoice_number("\u0390") == normalize_supplier_invoice_number(
        "\u03ca"
    )


def test_normalization_folds_digits_of_other_scripts():
    """Corrección del defecto (revisión del probador): las cifras decimales de otras
    escrituras (arábigo-índicas, devanagari...) pasan a ASCII, así que '\u0661' y '1'
    son el mismo número (antes se documentaba lo contrario: un duplicado escrito con
    otras cifras no se detectaba)."""
    assert normalize_supplier_invoice_number("F-\u0661") == normalize_supplier_invoice_number("F-1")
    assert normalize_supplier_invoice_number("\u0967\u0968") == "12"  # devanagari


# ============================================ número del proveedor en el servicio


@pytest.mark.parametrize(
    "bad",
    [
        "F\u200b001",  # espacio de ancho cero (Cf)
        "F\u200d001",  # unión de ancho cero
        "F\u2060001",  # word joiner
        "F\ufeff001",  # BOM
        "F\xad001",  # guion blando (Cf)
        "F\u202e100",  # bidi: anulación derecha-izquierda
        "F\u2066001\u2069",  # bidi: aislamientos
        "F\u200e001",  # marca izquierda-derecha
        "F\u061c001",  # marca de letra árabe
        "F\u2028001",  # separador de línea
        "F\u2029001",  # separador de párrafo
        "F\x00001",
        "F\t001",
        "F\n001",
        "F\r001",
        "F\x7f001",
        "F\x85001",  # NEL (Cc)
        "F\u034f001",  # combining grapheme joiner
        "F\u3164001",  # relleno hangul
        "F\u2800001",  # braille en blanco
        "F\ufe0f001",  # selector de variante
        "F\U000e0041001",  # carácter de etiqueta
    ],
)
def test_supplier_number_with_control_bidi_or_invisible_chars_is_rejected(ctx, bad):
    with pytest.raises(InvoicingError, match="control ni invisibles"):
        pdraft(ctx, number=bad)
    assert not PurchaseInvoice.objects.exists()


@pytest.mark.parametrize("bad", ["\u3000\u3000", "\xa0", "\xb7-\xb7", "#", "\ufdfd", "\ue000"])
def test_supplier_number_without_letters_or_digits_is_rejected(ctx, bad):
    with pytest.raises(InvoicingError):
        pdraft(ctx, number=bad)


def test_supplier_number_length_limit_counts_after_trimming(ctx):
    exact = "9" * SUPPLIER_NUMBER_MAX_LENGTH
    invoice = pdraft(ctx, number=f"  \u3000{exact}\xa0 ")
    assert invoice.supplier_invoice_number == exact
    with pytest.raises(InvoicingError, match="como máximo 60"):
        pdraft(ctx, number="9" * (SUPPLIER_NUMBER_MAX_LENGTH + 1))


def test_supplier_number_whose_normalized_form_expands_too_much_is_rejected(ctx):
    # U+FDFA se expande con NFKC a 15 letras: 12 dan 180 (el máximo de la columna).
    ok = pdraft(ctx, number="\ufdfa" * 12)
    assert len(ok.supplier_invoice_number_normalized) == 180
    with pytest.raises(InvoicingError, match="demasiado largo"):
        pdraft(ctx, number="\ufdfa" * 13)


def test_supplier_number_with_legacy_reference_text_is_rejected_even_with_spaces(ctx):
    from apps.accounting.models import LEGACY_DOCUMENT_REFERENCE

    with pytest.raises(InvoicingError, match="no es válido"):
        pdraft(ctx, number=f"  {LEGACY_DOCUMENT_REFERENCE}  ")


@pytest.mark.parametrize("bad", [None, 1, 1.5, b"F-1", ["F-1"], D("1")])
def test_supplier_number_must_be_text(ctx, bad):
    with pytest.raises(InvoicingError, match="texto"):
        pdraft(ctx, number=bad)


def test_unicode_supplier_number_is_the_entry_reference_unchanged(ctx):
    number = "ＦＡ／２０２６\u2014001 ñ"
    invoice = register(ctx, pdraft(ctx, number=number)).invoice
    assert invoice.supplier_invoice_number == number
    assert invoice.journal_entry.document_reference == number
    assert invoice.supplier_invoice_number_normalized == "FA2026001Ñ"


# ================================================================== duplicados


@pytest.mark.parametrize(
    "variant",
    ["fv-2026-001", "FV 2026 001", "ＦＶ２０２６００１", "F.V/2026\u2013001", " fv2026001 "],
)
def test_registered_duplicate_is_detected_in_any_written_form(ctx, variant):
    register(ctx, pdraft(ctx, number="FV-2026-001"))
    second = pdraft(ctx, number=variant)
    assert len(services.purchase_draft_warnings(second)) == 1
    with pytest.raises(InvoicingError, match="ya tiene registrada"):
        register(ctx, second)
    assert _sequence_value(datetime.date(2026, 1, 1)) == 1


def test_two_drafts_with_the_same_number_both_warn_and_only_the_first_registers(ctx):
    a = pdraft(ctx, number="D-1")
    b = pdraft(ctx, number="d1")
    c = pdraft(ctx, number="D 1")
    assert len(services.purchase_draft_warnings(a)) == 2
    assert len(services.purchase_draft_warnings(c)) == 2
    register(ctx, b)
    with pytest.raises(InvoicingError, match="ya tiene registrada"):
        register(ctx, a)
    with pytest.raises(InvoicingError, match="ya tiene registrada"):
        register(ctx, c)
    # El borrador que no se pudo registrar se puede corregir (otro número) y registrar.
    services.edit_purchase_draft(a, user=ctx.admin, supplier_invoice_number="D-1-BIS")
    assert register(ctx, a).invoice.number == "FC-2026-000002"


def test_changing_the_supplier_of_a_draft_to_one_that_already_has_the_number(ctx):
    other = _supplier(ctx)
    register(ctx, pdraft(ctx, supplier=other, number="Z-9"))
    invoice = pdraft(ctx, number="Z-9")
    assert services.purchase_draft_warnings(invoice) == []
    invoice = services.edit_purchase_draft(invoice, user=ctx.admin, supplier=other)
    assert len(services.purchase_draft_warnings(invoice)) == 1
    with pytest.raises(InvoicingError, match="ya tiene registrada"):
        register(ctx, invoice)


def test_deleted_draft_does_not_count_as_duplicate(ctx):
    invoice = pdraft(ctx, number="DEL-1")
    services.delete_purchase_draft(invoice, user=ctx.admin)
    assert register(ctx, pdraft(ctx, number="del 1")).invoice.status == "registered"


def test_same_number_and_same_tax_id_in_another_company_is_independent(
    ctx, company_a, company_b, pscene_b
):
    register(ctx, pdraft(ctx, number="X-77"))
    with company_context(company_b):
        invoice = pdraft(pscene_b, number="X-77")
        assert services.purchase_draft_warnings(invoice) == []
        assert register(pscene_b, invoice).invoice.number == "FC-2026-000001"


# ============================================================ numeración FC


def test_earlier_registration_date_takes_the_next_number_in_registration_order(ctx):
    """Decisión del usuario (revisión de la 6b): la fecha de registro puede ser anterior
    a la de otra ya registrada; el número FC sigue el orden de registro, sin huecos.
    (Antes esta prueba exigía el error "mismo orden".)"""
    register(ctx, pdraft(ctx, number="A"))
    late = pdraft(ctx, number="B", registration_date=DAY - datetime.timedelta(days=1))
    assert register(ctx, late).invoice.number == "FC-2026-000002"
    assert _sequence_value(datetime.date(2026, 1, 1)) == 2
    assert register(ctx, pdraft(ctx, number="C")).invoice.number == "FC-2026-000003"


def test_failure_in_the_entry_after_taking_the_number_leaves_no_gap(ctx):
    register(ctx, pdraft(ctx, number="A"))
    invoice = pdraft(ctx, number="B")
    accounting.set_journal_active(ctx.journal, is_active=False, user=ctx.admin)
    with pytest.raises((InvoicingError, AccountingError)):
        register(ctx, invoice)
    assert _sequence_value(datetime.date(2026, 1, 1)) == 1
    assert PurchaseInvoice.objects.get(pk=invoice.pk).status == PurchaseInvoiceStatus.DRAFT
    accounting.set_journal_active(ctx.journal, is_active=True, user=ctx.admin)
    assert register(ctx, invoice).invoice.number == "FC-2026-000002"


def test_failure_on_a_deactivated_payable_account_leaves_no_gap(ctx):
    invoice = pdraft(ctx, number="B")
    accounting.set_account_active(ctx.accounts["401"], is_active=False, user=ctx.admin)
    with pytest.raises((InvoicingError, AccountingError)):
        register(ctx, invoice)
    assert _sequence_value(datetime.date(2026, 1, 1)) is None
    assert not JournalEntry.objects.exists()


def test_registration_on_the_same_date_as_the_last_one_is_allowed(ctx):
    register(ctx, pdraft(ctx, number="A"))
    assert register(ctx, pdraft(ctx, number="B")).invoice.number == "FC-2026-000002"


def test_year_change_restarts_the_series_and_the_old_year_keeps_its_own_order(ctx):
    dec = datetime.date(2025, 12, 31)
    jan = datetime.date(2026, 1, 1)
    register(ctx, pdraft(ctx, number="J1", supplier_invoice_date=jan, registration_date=jan))
    # Una factura de diciembre registrada DESPUÉS en su propio ejercicio (otra serie).
    register(ctx, pdraft(ctx, number="D1", supplier_invoice_date=dec, registration_date=dec))
    register(ctx, pdraft(ctx, number="D2", supplier_invoice_date=dec, registration_date=dec))
    assert _registered_numbers() == ["FC-2025-000001", "FC-2025-000002", "FC-2026-000001"]
    # El 31-dic con factura del proveedor del 31-dic: año del ejercicio, no del proveedor.
    old = pdraft(ctx, number="D0", supplier_invoice_date=dec, registration_date=jan)
    assert register(ctx, old).invoice.number == "FC-2026-000002"


@pytest.mark.no_fiscal_years
def test_long_first_fiscal_year_numbers_with_its_start_year(company_a, admin_a):
    """Primer ejercicio largo (1-jul-2025 a 31-dic-2026): toda la serie es FC-2025-…,
    también lo registrado en 2026 (año del INICIO del ejercicio, D-080)."""
    with company_context(company_a):
        accounting.create_fiscal_year(
            start_date=datetime.date(2025, 7, 1),
            end_date=datetime.date(2026, 12, 31),
            user=admin_a,
        )
        scene = build_purchase_scene(company_a, admin_a)
        a = register(
            scene,
            pdraft(
                scene,
                number="L1",
                supplier_invoice_date=datetime.date(2025, 8, 1),
                registration_date=datetime.date(2025, 8, 1),
            ),
        ).invoice
        b = register(scene, pdraft(scene, number="L2")).invoice
        assert (a.number, b.number) == ("FC-2025-000001", "FC-2025-000002")
        assert a.fiscal_year_id == b.fiscal_year_id
        # Su asiento sigue la serie por AÑO NATURAL del diario.
        assert b.journal_entry.number.startswith("ACH-2026-")


@pytest.mark.no_fiscal_years
def test_registration_without_any_fiscal_year_is_rejected(company_a, admin_a):
    with company_context(company_a):
        scene = build_purchase_scene(company_a, admin_a)
        invoice = pdraft(scene)
        with pytest.raises(InvoicingError, match="ningún ejercicio"):
            register(scene, invoice)
        assert not PurchaseInvoiceSequence.objects.exists()


# ===================================================================== fechas


def test_future_registration_date_is_accepted_in_draft_but_not_registered(ctx):
    tomorrow = accounting.today() + datetime.timedelta(days=1)
    invoice = pdraft(ctx, registration_date=tomorrow)
    with pytest.raises(InvoicingError, match="posterior a hoy"):
        register(ctx, invoice)


@pytest.mark.parametrize(
    "value",
    [
        datetime.datetime(2026, 3, 5, 10, 0),
        "2026-03-05",
        20260305,
    ],
)
def test_supplier_invoice_date_must_be_a_plain_date(ctx, value):
    with pytest.raises(InvoicingError):
        pdraft(ctx, supplier_invoice_date=value)


@pytest.mark.parametrize("field", ["registration_date", "due_date"])
def test_other_dates_must_be_plain_dates(ctx, field):
    with pytest.raises(InvoicingError):
        pdraft(ctx, **{field: datetime.datetime(2026, 3, 10, 0, 0)})


def test_editing_the_supplier_date_after_the_registration_date_is_rejected(ctx):
    invoice = pdraft(ctx)
    with pytest.raises(InvoicingError, match="registro"):
        services.edit_purchase_draft(
            invoice, user=ctx.admin, supplier_invoice_date=DAY + datetime.timedelta(days=1)
        )
    with pytest.raises(InvoicingError, match="obligatoria"):
        services.edit_purchase_draft(invoice, user=ctx.admin, supplier_invoice_date=None)


def test_supplier_invoice_in_a_locked_period_can_be_registered_in_an_open_one(ctx):
    """La fecha de la factura del proveedor no tiene que estar en un periodo abierto:
    manda la fecha de registro (= fecha del asiento)."""
    feb = AccountingPeriod.objects.get(start_date=datetime.date(2026, 2, 1))
    accounting.change_period_status(feb, status="locked", user=ctx.admin)
    invoice = pdraft(ctx, supplier_invoice_date=datetime.date(2026, 2, 20))
    invoice = register(ctx, invoice).invoice
    assert invoice.journal_entry.document_date == datetime.date(2026, 2, 20)


@pytest.mark.test_fiscal_years(first_year=2025)
def test_registration_in_a_closed_period_is_rejected_without_gap(ctx):
    for period in AccountingPeriod.objects.filter(
        start_date__lte=datetime.date(2026, 1, 1)
    ).order_by("start_date"):
        accounting.change_period_status(period, status="closed", user=ctx.admin)
    jan = datetime.date(2026, 1, 15)
    invoice = pdraft(ctx, supplier_invoice_date=jan, registration_date=jan)
    with pytest.raises(InvoicingError, match="cerrado"):
        register(ctx, invoice)
    assert not PurchaseInvoiceSequence.objects.exists()
    # Cambiar la fecha del borrador no permite saltarse febrero.
    invoice = services.edit_purchase_draft(invoice, user=ctx.admin, registration_date=DAY)
    with pytest.raises(InvoicingError, match="cerrado"):
        register(ctx, invoice)
    with pytest.raises(InvoicingError, match="primer día"):
        services.register_purchase_invoice(invoice, user=ctx.admin, confirmed_posting_date=DAY)
    feb = datetime.date(2026, 2, 1)
    result = services.register_purchase_invoice(
        invoice, user=ctx.admin, confirmed_posting_date=feb
    ).invoice
    assert result.number == "FC-2026-000001"
    assert result.registration_date == result.journal_entry.date == feb
    assert result.supplier_invoice_date == result.journal_entry.operation_date == jan
    assert result.journal_entry.document_date == jan


def test_very_old_supplier_invoice_is_registered_today_with_term(ctx):
    old = datetime.date(2019, 1, 1)
    invoice = register(ctx, pdraft(ctx, supplier_invoice_date=old)).invoice
    assert invoice.due_date == old + datetime.timedelta(days=30)


def test_max_payment_term_does_not_overflow(ctx):
    # Plazo como proveedor (decisión del usuario; antes, payment_term_days).
    party_services.edit_party(ctx.supplier, user=ctx.admin, supplier_payment_term_days=999)
    invoice = register(ctx, pdraft(ctx)).invoice
    assert invoice.due_date == SUPPLIER_DAY + datetime.timedelta(days=999)


# ===================================================================== cuentas


@pytest.mark.parametrize("code", ["6030", "6091", "6811", "6911", "609"])
def test_excluded_subaccounts_are_rejected_even_with_extra_prefix(ctx, code):
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["64", "65"])
    account = accounting.create_account(code=code, name="Excluida", user=ctx.admin)
    with pytest.raises(InvoicingError, match="no está admitida"):
        pdraft(ctx, [pln(account=account)])


@pytest.mark.parametrize(
    "prefix",
    [
        "６４",  # cifras de ancho completo
        "\u0666\u0664",  # cifras arábigo-índicas
        "64\x00",
        "6 4",
        "64a",
        "+64",
        "-64",
        "6" + "1" * 10,  # 11 cifras
        "6030",
        "6090",
        "680",
        "699",
        "7",
        "",
        "   ",
    ],
)
def test_malformed_extra_prefixes_are_rejected(ctx, prefix):
    with pytest.raises(InvoicingError, match="no es válido"):
        services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=[prefix])


@pytest.mark.parametrize("bad", ["64", None, 64, {"64": 1}, [["64"]], [None]])
def test_extra_prefixes_must_be_a_list_of_texts(ctx, bad):
    with pytest.raises(InvoicingError):
        services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=bad)


def test_ten_digit_prefix_and_twenty_prefixes_are_the_limits(ctx):
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["6" + "4" * 9])
    many = [f"64{n:02d}" for n in range(20)]
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=many)
    with pytest.raises(InvoicingError, match="como máximo 20"):
        services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=[*many, "6499"])


def test_long_prefix_does_not_admit_the_shorter_account(ctx):
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["6411"])
    with pytest.raises(InvoicingError, match="no está admitida"):
        pdraft(ctx, [pln(account=ctx.accounts["641"])])


def test_line_account_deactivated_after_the_draft_blocks_registration(ctx):
    invoice = pdraft(ctx, [pln(account=ctx.accounts["605"])])
    accounting.set_account_active(ctx.accounts["605"], is_active=False, user=ctx.admin)
    with pytest.raises(InvoicingError, match="desactivada"):
        register(ctx, invoice)


def test_line_account_that_got_a_subaccount_after_the_draft_blocks_registration(ctx):
    invoice = pdraft(ctx, [pln(account=ctx.accounts["622"])])
    accounting.create_account(code="6221", name="Alquiler local", user=ctx.admin)
    with pytest.raises(InvoicingError, match="subcuentas"):
        register(ctx, invoice)


def test_grouping_account_is_rejected(ctx):
    group = accounting.create_account(
        code="612", name="Transportes (agrupación)", user=ctx.admin, allows_posting=False
    )
    with pytest.raises(InvoicingError, match="agrupación"):
        pdraft(ctx, [pln(account=group)])


def test_line_account_that_now_requires_party_blocks_registration(ctx):
    invoice = pdraft(ctx, [pln(account=ctx.accounts["605"])])
    accounting.set_account_requires_party(ctx.accounts["605"], requires_party=True, user=ctx.admin)
    with pytest.raises(InvoicingError, match="exige tercero"):
        register(ctx, invoice)


def test_account_of_another_company_is_rejected_in_lines_and_settings(ctx, company_a, pscene_b):
    foreign = pscene_b.accounts["601"]
    with company_context(company_a):
        with pytest.raises(InvoicingError, match="no existe"):
            pdraft(ctx, [pln(account=foreign)])
        with pytest.raises(InvoicingError, match="no existe"):
            services.update_purchasing_settings(user=ctx.admin, default_expense_account=foreign)
        with pytest.raises(InvoicingError, match="no existe"):
            services.update_purchasing_settings(
                user=ctx.admin, payable_account=pscene_b.accounts["401"]
            )
        with pytest.raises(InvoicingError, match="no existe"):
            services.update_purchasing_settings(user=ctx.admin, purchase_journal=pscene_b.journal)


def test_account_object_with_forged_company_id_is_rejected(ctx, company_a, pscene_b):
    """Un objeto Account de B al que se le cambia ``company_id`` en memoria: la relectura
    (con la RLS de A) no lo encuentra."""
    forged = pscene_b.accounts["605"]
    forged.company_id = company_a.pk
    with company_context(company_a), pytest.raises(InvoicingError, match="no existe"):
        pdraft(ctx, [pln(account=forged)])


@pytest.mark.parametrize("code", ["411", "421", "4", "50", "571", "601"])
def test_payable_account_outside_40_is_rejected(ctx, code):
    account = ctx.accounts.get(code) or accounting.create_account(
        code=code, name="Otra", user=ctx.admin, requires_party=True
    )
    with pytest.raises(InvoicingError, match="empezar por 40"):
        services.update_purchasing_settings(user=ctx.admin, payable_account=account)


def test_payable_account_must_admit_posting_and_have_no_subaccounts(ctx):
    # 403 (402 queda excluida por decisión del usuario; aquí se prueba la agrupación).
    group = accounting.create_account(
        code="403", name="Proveedores agrupación", user=ctx.admin, allows_posting=False
    )
    with pytest.raises(InvoicingError, match="agrupación"):
        services.update_purchasing_settings(user=ctx.admin, payable_account=group)
    accounting.create_account(code="4011", name="Proveedores nacionales", user=ctx.admin)
    with pytest.raises(InvoicingError, match="subcuentas"):
        services.update_purchasing_settings(user=ctx.admin, payable_account=ctx.accounts["401"])


def test_payable_account_that_stopped_requiring_party_blocks_registration(ctx):
    invoice = pdraft(ctx)
    accounting.set_account_requires_party(ctx.accounts["401"], requires_party=False, user=ctx.admin)
    with pytest.raises(InvoicingError, match="exigir tercero"):
        register(ctx, invoice)


@pytest.mark.parametrize("code", ["402", "408", "409", "4021", "4081", "4091"])
def test_402_408_409_are_rejected_as_payable_account(ctx, code):
    """Decisión del usuario (revisión de la 6b; POR VERIFICAR con el plan SYSCOHADA): la
    cuenta de proveedores no puede ser 402, 408 ni 409 ni sus subcuentas. (Antes esta
    prueba documentaba que 408 y 409 se admitían.)"""
    account = accounting.create_account(
        code=code, name=f"Cuenta {code}", user=ctx.admin, requires_party=True
    )
    with pytest.raises(InvoicingError, match="salvo 402, 408, 409"):
        services.update_purchasing_settings(user=ctx.admin, payable_account=account)


# =================================================================== proveedor


def test_supplier_unmarked_after_the_draft_blocks_registration(ctx):
    invoice = pdraft(ctx)
    party_services.edit_party(ctx.supplier, user=ctx.admin, is_supplier=False)
    with pytest.raises(InvoicingError, match="no está marcado como proveedor"):
        register(ctx, invoice)


def test_supplier_deactivated_after_the_draft_blocks_registration_without_gap(ctx):
    invoice = pdraft(ctx)
    party_services.set_party_active(ctx.supplier, is_active=False, user=ctx.admin)
    with pytest.raises(InvoicingError, match="desactivado"):
        register(ctx, invoice)
    assert not PurchaseInvoiceSequence.objects.exists()


def test_supplier_of_another_company_is_rejected(ctx, company_a, pscene_b):
    with company_context(company_a):
        with pytest.raises(InvoicingError, match="no existe"):
            pdraft(ctx, supplier=pscene_b.supplier)
        invoice = pdraft(ctx)
        with pytest.raises(InvoicingError, match="no existe"):
            services.edit_purchase_draft(invoice, user=ctx.admin, supplier=pscene_b.supplier)


@pytest.mark.parametrize("bad", [None, 1, "Proveedor Uno SL"])
def test_supplier_must_be_a_party_object(ctx, bad):
    with pytest.raises(InvoicingError, match="no existe"):
        pdraft(ctx, supplier=bad)


def test_snapshot_keeps_the_supplier_data_of_the_registration(ctx):
    invoice = register(ctx, pdraft(ctx)).invoice
    party_services.edit_party(ctx.supplier, user=ctx.admin, name="Nuevo Nombre SA", city="Malabo")
    invoice.refresh_from_db()
    assert invoice.supplier_name == "Proveedor Uno SL" and invoice.supplier_city == "Bata"


# ============================================================ inmutabilidad


def test_registered_invoice_object_cannot_be_saved_from_the_orm(ctx):
    invoice = register(ctx, pdraft(ctx)).invoice
    invoice.notes = "cambiada"
    with pytest.raises(Exception, match="registrada"):  # noqa: B017 (error de la base)
        from django.db import transaction

        with transaction.atomic():
            invoice.save(update_fields=["notes"])


def test_stale_draft_object_cannot_register_twice(ctx):
    """Dos copias en memoria del mismo borrador: la segunda relee y ve "registrada"."""
    invoice = pdraft(ctx)
    copy = PurchaseInvoice.objects.get(pk=invoice.pk)
    register(ctx, invoice)
    with pytest.raises(InvoicingError, match="registrada"):
        register(ctx, copy)
    with pytest.raises(InvoicingError, match="registrada"):
        services.edit_purchase_draft(copy, user=ctx.admin, notes="x")
    with pytest.raises(InvoicingError, match="registrada"):
        services.delete_purchase_draft(copy, user=ctx.admin)
    assert _sequence_value(datetime.date(2026, 1, 1)) == 1


def test_edit_rejects_unknown_and_protected_fields(ctx):
    invoice = pdraft(ctx)
    for field in ("status", "number", "total", "journal_entry", "currency", "company"):
        with pytest.raises(TypeError):
            services.edit_purchase_draft(invoice, user=ctx.admin, **{field: "x"})


def test_invoice_of_another_company_cannot_be_registered_from_this_one(
    ctx, company_a, company_b, pscene_b
):
    with company_context(company_b):
        foreign = pdraft(pscene_b)
    with company_context(company_a):
        with pytest.raises(InvoicingError, match="no existe"):
            register(ctx, foreign)
        with pytest.raises(InvoicingError, match="no existe"):
            services.edit_purchase_draft(foreign, user=ctx.admin, notes="x")
        with pytest.raises(InvoicingError, match="no existe"):
            services.delete_purchase_draft(foreign, user=ctx.admin)


# ================================================================== reversión


def test_purchase_entry_reversal_is_rejected_even_with_another_date_and_reference(ctx):
    invoice = register(ctx, pdraft(ctx)).invoice
    for date in (DAY, accounting.today()):
        with pytest.raises(AccountingError, match="factura de compra"):
            accounting.reverse_entry(
                invoice.journal_entry, date=date, user=ctx.admin, document_reference="ANUL-1"
            )
    assert not JournalEntry.objects.filter(reversal_of=invoice.journal_entry).exists()


def test_manual_entry_in_the_purchase_journal_can_still_be_reversed(ctx):
    entry = _manual(ctx)
    reversal = accounting.reverse_entry(
        entry, date=DAY, user=ctx.admin, document_reference="ANUL-MAN-1"
    )
    assert reversal.reversal_of_id == entry.pk


# ================================================================= moneda base


def test_base_currency_cannot_change_after_a_registration(ctx, company_a):
    register(ctx, pdraft(ctx))
    with pytest.raises(AccountingError, match="moneda base"):
        accounting.change_base_currency(currency="USD", user=ctx.admin)
    assert Company.all_objects.get(pk=company_a.pk).base_currency == "XAF"


def test_base_currency_can_change_again_once_drafts_are_deleted(ctx):
    invoice = pdraft(ctx)
    services.delete_purchase_draft(invoice, user=ctx.admin)
    accounting.change_base_currency(currency="EUR", user=ctx.admin)
    with pytest.raises(InvoicingError, match="moneda base"):
        pdraft(ctx)


# ======================================================= importes y redondeo


@pytest.mark.parametrize(
    ("quantity", "price", "discount", "amount"),
    [
        ("0.5", "1", "0", "1"),  # mitad hacia arriba
        ("0.4999", "1", "0", "0"),
        ("3", "0.3333", "0", "1"),
        ("1", "0.5", "0", "1"),
        ("1", "1.4999", "0", "1"),
        ("1", "999", "50", "500"),  # 499.5 -> 500
        ("1", "1000", "100", "0"),
        ("0.0001", "0.0001", "0", "0"),
        ("99999999999999.9999", "1", "0", "100000000000000"),
    ],
)
def test_line_amount_rounding_matches_the_database(ctx, quantity, price, discount, amount):
    invoice = pdraft(ctx, [pln(quantity=quantity, price=price, discount=discount)])
    assert invoice.lines.get().amount == D(amount)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", D("-1")),
        ("quantity", D("0")),
        ("unit_price", D("-0.0001")),
        ("discount_percent", D("-1")),
        ("discount_percent", D("100.01")),
        ("quantity", D("1.00001")),
        ("unit_price", D("1.00001")),
        ("discount_percent", D("1.001")),
        ("quantity", D("NaN")),
        ("unit_price", D("Infinity")),
        ("quantity", D("1e15")),
        ("unit_price", D("1e17")),
        ("quantity", 1.0),
        ("unit_price", 1000),
        ("quantity", True),
        ("unit_price", "1000"),
    ],
)
def test_bad_line_amounts_are_rejected(ctx, field, value):
    values = {
        "description": "x",
        "quantity": D("1"),
        "unit_price": D("1000"),
        "discount_percent": D("0"),
        "account": None,
        field: value,
    }
    with pytest.raises(InvoicingError):
        pdraft(ctx, [InvoiceLineInput(**values)])


def test_total_over_the_maximum_is_rejected(ctx):
    big = pln(quantity="99999999999999", price="99999")  # ≈ 1e19 > máximo
    with pytest.raises(InvoicingError, match="máximo"):
        pdraft(ctx, [big])
    near = pln(quantity="9999999999999", price="70000")  # ≈ 7e17 cada una
    with pytest.raises(InvoicingError, match="máximo"):
        pdraft(ctx, [near, near])


def test_very_large_total_registers_and_balances(ctx):
    invoice = register(ctx, pdraft(ctx, [pln(quantity="9999999999999", price="99999")])).invoice
    debit = sum(line.debit for line in JournalEntryLine.objects.filter(entry=invoice.journal_entry))
    credit = sum(
        line.credit for line in JournalEntryLine.objects.filter(entry=invoice.journal_entry)
    )
    assert debit == credit == invoice.total == D("999989999999900001")


def test_zero_amount_lines_do_not_produce_zero_entry_lines(ctx):
    invoice = register(
        ctx,
        pdraft(ctx, [pln(price="0", account=ctx.accounts["622"]), pln(price="10")]),
    ).invoice
    lines = JournalEntryLine.objects.filter(entry=invoice.journal_entry)
    assert sorted((line.account.code, line.debit, line.credit) for line in lines) == [
        ("401", D("0"), D("10")),
        ("601", D("10"), D("0")),
    ]


def test_two_hundred_lines_and_not_one_more(ctx):
    pdraft(ctx, [pln(price="1")] * 200)
    with pytest.raises(InvoicingError, match="200"):
        pdraft(ctx, [pln(price="1")] * 201, number="F-002")


# ======================================== libro registro y control de cuadre


def _manual(ctx, *, journal=None, account="401", debit=False, amount="300", party=True, ref="M-1"):
    payable = ctx.accounts[account]
    other = ctx.accounts["571"]
    first = accounting.LineInput(
        account=payable,
        debit=D(amount) if debit else D("0"),
        credit=D("0") if debit else D(amount),
        party=ctx.supplier if party else None,
    )
    second = accounting.LineInput(
        account=other,
        debit=D("0") if debit else D(amount),
        credit=D(amount) if debit else D("0"),
    )
    return accounting.create_entry(
        journal=journal or ctx.journal,
        date=DAY,
        description="Manual",
        document_reference=ref,
        lines=[first, second],
        user=ctx.admin,
    )


def _book(ctx, **params):
    return purchase_reports.received_invoices_book(user=ctx.admin, **{**MARCH, **params})


def test_book_balances_with_manual_movements_and_lists_them(ctx):
    register(ctx, pdraft(ctx, [pln(price="1000")]))
    _manual(ctx)  # abono manual a la 401
    _manual(ctx, debit=True, ref="PAGO-1")  # pago (cargo a la 401)
    book = _book(ctx)
    check = book.ledger_check
    assert book.total == check.book_total == check.invoice_entries_credit == D("1000")
    assert check.difference == 0
    assert check.manual_movements_count == 2
    assert check.manual_credit_total == check.manual_debit_total == D("300")
    assert check.manual_net == 0
    assert {m.document_reference for m in check.manual_movements} == {"M-1", "PAGO-1"}


def test_book_lists_the_manual_entry_and_its_reversal_linked(ctx):
    register(ctx, pdraft(ctx))
    entry = _manual(ctx)
    reversal = accounting.reverse_entry(entry, date=DAY, user=ctx.admin, document_reference="AN-1")
    check = _book(ctx).ledger_check
    assert check.difference == 0
    assert check.manual_movements_count == 2 and check.manual_net == 0
    by_entry = {m.entry_id: m for m in check.manual_movements}
    assert by_entry[entry.pk].reversed_by_number == reversal.number
    assert by_entry[reversal.pk].reversal_of_number == entry.number


def test_book_ignores_manual_entries_in_other_journals_and_other_accounts(ctx):
    register(ctx, pdraft(ctx))
    other = accounting.create_journal(code="OD2", name="Operaciones", user=ctx.admin)
    _manual(ctx, journal=other)
    _manual(ctx, account="411", ref="CLI-1")  # 41: no es de proveedores
    check = _book(ctx).ledger_check
    assert check.manual_movements_count == 0
    assert check.manual_journal_codes == ["ACH"]


def test_book_lists_manual_movements_to_any_40_subaccount(ctx):
    register(ctx, pdraft(ctx))
    ctx.accounts["408"] = accounting.create_account(
        code="408", name="Facturas no recibidas", user=ctx.admin, requires_party=True
    )
    _manual(ctx, account="408")
    check = _book(ctx).ledger_check
    assert [m.account_code for m in check.manual_movements] == ["408"]


def test_book_with_journal_changed_in_the_period_has_no_false_difference(ctx):
    register(ctx, pdraft(ctx, number="A"))
    new = accounting.create_journal(code="AC2", name="Compras 2", user=ctx.admin)
    services.update_purchasing_settings(user=ctx.admin, purchase_journal=new)
    register(ctx, pdraft(ctx, number="B", lines=[pln(price="500")]))
    _manual(ctx)  # en el diario anterior (ACH)
    check = _book(ctx).ledger_check
    assert check.journal_code == "AC2"
    assert check.invoice_entries_credit == D("1500") and check.difference == 0
    assert check.manual_journal_codes == ["AC2", "ACH"]
    assert check.manual_movements_count == 1


def test_book_uses_the_registration_date_not_the_supplier_date(ctx):
    register(
        ctx,
        pdraft(ctx, number="FEB", supplier_invoice_date=datetime.date(2026, 2, 27)),
    )
    register(
        ctx,
        pdraft(
            ctx,
            number="ABR",
            supplier_invoice_date=datetime.date(2026, 3, 30),
            registration_date=datetime.date(2026, 4, 2),
        ),
    )
    book = _book(ctx)
    assert [row.supplier_invoice_number for row in book.results] == ["FEB"]
    assert book.ledger_check.difference == 0


def test_book_rows_follow_registration_order_across_fiscal_years(ctx):
    dec = datetime.date(2025, 12, 31)
    jan = datetime.date(2026, 1, 2)
    register(ctx, pdraft(ctx, number="J", supplier_invoice_date=jan, registration_date=jan))
    register(ctx, pdraft(ctx, number="D", supplier_invoice_date=dec, registration_date=dec))
    book = purchase_reports.received_invoices_book(
        user=ctx.admin, date_from=datetime.date(2025, 12, 1), date_to=datetime.date(2026, 1, 31)
    )
    assert [row.number for row in book.results] == ["FC-2025-000001", "FC-2026-000001"]
    assert book.ledger_check.difference == 0


def test_book_of_a_viewer_and_of_another_company(ctx, company_a, company_b, viewer_a, pscene_b):
    register(ctx, pdraft(ctx))
    assert purchase_reports.received_invoices_book(user=viewer_a, **MARCH).count == 1
    with company_context(company_b):
        register(pscene_b, pdraft(pscene_b, [pln(price="7")]))
    with company_context(company_a):
        book = _book(ctx)
        assert book.count == 1 and book.total == D("1000")


# ================================================== la 6a (ventas) no cambió


def _sales_on_top(ctx):
    """Ventas sobre el escenario de compras (mismas cuentas 411 y 701)."""
    journal = accounting.create_journal(code="VEN", name="Ventas", user=ctx.admin)
    sales.update_invoicing_settings(
        user=ctx.admin,
        sales_journal=journal,
        receivable_account=ctx.accounts["411"],
        default_revenue_account=ctx.accounts["701"],
    )
    sales.update_fiscal_profile(
        user=ctx.admin,
        legal_name="Empresa Emisora SA",
        tax_id="nif 123",
        street_address="Calle Independencia 1",
        city="Malabo",
        region="Bioko Norte",
        legal_form="SA",
        share_capital=D("10000000"),
        trade_register_number="GQ-MAL-2020-B-1",
        trade_register_place="Malabo",
    )
    customer = party_services.create_party(
        user=ctx.admin, name="Cliente Uno SL", kind="company", is_customer=True, tax_id="C-1"
    )
    return journal, customer


def _issue(ctx, customer, price="1000"):
    invoice = sales.create_draft(
        user=ctx.admin,
        customer=customer,
        issue_date=DAY,
        lines=[InvoiceLineInput(description="Servicio", quantity=D("1"), unit_price=D(price))],
    )
    return sales.issue_invoice(invoice, user=ctx.admin).invoice


def test_sales_and_purchases_sharing_one_journal_keep_both_books_balanced(ctx):
    journal, customer = _sales_on_top(ctx)
    services.update_purchasing_settings(user=ctx.admin, purchase_journal=journal)
    _issue(ctx, customer)
    register(ctx, pdraft(ctx, [pln(price="700")]))
    sales_check = sales_reports.issued_invoices_book(user=ctx.admin, **MARCH).ledger_check
    assert sales_check.difference == 0 and sales_check.manual_movements_count == 0
    assert sales_check.invoice_entries_debit == D("1000")
    purchase_check = _book(ctx).ledger_check
    assert purchase_check.difference == 0 and purchase_check.manual_movements_count == 0
    assert purchase_check.invoice_entries_credit == D("700")


def test_sales_invoice_entry_reversal_keeps_its_own_message(ctx):
    _, customer = _sales_on_top(ctx)
    invoice = _issue(ctx, customer)
    with pytest.raises(AccountingError, match="abono"):
        accounting.reverse_entry(
            invoice.journal_entry, date=DAY, user=ctx.admin, document_reference="X-1"
        )


def test_purchase_with_our_own_sales_number_does_not_break_the_sales_invoice(ctx):
    """El proveedor numera igual que nuestra primera factura de venta: ambos asientos
    llevan el mismo justificante y cada uno se acepta por su propio vínculo."""
    _, customer = _sales_on_top(ctx)
    sale = _issue(ctx, customer)
    purchase = register(ctx, pdraft(ctx, number=sale.number)).invoice
    assert purchase.journal_entry.document_reference == sale.journal_entry.document_reference
    assert Invoice.objects.get(pk=sale.pk).number == sale.number


def test_manual_entry_cannot_reuse_the_supplier_number_with_sales_form(ctx):
    register(ctx, pdraft(ctx, number="FV-2026-000555"))
    with pytest.raises(AccountingError, match="factura de venta"):
        accounting.create_entry(
            journal=ctx.journal,
            date=DAY,
            description="manual",
            document_reference="FV-2026-000555",
            lines=[
                accounting.LineInput(account=ctx.accounts["601"], debit=D("1")),
                accounting.LineInput(account=ctx.accounts["571"], credit=D("1")),
            ],
            user=ctx.admin,
        )


def test_sales_invoice_entry_function_still_requires_the_sales_form(ctx):
    with pytest.raises(AccountingError):
        accounting.post_invoice_entry(
            journal=ctx.journal,
            date=DAY,
            description="x",
            document_reference="F-001",
            lines=[
                accounting.LineInput(account=ctx.accounts["601"], debit=D("1")),
                accounting.LineInput(account=ctx.accounts["571"], credit=D("1")),
            ],
            user=ctx.admin,
        )
