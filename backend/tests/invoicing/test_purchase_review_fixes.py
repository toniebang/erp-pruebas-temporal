"""Correcciones de la 6b tras las revisiones (decisiones del usuario, revisión de seguridad y
defectos del probador), en servicios, base (invoicing 0005, parties 0003) y API:

- cuenta de proveedores de la 40 salvo 402, 408 y 409; rebajas 60x9 siempre excluidas;
- total según la factura del proveedor (aviso en borrador, error al registrar, CHECK);
- plazo de pago como proveedor separado del de cliente (API de terceros);
- aviso fijo de registro sin IVA;
- quien crea una factura de compra es administrador o contador (trigger);
- configuración de compras validada en la base (cuenta y diario);
- primera configuración auditada como alta (compras y ventas);
- normalización del número del proveedor igual en Python y en la base;
- entrada estricta: identificadores como enteros de JSON, importes sin salto de línea
  final (compras, ventas y asientos).
"""

import pytest
from rest_framework.exceptions import ValidationError

from apps.accounting import services as accounting
from apps.accounting.serializers import RATE_RE, DecimalStringField, amount_field
from apps.core.models import AuditAction, AuditLog, Role
from apps.core.tenancy import company_context
from apps.invoicing import purchase_services as services
from apps.invoicing.models import InvoicingSettings, PurchaseInvoice, PurchaseInvoiceStatus
from apps.invoicing.purchase_models import (
    PurchasingSettings,
    expense_account_allowed,
    expense_prefix_problem,
    normalize_supplier_invoice_number,
    payable_account_allowed,
)
from apps.invoicing.purchase_reports import received_invoices_book
from apps.invoicing.serializers import DISCOUNT_RE, PRICE_RE, QUANTITY_RE
from apps.invoicing.services import InvoicingError
from apps.parties.models import Party
from tests.conftest import company_host

from ..accounting.helpers import CHECK_VIOLATION, db_accepts, db_rejects, sql
from .purchase_helpers import DAY, SUPPLIER_DAY, D, pdraft, pln, register
from .test_purchase_database import sql_register

pytestmark = pytest.mark.django_db

PURCHASES = "/api/invoicing/purchase-invoices/"
INVOICES = "/api/invoicing/invoices/"
BOOK = "/api/invoicing/reports/received-invoices/"
ENTRIES = "/api/accounting/entries/"
PARTIES = "/api/parties/"


@pytest.fixture
def ctx(company_a, pscene):
    with company_context(company_a):
        yield pscene


@pytest.fixture
def api(client_for, company_a):
    def _api(user):
        client = client_for(user)
        client.credentials(
            HTTP_AUTHORIZATION=client._credentials["HTTP_AUTHORIZATION"],
            HTTP_HOST=company_host(company_a),
        )
        return client

    return _api


def _purchase_payload(scene, **extra):
    return {
        "supplier": scene.supplier.pk,
        "supplier_invoice_number": "F-2026/90",
        "supplier_invoice_date": SUPPLIER_DAY.isoformat(),
        "registration_date": DAY.isoformat(),
        "supplier_total": "1000",
        "lines": [{"description": "Material", "quantity": "1", "unit_price": "1000"}],
        **extra,
    }


def _count_purchases(company):
    with company_context(company):
        return PurchaseInvoice.objects.count()


# ======================================================== cuentas (decisiones)


@pytest.mark.parametrize(
    ("code", "extra", "allowed"),
    [
        ("6019", [], False),  # rebajas obtenidas sobre compras de mercaderías
        ("60191", [], False),  # y sus subcuentas
        ("6029", ["60"], False),  # aunque un prefijo las cubra
        ("6089", ["608"], False),
        ("60891", ["6089"], False),
        ("6010", [], True),
        ("6011", [], True),
        ("6091", [], False),  # 609
        ("619", [], False),  # rebajas obtenidas en transportes (plan oficial, p. 445)
        ("6191", ["61"], False),
        ("618", [], True),
        ("629", [], True),  # el plan oficial no reserva 629 ni 639 para rebajas
    ],
)
def test_60x9_discounts_are_always_excluded(code, extra, allowed):
    assert expense_account_allowed(code, extra) is allowed


