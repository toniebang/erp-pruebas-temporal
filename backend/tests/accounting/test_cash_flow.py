"""Estado de flujos de tesorería (función 9.4): cada operación en su línea, lo que no es
dinero fuera y cuadre con la tesorería del balance."""

import random

import pytest

from apps.accounting import cash_flow, statement_layout
from apps.core.tenancy import company_context
from tests.accounting.helpers import reverse_entry

from .test_statements import END_LAST_YEAR, LAST_YEAR, THIS_YEAR, Books, _leaves

pytestmark = pytest.mark.django_db


@pytest.fixture
def books(company_a, admin_a):
    return Books(company_a, admin_a)


def flows(books, year=2026, *, previous=False, difference=0):
    """Líneas (sin sumas) con importe, tras comprobar que el estado cuadra."""
    report = books.report(year)
    checks = report.previous_checks if previous else report.checks
    assert checks.cash_difference == difference
    values = {
        item.row.ref: (item.previous if previous else item.current).value
        for item in report.cash_flows
    }
    balance = {item.row.ref: item for item in (*report.assets, *report.liabilities)}
    side = "previous" if previous else "current"
    cash = getattr(balance["BT"], side).value - getattr(balance["DT"], side).value
    assert values["ZH"] + difference == cash
    assert values["ZG"] == values["ZB"] + values["ZC"] + values["ZF"]
    lines = {row.ref for row in statement_layout.CASH_FLOWS if row.kind == statement_layout.LINE}
    return {ref: int(value) for ref, value in values.items() if ref in lines and value}


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        # Explotación: venta y compra a crédito, cobro parcial, existencias.
        ([[("411", 900), ("701", -900)]], {"FA": 900, "FD": -900}),
        (
            [[("411", 900), ("701", -900)], [("521", 400), ("411", -400)]],
            {"FA": 900, "FD": -500},
        ),
        ([[("601", 300), ("401", -300)]], {"FA": -300, "FE": 300}),
        ([[("311", 80), ("6031", -80)]], {"FA": 80, "FC": -80}),
        ([[("571", 50), ("4191", -50)]], {"FE": 50}),
        # Gastos sin dinero: amortización, provisión y su reversión.
        ([[("6813", 120), ("2844", -120)]], {}),
        ([[("6911", 70), ("191", -70)], [("191", 70), ("7911", -70)]], {}),
        # Provisión que se paga sin revertirla antes: sale dinero de la explotación.
        ([[("6911", 70), ("191", -70)], [("191", 70), ("521", -70)]], {"FA": -70}),
        # Deterioro de clientes (659, dentro del excedente bruto) con la 491.
        ([[("6594", 30), ("4912", -30)]], {"FA": -30, "FD": 30}),
        # Inmovilizado: al contado, a crédito (solo lo pagado) y producido.
        ([[("2441", 500), ("521", -500)]], {"FG": -500}),
        ([[("213", 90), ("4811", -90)]], {}),
        ([[("2441", 500), ("4812", -500)], [("4812", 200), ("521", -200)]], {"FG": -200}),
        ([[("2441", 60), ("722", -60)]], {"FA": 60, "FG": -60}),
        ([[("251", 40), ("521", -40)], [("213", 100), ("251", -40), ("521", -60)]], {"FF": -100}),
        # Préstamo concedido y devuelto.
        ([[("271", 300), ("521", -300)], [("521", 100), ("271", -100)]], {"FH": -300, "FJ": 100}),
        # Venta de inmovilizado: baja contable fuera, solo cuenta lo cobrado.
        (
            [
                [("812", 200), ("2844", 300), ("2441", -500)],
                [("4852", 260), ("822", -260)],
                [("521", 100), ("4852", -100)],
            ],
            {"FI": 100, "FG": 0},
        ),
        ([[("521", 45), ("7542", -45)]], {"FI": 45}),
        ([[("4142", 45), ("7542", -45)]], {}),
        ([[("4142", 45), ("7542", -45)], [("521", 45), ("4142", -45)]], {"FI": 45}),
        # Con IVA y a crédito: nada hasta que se paga o se cobra.
        ([[("2441", 1000), ("4451", 150), ("4812", -1150)]], {}),
        (
            [
                [("2441", 1000), ("4451", 150), ("4812", -1150)],
                [("4812", 1150), ("521", -1150)],
            ],
            {"FG": -1150},
        ),
        ([[("2441", 1000), ("4451", 150), ("521", -1150)]], {"FD": -150, "FG": -1000}),
        ([[("4852", 1150), ("822", -1000), ("4431", -150)]], {}),
        # Entrega a uno mismo: el IVA soportado y el repercutido se anulan.
        (
            [[("2441", 90), ("722", -90), ("4451", 10), ("4431", -10)]],
            {"FA": 90, "FG": -90, "FD": -10, "FE": 10},
        ),
        ([[("521", 45), ("826", -45)]], {"FJ": 45}),
        # Capital: en dinero, en especie, con reservas y convirtiendo deuda.
        ([[("4612", 1000), ("1013", -1000)], [("521", 700), ("4612", -700)]], {"FK": 700}),
        ([[("4611", 400), ("1013", -400)], [("2313", 400), ("4611", -400)]], {}),
        ([[("118", 150), ("1013", -150)]], {}),
        (
            [[("521", 500), ("4621", -500)], [("4621", 90), ("1013", -90)]],
            {"FE": 500},
        ),
        ([[("4621", 90), ("1013", -90)]], {}),
        ([[("521", 90), ("4621", -90)], [("4621", 90), ("1013", -90)]], {"FE": 90}),
        ([[("1048", 35), ("521", -35)]], {"FM": -35}),
        ([[("1047", 35), ("724", -35)]], {}),  # autoconsumo: no es dinero
        # Capital o préstamo que paga una cuenta operativa: no entra dinero.
        (
            [[("601", 500), ("4011", -500)], [("4011", 500), ("1013", -500)]],
            {"FA": -500, "FE": 500},
        ),
        ([[("4611", 200), ("1013", -200)], [("311", 200), ("4611", -200)]], {}),
        ([[("4011", 500), ("1686", -500)]], {}),
        ([[("4581", 300), ("1021", -300)], [("521", 100), ("4581", -100)]], {"FK": 100}),
        # Error de un ejercicio anterior contra la 12: sale el dinero al pagarlo.
        ([[("129", 400), ("4011", -400)]], {"FA": -400, "FE": 400}),
        ([[("129", 400), ("4011", -400)], [("4011", 400), ("521", -400)]], {"FA": -400}),
        # Dividendos: al pagarlos, no al acordarlos.
        ([[("121", 80), ("4651", -80)], [("4651", 50), ("521", -50)]], {"FN": -50}),
        ([[("121", 80), ("4651", -72), ("4424", -8)]], {"FA": -8, "FE": 8}),
        # Condonar, donar en especie y dar por perdido: no es dinero.
        ([[("162", 500), ("846", -500)]], {}),
        ([[("2441", 100), ("845", -100)]], {}),
        ([[("521", 100), ("845", -100)]], {"FA": 100}),
        ([[("836", 300), ("2711", -300)]], {}),
        ([[("834", 80), ("4852", -80)]], {}),
        # Subvención de inversión: al cobrarla; su paso a resultados no es dinero.
        ([[("4494", 600), ("1411", -600)], [("521", 250), ("4494", -250)]], {"FL": 250}),
        ([[("1411", 60), ("7991", -60)]], {}),
        # Deuda: recibida, devuelta con intereses, intereses devengados.
        ([[("521", 1000), ("162", -1000)]], {"FO": 1000}),
        ([[("162", 200), ("6712", 15), ("521", -215)]], {"FA": -15, "FQ": -200}),
        ([[("6712", 12), ("1662", -12)]], {"FA": -12, "FE": 12}),
        ([[("6712", 12), ("1662", -12)], [("1662", 12), ("162", -12)]], {"FA": -12, "FE": 12}),
        ([[("6713", 12), ("183", -12)], [("183", 12), ("521", -12)]], {"FA": -12}),
        ([[("4783", 10), ("4042", -10)]], {}),
        ([[("4713", 1000), ("1611", -1000)], [("521", 600), ("4713", -600)]], {"FO": 600}),
        ([[("521", 70), ("1651", -70)]], {"FP": 70}),
        # Arrendamiento financiero: el alta no es dinero; la cuota, sí.
        (
            [[("2451", 800), ("173", -800)], [("173", 100), ("6723", 20), ("521", -120)]],
            {"FA": -20, "FQ": -100},
        ),
        # Cuota facturada por el proveedor y pagada después: la devolución sigue siendo FQ.
        (
            [[("173", 100), ("6723", 20), ("401", -120)], [("401", 120), ("521", -120)]],
            {"FA": -20, "FQ": -100},
        ),
        # Cuenta corriente de un socio: como en el balance.
        ([[("521", 500), ("4621", -500)]], {"FE": 500}),
        # Diferencia de conversión de un crédito: sin efecto.
        ([[("4781", 9), ("411", -9)]], {}),
        # Revalorización, y descubierto bancario (no es un préstamo).
        ([[("222", 700), ("1062", -700)]], {}),
        ([[("605", 40), ("522", -40)]], {"FA": -40}),
    ],
)
def test_each_operation_goes_to_its_line(books, entries, expected):
    for lines in entries:
        books.entry(*lines)
    assert flows(books) == {ref: value for ref, value in expected.items() if value}


