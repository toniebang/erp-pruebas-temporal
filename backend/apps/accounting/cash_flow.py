"""Estado de flujos de tesorería (función 9.4, SYSCOHADA p. 987 a 997).

Método: la tesorería solo cambia si cambia otra cuenta. Cada movimiento de una cuenta que
no es de tesorería va a UNA línea, así que la suma da la variación de la tesorería sin
ajustar nada a mano. Lo que no tenga línea no se reparte: queda como diferencia con el
balance (``Flows.difference``).

- FA, autofinanciación (p. 989): excedente bruto + 654 − 754 + ingresos y gastos
  financieros, HAO, participación e impuesto. Sin amortizaciones, provisiones ni ventas de
  inmovilizado: 82 va a FI y FJ, como el libro hace con la 754 (contarla en FA la sumaría
  dos veces). La fórmula del libro no cita los gastos HAO (83); van en FA porque se pagan.
  Las dos cosas: POR VERIFICAR.
- FB a FE: variación de las líneas del balance, sin las cuentas de inversión y de
  financiación (p. 991-992), que van con su operación (``FAMILIES``).
- Inversión y financiación, asiento a asiento (una corrección cuenta con su original):
  1. Lo que por definición no es dinero (``NON_CASH``: amortizaciones, provisiones, valor
     contable de lo vendido, revalorización, condonaciones, donaciones en especie,
     autoconsumo) y los resultados anteriores (``EQUITY``) se compensan con su
     contrapartida. Lo que sobre es de la explotación: FA (una provisión pagada por banco,
     la corrección de un error de otro año contra la 12).
  2. Si el asiento no toca la tesorería, las demás partidas de signo contrario también se
     compensan: arrendamiento financiero, aportación en especie, deuda convertida en
     capital, intereses sumados al préstamo (p. 993 y 996). Un aumento de capital o de
     deuda se compensa además con la cuenta operativa que lo paga (proveedor, existencias),
     y el inmovilizado a crédito, con su IVA. Una DEVOLUCIÓN de deuda no: la cuota de un
     arrendamiento facturada en la 401 se paga después desde ella.
  3. Si la toca y no se sabe qué parte fue en dinero, no se adivina: cuenta entero y se
     avisa (``mixed_entries``). Es lo que pasa con casi todos los asientos de apertura del
     primer ejercicio, que aún no se distinguen (4b): sus saldos salen como movimientos del
     año y ZA queda a cero.
- Cuentas corrientes de socios y grupo (462, 463, 466): en FD o FE, como en el balance.
  POR VERIFICAR si son financiación.
- Límites: 4816 a 4818 y 485 no dicen de qué bien son (van a FG y a FI); la 4582 sirve para
  subvenciones de inversión y de explotación, y va a FD; la 4726, a FE. POR VERIFICAR.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce

from . import reports
from . import statement_layout as layout
from .models import ZERO, FiscalYear

NON_CASH = "non_cash"
EQUITY = "equity"
PARTNERS = "partners"

# Prefijo -> línea. Manda el más largo; lo que no está aquí es operativo.
FAMILIES = {
    prefix: family
    for family, prefixes in {
        "FF": "21 251 4041 4046 4811 4821",
        "FG": "22 23 24 25 404 481 482",
        "FH": "26 27 4813 4782 4792",
        "FI": "754 82 485 414",
        "FJ": "826",
        "FK": "101 102 103 104 105 109 461 467 4493 4581",
        "FL": "14 4494",
        "FN": "465",
        "FO": "161 162 4713",
        "FP": "16 17 181 182 184 4784 4794",
        # Intereses devengados y diferencias de conversión: con los créditos y deudas.
        "FD": "276 478 479",
        "FE": "166 176 183 4783 4793",
        NON_CASH: "1047 106 15 19 28 29 654 68 69 79 81 834 836 845 846 85 86",
        EQUITY: "11 12 13",
        PARTNERS: "462 463 466",
    }.items()
    for prefix in prefixes.split()
}
# Al compensar, el inmovilizado va primero: es lo que se da de baja o se amortiza.
ASSETS = ("FF", "FG", "FH")
FLOWS = (*ASSETS, "FL", "FK", "FN", "FO", "FP", "FI", "FJ")
ORDER = (*FLOWS, PARTNERS, "FD", "FE")
NEW_FUNDS = ("FK", "FO", "FP")
VAT = ("443", "445")
# Línea de una partida según el signo: (cobro, pago).
BY_SIGN = {"FH": ("FJ", "FH"), "FK": ("FK", "FM"), "FO": ("FO", "FQ"), "FP": ("FP", "FQ")}

TREASURY = ("50", "51", "52", "53", "54", "55", "56", "57", "581", "582")
TREASURY += ("590", "591", "592", "593", "594")

# Líneas del balance de cada variación operativa y signo con que entran.
BALANCE_LINES = {
    "FB": (("BA",), -1),
    "FC": (("BB",), -1),
    "FD": (("BH", "BI", "BJ"), -1),
    "FE": (("DH", "DI", "DJ", "DK", "DM", "DN"), 1),
}


def family(code: str) -> str | None:
    return layout.match(FAMILIES, code)[0]


@dataclass(frozen=True)
class Flows:
    values: dict[str, Decimal]
    difference: Decimal  # tesorería del balance al cierre − ZH
    mixed_entries: set[int]


def _treasury(values: dict) -> Decimal:
    return values["BT"].value - values["DT"].value


def _offset(amounts: dict[str, Decimal], group: tuple[str, ...]) -> dict[str, Decimal]:
    """Compensa entre sí las partidas de signo contrario de ``group``, en su orden.
    Devuelve lo compensado."""
    removed: dict[str, Decimal] = defaultdict(Decimal)
    for index, one in enumerate(group):
        for other in group[index + 1 :]:
            a, b = amounts.get(one, ZERO), amounts.get(other, ZERO)
            if a * b < ZERO:
                size = min(abs(a), abs(b))
                step = size if a > ZERO else -size
                for key, part in ((one, step), (other, -step)):
                    amounts[key] -= part
                    removed[key] += part
    return removed


def _year_lines(ctx, year: FiscalYear, closing_ids: list[int]):
    return (
        reports._lines(ctx)
        .filter(entry__date__gte=year.start_date, entry__date__lte=year.end_date)
        .exclude(entry_id__in=closing_ids)
        .annotate(root=Coalesce("entry__reversal_of_id", "entry_id"))
        .order_by()
    )


def _entries(lines, codes: dict[int, str]):
    """``{asiento original: {partida: importe}}`` (positivo = entra dinero) y, de los que
    tocan la tesorería, cuánto varía: ``{asiento original: importe}``."""
    special = {pk: name for pk, code in codes.items() if (name := family(code))}
    cash = [pk for pk, code in codes.items() if code.startswith(TREASURY)]
    entries: dict[int, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for root, account_id, net in (
        lines.filter(account_id__in=special)
        .values_list("root", "account_id")
        .annotate(net=Sum(F("debit") - F("credit")))
    ):
        entries[root][special[account_id]] -= net
    # Una pasada agrupada, sin cruzar las líneas consigo mismas (``_classify_entries``).
    with_cash = dict(
        lines.values("root")
        .annotate(
            special=Count("pk", filter=Q(account_id__in=special)),
            cash=Count("pk", filter=Q(account_id__in=cash)),
            net=Sum(F("debit") - F("credit"), filter=Q(account_id__in=cash)),
        )
        .filter(special__gt=0, cash__gt=0)
        .values_list("root", "net")
    )
    return entries, with_cash


def _operating(lines, codes: dict[int, str], roots: list[int]):
    """``{asiento original: {cuenta: importe}}`` de las cuentas operativas del balance."""
    wanted = [
        pk
        for pk, code in codes.items()
        if family(code) is None and not code.startswith(TREASURY) and code[0] in "1345"
    ]
    result: dict[int, dict[int, Decimal]] = defaultdict(dict)
    for root, account_id, net in (
        lines.filter(Q(entry_id__in=roots) | Q(entry__reversal_of_id__in=roots))
        .filter(account_id__in=wanted)
        .values_list("root", "account_id")
        .annotate(net=Sum(F("debit") - F("credit")))
    ):
        result[root][account_id] = -net
    return result


def _absorb(amounts, key: str, accounts: dict[int, Decimal], removed: dict[int, Decimal]) -> None:
    """Compensa la partida ``key`` con el saldo NETO de ``accounts``, si es contrario."""
    net = sum(accounts.values(), ZERO)
    if amounts.get(key, ZERO) * net >= ZERO:
        return
    left = min(abs(amounts[key]), abs(net)).copy_sign(net)
    amounts[key] += left
    for account_id, amount in accounts.items():
        if amount * left > ZERO:
            part = min(abs(amount), abs(left)).copy_sign(left)
            accounts[account_id] -= part
            removed[account_id] += part
            left -= part


def _withdraw(result, changes: dict[str, Decimal], amount: Decimal, default: str) -> None:
    """Quita de FB a FE lo compensado de una cuenta: de la línea donde esté su variación
    (``changes``) y, si no la hay, de la que le toca."""
    for target, change in changes.items():
        if change * amount > ZERO:
            part = min(abs(change), abs(amount)).copy_sign(amount)
            result[target] -= part
            amount -= part
    result[next(iter(changes), default)] -= amount


def flows(ctx, accounts, year, closing_ids, start, end) -> Flows:
    """``start`` y ``end``: (columna, valores) del balance al empezar y al cerrar el
    ejercicio (``statements._Column``)."""
    (first, first_values), (last, last_values) = start, end
    result: dict[str, Decimal] = defaultdict(Decimal)
    codes = {pk: account["code"] for pk, account in accounts.items()}

    income = {row.ref for row in layout.INCOME if row.kind == layout.LINE}
    for (ref, account_id), amounts in last.lines.items():
        if ref in income and family(codes[account_id]) is None:
            result["FA"] += amounts.value
    # Variación de cada cuenta operativa por línea; las de socios, juntas.
    changes: dict[int | str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for target, (refs, sign) in BALANCE_LINES.items():
        for column, side in ((last, sign), (first, -sign)):
            for (ref, account_id), amounts in column.lines.items():
                name = family(codes[account_id])
                if ref in refs and name in (None, PARTNERS):
                    result[target] += side * amounts.value
                    changes[name or account_id][target] += side * amounts.value

    mixed = set()
    lines = _year_lines(ctx, year, closing_ids)
    entries, with_cash = _entries(lines, codes)
    removed: dict[int | str, Decimal] = defaultdict(Decimal)
    unclear = []  # asientos en los que importan también las cuentas operativas
    for root, amounts in entries.items():
        for group in (
            (NON_CASH, EQUITY),
            *((one, key) for one in (NON_CASH, EQUITY) for key in ORDER),
        ):
            removed[PARTNERS] += _offset(amounts, group)[PARTNERS]
        if root not in with_cash:
            removed[PARTNERS] += _offset(amounts, ORDER)[PARTNERS]
        else:
            new = any(amounts.get(key, ZERO) > ZERO for key in NEW_FUNDS)
            signs = {amounts[key] > ZERO for key in FLOWS if amounts.get(key)}
            pays_partner = new and amounts.get(PARTNERS, ZERO) < ZERO
            if amounts.get(EQUITY) or len(signs) > 1 or pays_partner:
                mixed.add(root)
        watched = NEW_FUNDS if root in with_cash else (*NEW_FUNDS, *ASSETS, "FI", "FJ")
        if any(amounts.get(key) for key in watched):
            unclear.append(root)
    for root, operating in _operating(lines, codes, unclear).items() if unclear else ():
        amounts = entries[root]
        vat = {pk: amount for pk, amount in operating.items() if codes[pk].startswith(VAT)}
        if root in with_cash:
            new_funds = sum(
                (amounts[key] for key in NEW_FUNDS if amounts.get(key, ZERO) > ZERO), ZERO
            )
            other = sum((n for pk, n in operating.items() if pk not in vat), ZERO)
            # Una ampliación no lleva cuentas operativas; un préstamo, solo si paga una.
            capital = amounts.get("FK", ZERO) > ZERO and other
            if capital or (new_funds > with_cash[root] and other < ZERO):
                mixed.add(root)
            continue
        for key in NEW_FUNDS:
            if amounts.get(key, ZERO) > ZERO:
                _absorb(amounts, key, operating, removed)
        vat = {pk: operating[pk] for pk in vat}
        for key in (*ASSETS, "FI", "FJ"):
            _absorb(amounts, key, vat, removed)
    for key, amount in removed.items():
        if amount:
            code = "" if key == PARTNERS else codes[key]
            default = "FC" if code[:1] == "3" else "FD" if code[:2] == "41" else "FE"
            _withdraw(result, changes[key], amount, default)
    for amounts in entries.values():
        for key, amount in amounts.items():
            if key in (NON_CASH, EQUITY):
                result["FA"] += amount
            elif key != PARTNERS:
                receipt, payment = BY_SIGN.get(key, (key, key))
                result[receipt if amount > ZERO else payment] += amount

    values = {row.ref: result[row.ref] for row in layout.CASH_FLOWS if row.kind == layout.LINE}
    values["ZA"] = _treasury(first_values)
    for row in layout.CASH_FLOWS:
        if row.adds:
            values[row.ref] = sum((values[ref] for ref in row.adds), ZERO)
    return Flows(values, _treasury(last_values) - values["ZH"], mixed)