@pytest.mark.parametrize("prefix", ["6019", "6029", "60891", "619", "6191"])
def test_60x9_prefixes_are_rejected(prefix):
    assert expense_prefix_problem(prefix) is not None


@pytest.mark.parametrize(
    ("code", "allowed"),
    [
        ("40", True),
        ("401", True),
        ("4011", True),
        ("404", True),
        ("402", False),
        ("4021", False),
        ("408", False),
        ("4081", False),
        ("409", False),
        ("4091", False),
        ("411", False),
        ("4", False),
    ],
)
def test_payable_account_rule(code, allowed):
    assert payable_account_allowed(code) is allowed


def test_60x9_line_and_default_account_are_rejected_by_the_service(ctx):
    account = accounting.create_account(code="6019", name="Rebajas obtenidas", user=ctx.admin)
    with pytest.raises(InvoicingError, match="60x9"):
        pdraft(ctx, [pln(account=account)])
    with pytest.raises(InvoicingError):
        services.update_purchasing_settings(user=ctx.admin, default_expense_account=account)
    with pytest.raises(InvoicingError):
        services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["6019"])


# ============================================== total según la factura del proveedor


def test_supplier_total_is_required_and_checked(ctx):
    for bad in (None, D("0"), D("-1"), D("1.5"), "1000"):
        with pytest.raises(InvoicingError):
            pdraft(ctx, supplier_total=bad)
    assert not PurchaseInvoice.objects.exists()


def test_draft_with_different_supplier_total_warns_and_cannot_be_registered(ctx):
    invoice = pdraft(ctx, supplier_total=D("1500"))
    assert invoice.supplier_total == D("1500") and invoice.total == D("1000")
    warnings = services.purchase_draft_warnings(invoice)
    assert any("no coincide" in w and "diferencia: 500" in w for w in warnings)

    with pytest.raises(InvoicingError, match=r"\(1500\).*\(1000\); diferencia: 500"):
        register(ctx, invoice)
    invoice.refresh_from_db()
    assert invoice.status == PurchaseInvoiceStatus.DRAFT and invoice.number is None
    assert not sql("SELECT 1 FROM invoicing_purchaseinvoicesequence")

    invoice = services.edit_purchase_draft(invoice, user=ctx.admin, supplier_total=D("1000"))
    assert services.purchase_draft_warnings(invoice) == []
    log = AuditLog.objects.filter(
        object_type=invoice._meta.label, object_id=str(invoice.pk), action=AuditAction.UPDATE
    ).get()
    assert log.changes["supplier_total"] == ["1500", "1000"]
    registered = register(ctx, invoice).invoice
    assert registered.supplier_total == registered.total == D("1000")


def test_lower_supplier_total_shows_a_negative_difference(ctx):
    invoice = pdraft(ctx, supplier_total=D("900"))
    with pytest.raises(InvoicingError, match="diferencia: -100"):
        register(ctx, invoice)


def test_changing_lines_keeps_the_supplier_total_and_warns(ctx):
    invoice = pdraft(ctx)
    invoice = services.edit_purchase_draft(invoice, user=ctx.admin, lines=[pln(price="700")])
    assert invoice.supplier_total == D("1000")
    assert any("diferencia: 300" in w for w in services.purchase_draft_warnings(invoice))


def test_supplier_total_mismatch_is_rejected_by_the_database_at_registration(ctx):
    invoice = pdraft(ctx)
    sql("UPDATE invoicing_purchaseinvoice SET supplier_total = 999 WHERE id = %s", [invoice.pk])
    invoice.refresh_from_db()
    assert db_rejects(lambda: sql_register(ctx, invoice)) == CHECK_VIOLATION
    sql("UPDATE invoicing_purchaseinvoice SET supplier_total = 1000 WHERE id = %s", [invoice.pk])
    invoice.refresh_from_db()
    db_accepts(lambda: sql_register(ctx, invoice))


def test_negative_supplier_total_is_rejected_by_the_database(ctx):
    invoice = pdraft(ctx)
    statement = "UPDATE invoicing_purchaseinvoice SET supplier_total = -1 WHERE id = %s"
    assert db_rejects(lambda: sql(statement, [invoice.pk])) == CHECK_VIOLATION