def test_starts_from_last_year_and_shows_it_beside(books):
    books.move("521", "1013", 5_000, date=LAST_YEAR)
    books.move("2441", "521", 1_000, date=LAST_YEAR)
    books.move("411", "701", 300, date=LAST_YEAR)
    books.move("521", "411", 200)
    report = books.report()
    line = {item.row.ref: item for item in report.cash_flows}
    assert (line["ZA"].previous.value, line["ZH"].previous.value) == (0, 4_000)
    assert (line["ZA"].current.value, line["ZH"].current.value) == (4_000, 4_200)
    assert flows(books) == {"FD": 200}
    assert flows(books, previous=True) == {"FA": 300, "FD": -300, "FG": -1_000, "FK": 5_000}


def test_closing_the_accounts_and_applying_the_result_change_nothing(books):
    books.move("521", "701", 900, date=LAST_YEAR)
    books.move("701", "131", 900, date=END_LAST_YEAR)
    books.move("131", "121", 900)
    assert flows(books, previous=True) == {"FA": 900}
    assert flows(books) == {}


def test_a_reversal_cancels_its_entry_in_the_same_line(books):
    loan = books.move("521", "162", 1_000)
    books.move("521", "162", 300)
    with company_context(books.company):
        reverse_entry(loan, date=THIS_YEAR, user=books.user)
    assert flows(books) == {"FO": 300}