def test_received_book_includes_the_supplier_total(ctx):
    register(ctx, pdraft(ctx))
    book = received_invoices_book(user=ctx.admin, date_from=DAY, date_to=DAY)
    assert [row.supplier_total for row in book.results] == [D("1000")]


# ========================================================== aviso fijo sin IVA


def test_registration_warning_says_no_vat_as_expense_line_and_not_for_production(ctx):
    result = register(ctx, pdraft(ctx))
    warning = result.warnings[0]
    assert warning == services.VAT_NOT_REGISTERED_WARNING
    assert "no metas el IVA" in warning and "línea de gasto" in warning
    assert "producción hasta la función 7" in warning


# ============================================== quien crea: admin o contador (BD)


INSERT_DRAFT = (
    "INSERT INTO invoicing_purchaseinvoice (company_id, status, supplier_id, currency, "
    "supplier_invoice_number, supplier_invoice_number_normalized, supplier_invoice_date, "
    "notes, total, supplier_total, created_at, created_by_id, updated_at, supplier_name, "
    "supplier_tax_id, supplier_address, supplier_city, supplier_country, supplier_kind) "
    "VALUES (%s, 'draft', %s, 'XAF', 'X-1', 'X1', %s, '', 0, 0, now(), %s, now(), "
    "'', '', '', '', '', '')"
)


@pytest.mark.parametrize(
    ("who", "ok"), [("admin", True), ("accountant", True), ("viewer", False), ("none", False)]
)
def test_creator_must_be_admin_or_accountant_in_the_database(ctx, member, make_user, who, ok):
    if who == "admin":
        user = ctx.admin
    elif who == "none":
        user = make_user("nadie.compras@example.com")
    else:
        user = member(Role.ACCOUNTANT if who == "accountant" else Role.VIEWER)
    args = [ctx.supplier.company_id, ctx.supplier.pk, SUPPLIER_DAY, user.pk]
    if ok:
        db_accepts(lambda: sql(INSERT_DRAFT, args))
    else:
        assert db_rejects(lambda: sql(INSERT_DRAFT, args)) == CHECK_VIOLATION


def test_creator_with_deactivated_membership_is_rejected(ctx, member):
    user = member(Role.ACCOUNTANT)
    sql("UPDATE core_membership SET is_active = false WHERE user_id = %s", [user.pk])
    args = [ctx.supplier.company_id, ctx.supplier.pk, SUPPLIER_DAY, user.pk]
    assert db_rejects(lambda: sql(INSERT_DRAFT, args)) == CHECK_VIOLATION


# ================================================= configuración validada en la BD

SET_PAYABLE = "UPDATE invoicing_purchasingsettings SET payable_account_id = %s"


@pytest.mark.parametrize("code", ["402", "4021", "408", "409"])
def test_excluded_payable_accounts_are_rejected_by_the_database(ctx, code):
    account = accounting.create_account(code=code, name="X", user=ctx.admin, requires_party=True)
    assert db_rejects(lambda: sql(SET_PAYABLE, [account.pk])) == CHECK_VIOLATION


def test_payable_account_properties_are_checked_by_the_database(ctx):
    admin = ctx.admin
    good = accounting.create_account(code="4015", name="Buena", user=admin, requires_party=True)
    db_accepts(lambda: sql(SET_PAYABLE, [good.pk]))

    without_party = accounting.create_account(code="4012", name="Sin tercero", user=admin)
    inactive = accounting.create_account(
        code="4013", name="Inactiva", user=admin, requires_party=True
    )
    accounting.set_account_active(inactive, is_active=False, user=admin)
    group = accounting.create_account(
        code="4016", name="Agrupación", user=admin, requires_party=True, allows_posting=False
    )
    parent = accounting.create_account(
        code="4014", name="Con subcuentas", user=admin, requires_party=True
    )
    accounting.create_account(code="40141", name="Hija", user=admin, requires_party=True)
    for account in (without_party, inactive, group, parent):
        assert db_rejects(lambda a=account: sql(SET_PAYABLE, [a.pk])) == CHECK_VIOLATION