def test_entry_that_mixes_cash_and_non_cash_is_reported_not_guessed(books):
    mixed = books.entry(("2441", 100), ("521", -20), ("162", -80))
    assert flows(books) == {"FG": -100, "FO": 80}
    assert [item.id for item in books.report().cash_entries] == [mixed.pk]


@pytest.mark.parametrize(
    "lines",
    [
        # Apertura del primer ejercicio, capital que en parte salda deudas y resultados
        # llevados directamente a la tesorería.
        [("521", 1000), ("311", 200), ("411", 300), ("1013", -1500)],
        [("521", 1000), ("401", -200), ("1013", -800)],
        [("4621", 90), ("521", 10), ("1013", -100)],
        [("4011", 90), ("521", 10), ("1686", -100)],
        [("121", 70), ("521", -70)],
    ],
)
def test_entries_whose_cash_part_is_unknown_are_reported(books, lines):
    entry = books.entry(*lines)
    flows(books)
    assert [item.id for item in books.report().cash_entries] == [entry.pk]


def test_loan_paid_net_of_its_fees_is_not_reported(books):
    books.entry(("521", 95), ("6318", 4), ("4454", 1), ("162", -100))
    assert flows(books) == {"FA": -4, "FD": -1, "FO": 100}
    assert books.report().cash_entries == []


def test_account_without_line_shows_up_as_difference(books):
    books.move("585", "521", 40)
    assert flows(books, difference=-40) == {}


def test_sale_with_everything_in_one_entry(books):
    books.entry(("521", 260), ("812", 200), ("2844", 300), ("2441", -500), ("822", -260))
    assert flows(books) == {"FI": 260}
    assert books.report().cash_entries == []


def test_always_reconciles_with_the_balance_sheet(books):
    """Asientos al azar con cuentas de todas las clases: nunca aparece una diferencia."""
    codes = [
        code
        for code in _leaves()
        if not code.startswith(("13", "9", "186", "187", "188", "475", "585", "588"))
        # Caja y similares no admiten saldo acreedor: el balance ya lo avisa.
        and not code.startswith(("54", "55", "57", "58"))
    ]
    chance = random.Random(20261225)  # noqa: S311
    for date in (LAST_YEAR, THIS_YEAR):
        for _ in range(60):
            picked = chance.sample(codes, 4)
            amounts = [chance.randint(1, 900) * chance.choice((1, -1)) for _ in range(3)]
            if sum(amounts):
                books.entry(
                    *zip(picked, [*amounts, -sum(amounts)], strict=True),
                    date=date,
                )
    flows(books)
    flows(books, previous=True)


def test_families_use_existing_lines_and_every_line_is_reachable():
    lines = {row.ref for row in statement_layout.CASH_FLOWS if row.kind == statement_layout.LINE}
    used = set(cash_flow.FAMILIES.values()) - {
        cash_flow.NON_CASH,
        cash_flow.EQUITY,
        cash_flow.PARTNERS,
    }
    by_sign = {ref for pair in cash_flow.BY_SIGN.values() for ref in pair}
    assert used <= lines
    assert used | by_sign | set(cash_flow.BALANCE_LINES) | {"FA"} == lines