def test_inactive_purchase_journal_is_rejected_by_the_database(ctx):
    statement = "UPDATE invoicing_purchasingsettings SET purchase_journal_id = %s"
    inactive = accounting.create_journal(code="AC2", name="Compras 2", user=ctx.admin)
    accounting.set_journal_active(inactive, is_active=False, user=ctx.admin)
    assert db_rejects(lambda: sql(statement, [inactive.pk])) == CHECK_VIOLATION
    active = accounting.create_journal(code="AC3", name="Compras 3", user=ctx.admin)
    db_accepts(lambda: sql(statement, [active.pk]))


def test_60x9_default_account_and_prefix_are_rejected_by_the_database(ctx):
    account = accounting.create_account(code="6029", name="Rebajas", user=ctx.admin)
    statement = "UPDATE invoicing_purchasingsettings SET default_expense_account_id = %s"
    assert db_rejects(lambda: sql(statement, [account.pk])) == CHECK_VIOLATION
    statement = "UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = %s"
    assert db_rejects(lambda: sql(statement, ["{6019}"])) == CHECK_VIOLATION


def test_619_is_rejected_by_the_service_and_the_database(ctx):
    account = accounting.create_account(code="619", name="Rebajas transporte", user=ctx.admin)
    with pytest.raises(InvoicingError, match="619"):
        pdraft(ctx, [pln(account=account)])
    statement = "UPDATE invoicing_purchasingsettings SET default_expense_account_id = %s"
    assert db_rejects(lambda: sql(statement, [account.pk])) == CHECK_VIOLATION
    statement = "UPDATE invoicing_purchasingsettings SET extra_expense_prefixes = %s"
    assert db_rejects(lambda: sql(statement, ["{619}"])) == CHECK_VIOLATION
    rows = sql(
        "SELECT invoicing_expense_code_allowed('6191', ARRAY['61']), "
        "invoicing_expense_code_allowed('618', ARRAY[]::text[])"
    )
    assert rows == [(False, True)]


def test_new_functions_have_fixed_search_path():
    rows = sql(
        "SELECT proname FROM pg_proc WHERE proname IN ('invoicing_supplier_number_key', "
        "'invoicing_payable_code_allowed') AND (proconfig IS NULL OR NOT EXISTS "
        "(SELECT 1 FROM unnest(proconfig) c WHERE c LIKE 'search_path=%%'))"
    )
    assert rows == []
    assert sql(
        "SELECT count(*) FROM pg_proc WHERE proname IN ('invoicing_supplier_number_key', "
        "'invoicing_payable_code_allowed')"
    ) == [(2,)]


# ======================================================= alta de la configuración


def test_first_purchasing_settings_are_audited_as_create(ctx):
    settings = PurchasingSettings.objects.get()
    logs = AuditLog.objects.filter(object_type=settings._meta.label, object_id=str(settings.pk))
    assert list(logs.values_list("action", flat=True)) == [AuditAction.CREATE]
    assert logs.get().changes["payable_account"]
    services.update_purchasing_settings(user=ctx.admin, extra_expense_prefixes=["64"])
    assert logs.filter(action=AuditAction.UPDATE).count() == 1


def test_first_invoicing_settings_are_audited_as_create(company_a, scene):
    with company_context(company_a):
        settings = InvoicingSettings.objects.get()
        logs = AuditLog.objects.filter(object_type=settings._meta.label, object_id=str(settings.pk))
        assert list(logs.values_list("action", flat=True)) == [AuditAction.CREATE]


# ============================================ número del proveedor: Python = base


NUMBERS = [
    "F-001",
    "fv-2026/001",
    "straße-1",
    "STRAẞE-1",  # eszett mayúscula
    "ＦＶ２０２６",  # ancho completo
    "F-١",  # cifra arábigo-índica
    "٠١٢٣",
    "१२",  # devanagari
    "１２",  # cifras de ancho completo
    "é-1",
    "é-1",  # e + acento combinante (NFKC compone)
    "Á̂-1",  # marcas que no se componen
    "Nº 15",
    "ﬁ-1",  # ligadura fi
    "Ⅻ-1",  # número romano XII (NFKC lo descompone)
    "½",  # fracción 1/2
    "σς-Σ",
    "ΐ",
    "Ǆ-ǅ-ǆ",
    "Ωmega",
    "дом-1",
    "中文-1",
]


@pytest.mark.parametrize("number", NUMBERS)
def test_python_and_database_normalization_agree(number):
    expected = normalize_supplier_invoice_number(number)
    assert sql("SELECT invoicing_supplier_number_key(%s)", [number]) == [(expected,)]


def test_digits_of_other_scripts_are_duplicates_end_to_end(ctx):
    register(ctx, pdraft(ctx, number="F-1"))
    with pytest.raises(InvoicingError):
        register(ctx, pdraft(ctx, number="F-١"))


def test_capital_sharp_s_is_a_duplicate_end_to_end(ctx):
    register(ctx, pdraft(ctx, number="straße-1"))
    with pytest.raises(InvoicingError):
        register(ctx, pdraft(ctx, number="STRAẞE-1"))


def test_number_the_database_normalizes_differently_is_rejected(ctx, monkeypatch):
    """Si los dos cálculos difieren (p. ej. letras que la versión de Unicode de la base aún
    no conoce), el servicio rechaza el número con un mensaje claro en vez de un error de
    la base."""
    monkeypatch.setattr(services, "normalize_supplier_invoice_number", lambda value: "DISTINTO")
    with pytest.raises(InvoicingError, match="no puede comparar"):
        pdraft(ctx, number="é-1")


# ============================================================ entrada estricta


@pytest.mark.parametrize("field", ["quantity", "unit_price", "discount_percent"])
def test_sales_line_amount_with_trailing_newline_is_rejected(api, scene, admin_a, field):
    line = {"description": "S", "quantity": "1", "unit_price": "1000", field: "1\n"}
    body = {"customer": scene.customer.pk, "issue_date": DAY.isoformat(), "lines": [line]}
    response = api(admin_a).post(INVOICES, body, format="json")
    assert response.status_code == 400, response.data


def test_entry_amount_with_trailing_newline_is_rejected(api, company_a, scene, admin_a):
    from tests.accounting.helpers import od_journal

    with company_context(company_a):
        journal = od_journal().pk
    body = {
        "journal": journal,
        "document_reference": "X-1",
        "date": "2026-03-02",
        "description": "Prueba",
        "lines": [
            {"account": scene.accounts["601"].pk, "debit": "500\n"},
            {"account": scene.accounts["571"].pk, "credit": "500"},
        ],
    }
    response = api(admin_a).post(ENTRIES, body, format="json")
    assert response.status_code == 400
    assert "Importe no válido" in response.json()["lines"]["0"]["debit"][0]


@pytest.mark.parametrize(
    ("pattern", "value"),
    [
        (RATE_RE, "1.5\n"),
        (QUANTITY_RE, "2\n"),
        (PRICE_RE, "10\n"),
        (DISCOUNT_RE, "5\n"),
        (RATE_RE, "\n1"),
    ],
)
def test_decimal_string_field_rejects_trailing_newline(pattern, value):
    field = DecimalStringField(pattern=pattern, hint="x")
    with pytest.raises(ValidationError):
        field.to_internal_value(value)
    assert field.to_internal_value(value.strip()) == D(value.strip())


def test_amount_field_rejects_trailing_newline():
    with pytest.raises(ValidationError):
        amount_field().to_internal_value("1000\n")


@pytest.mark.parametrize("value", ["1000\n", 1000, "1000.5", "-1", ""])
def test_api_supplier_total_must_be_a_valid_string(api, pscene, admin_a, company_a, value):
    response = api(admin_a).post(
        PURCHASES, _purchase_payload(pscene, supplier_total=value), format="json"
    )
    assert response.status_code == 400, response.data
    assert _count_purchases(company_a) == 0


def test_api_supplier_total_is_required(api, pscene, admin_a, company_a):
    body = _purchase_payload(pscene)
    del body["supplier_total"]
    response = api(admin_a).post(PURCHASES, body, format="json")
    assert response.status_code == 400
    assert "supplier_total" in response.data
    assert _count_purchases(company_a) == 0


def test_api_supplier_total_flow(api, pscene, admin_a):
    client = api(admin_a)
    response = client.post(
        PURCHASES, _purchase_payload(pscene, supplier_total="1200"), format="json"
    )
    assert response.status_code == 201, response.data
    pk = response.data["id"]
    assert response.data["supplier_total"] == "1200" and response.data["total"] == "1000"
    assert any("diferencia: 200" in w for w in response.data["warnings"])

    response = client.post(f"{PURCHASES}{pk}/register/", {"expected_version": 1}, format="json")
    assert response.status_code == 400
    assert "diferencia: 200" in str(response.data)

    response = client.post(
        f"{PURCHASES}{pk}/edit/", {"expected_version": 1, "supplier_total": "1000"}, format="json"
    )
    assert response.status_code == 200 and response.data["warnings"] == []
    response = client.post(f"{PURCHASES}{pk}/register/", {"expected_version": 2}, format="json")
    assert response.status_code == 200, response.data

    response = client.get(BOOK, {"date_from": DAY.isoformat(), "date_to": DAY.isoformat()})
    assert [row["supplier_total"] for row in response.data["results"]] == ["1000"]


@pytest.mark.parametrize("value", ["5", 5.0, True])
def test_api_supplier_must_be_a_json_integer(api, pscene, admin_a, company_a, value):
    response = api(admin_a).post(
        PURCHASES, _purchase_payload(pscene, supplier=value), format="json"
    )
    assert response.status_code == 400, response.data
    assert _count_purchases(company_a) == 0


@pytest.mark.parametrize("value", ["1", 1.0, True])
def test_api_purchase_line_account_must_be_a_json_integer(api, pscene, admin_a, company_a, value):
    line = {"description": "M", "quantity": "1", "unit_price": "1000", "account": value}
    response = api(admin_a).post(PURCHASES, _purchase_payload(pscene, lines=[line]), format="json")
    assert response.status_code == 400, response.data
    assert _count_purchases(company_a) == 0


@pytest.mark.parametrize("value", ["1", 1.0, True])
def test_api_sales_line_account_must_be_a_json_integer(api, scene, admin_a, value):
    line = {"description": "M", "quantity": "1", "unit_price": "1000", "account": value}
    body = {"customer": scene.customer.pk, "issue_date": DAY.isoformat(), "lines": [line]}
    response = api(admin_a).post(INVOICES, body, format="json")
    assert response.status_code == 400, response.data


def test_api_line_account_as_integer_is_accepted(api, pscene, admin_a):
    line = {
        "description": "M",
        "quantity": "1",
        "unit_price": "1000",
        "account": pscene.accounts["605"].pk,
    }
    response = api(admin_a).post(PURCHASES, _purchase_payload(pscene, lines=[line]), format="json")
    assert response.status_code == 201, response.data


# ========================================== plazo de pago como proveedor (terceros)


def test_party_api_supplier_payment_term(api, admin_a, company_a):
    client = api(admin_a)
    body = {"name": "Prov SA", "kind": "company", "is_supplier": True}
    response = client.post(PARTIES, {**body, "supplier_payment_term_days": 45}, format="json")
    assert response.status_code == 201, response.data
    data = response.data
    assert data["supplier_payment_term_days"] == 45 and data["payment_term_days"] is None
    pk = data["id"]

    response = client.post(f"{PARTIES}{pk}/edit/", {"supplier_payment_term_days": 0}, format="json")
    assert response.status_code == 200 and response.data["supplier_payment_term_days"] == 0
    response = client.post(
        f"{PARTIES}{pk}/edit/", {"supplier_payment_term_days": None}, format="json"
    )
    assert response.status_code == 200 and response.data["supplier_payment_term_days"] is None
    with company_context(company_a):
        log = AuditLog.objects.filter(
            object_type=Party._meta.label, object_id=str(pk), action=AuditAction.UPDATE
        ).first()
        assert "supplier_payment_term_days" in log.changes


@pytest.mark.parametrize("value", ["30", 30.0, True, -1, 1000])
def test_party_api_rejects_bad_supplier_payment_term(api, admin_a, company_a, value):
    body = {"name": "Prov SA", "kind": "company", "supplier_payment_term_days": value}
    response = api(admin_a).post(PARTIES, body, format="json")
    assert response.status_code == 400, response.data
    with company_context(company_a):
        assert not Party.objects.exists()


def test_supplier_payment_term_range_in_the_database(ctx):
    statement = "UPDATE parties_party SET supplier_payment_term_days = %s WHERE id = %s"
    assert db_rejects(lambda: sql(statement, [1000, ctx.supplier.pk])) == CHECK_VIOLATION
    db_accepts(lambda: sql(statement, [999, ctx.supplier.pk]))
