"""Datos comunes de las pruebas de informes (función 3).

Plan con jerarquía de 4 niveles (6 -> 60 -> 601 -> 6011) y asientos alrededor del
periodo de referencia ``PERIOD`` (2026-01-01 .. 2026-03-31):

=====  ==========  =======  ======================================  ===================
Asto.  Fecha       Diario   Líneas                                  Nota
=====  ==========  =======  ======================================  ===================
E2     2026-01-01  VEN      521 D 5000 / 701 C 5000                 justo en date_from
E3     2026-01-20  OD       6012 D 300 / 521 C 300
E4     2026-02-10  BAN      571 D 2000 / 521 C 2000                 diario desactivado
E6     2026-03-31  OD       6011 D 700 / 571 C 700                  justo en date_to
E8     2026-03-05  OD       6013 D 400 / 571 C 400
E9     2026-03-06  OD       reversión de E8                         6013 desactivada
E1     2025-12-15  OD       6011 D 1000 / 571 C 1000                saldo inicial
E5     2026-02-28  OD       reversión de E3
E7     2026-04-01  OD       6011 D 50 / 571 C 50                    después de date_to
=====  ==========  =======  ======================================  ===================

Se contabilizan en ese orden: el número de registro (1..9) no sigue el orden de fechas.

E5 y E9 son storno (migración 0021): mismas cuentas y columnas que el original, en
negativo, así que restan en su columna y los movimientos del periodo son netos. Los
saldos son los mismos que con la antigua reversión de columnas intercambiadas.
"""

import datetime
from decimal import Decimal

from apps.accounting import services
from apps.core.tenancy import company_context

from .helpers import line, od_journal, post, reverse_entry

D = Decimal
DATE_FROM = datetime.date(2026, 1, 1)
DATE_TO = datetime.date(2026, 3, 31)

CHART = [
    ("5", "Cuentas financieras"),
    ("52", "Bancos"),
    ("521", "Bancos locales"),
    ("57", "Caja"),
    ("571", "Caja sede"),
    ("6", "Gastos"),
    ("60", "Compras"),
    ("601", "Compras de mercaderías"),
    ("6011", "Mercaderías A"),
    ("6012", "Mercaderías B"),
    ("6013", "Mercaderías C"),
    ("6014", "Mercaderías D"),
    ("7", "Ingresos"),
    ("70", "Ventas"),
    ("701", "Ventas de mercaderías"),
    ("8", "Otras cuentas"),
]

# Esperado para PERIOD: (OD, OC, PD, PC, CD, CC) por cuenta con movimientos (netos del
# storno; antes de la 0021, 6012 y 6013 mostraban la reversión en la columna contraria).
EXPECTED_LEAVES = {
    "521": ("0", "0", "5000", "2000", "3000", "0"),
    "571": ("0", "1000", "2000", "700", "300", "0"),
    "6011": ("1000", "0", "700", "0", "1700", "0"),
    "6012": ("0", "0", "0", "0", "0", "0"),
    "6013": ("0", "0", "0", "0", "0", "0"),
    "701": ("0", "0", "0", "5000", "0", "5000"),
}
EXPECTED_TOTALS = ("1000", "1000", "7700", "7700", "5000", "5000")


def make_chart(user, codes=CHART):
    return {code: services.create_account(code=code, name=name, user=user) for code, name in codes}


def build_books(company, user):
    """Crea el plan y los asientos de la tabla del módulo en ``company``."""
    with company_context(company):
        acc = make_chart(user)
        od = od_journal()
        ven = services.create_journal(code="VEN", name="Ventas", user=user)
        ban = services.create_journal(code="BAN", name="Banco", user=user)

        def simple(debit, credit, amount, date, journal=od):
            return post(
                user,
                [line(acc[debit], debit=amount), line(acc[credit], credit=amount)],
                date=date,
                journal=journal,
            )

        e = {}
        e["E2"] = simple("521", "701", "5000", DATE_FROM, ven)
        e["E3"] = simple("6012", "521", "300", datetime.date(2026, 1, 20))
        e["E4"] = simple("571", "521", "2000", datetime.date(2026, 2, 10), ban)
        e["E6"] = simple("6011", "571", "700", DATE_TO)
        e["E8"] = simple("6013", "571", "400", datetime.date(2026, 3, 5))
        e["E9"] = reverse_entry(e["E8"], date=datetime.date(2026, 3, 6), user=user)
        e["E1"] = simple("6011", "571", "1000", datetime.date(2025, 12, 15))
        e["E5"] = reverse_entry(e["E3"], date=datetime.date(2026, 2, 28), user=user)
        e["E7"] = simple("6011", "571", "50", datetime.date(2026, 4, 1))
        services.set_journal_active(ban, is_active=False, user=user)
        services.set_account_active(acc["6013"], is_active=False, user=user)
    return {"accounts": acc, "entries": e, "journals": {"OD": od, "VEN": ven, "BAN": ban}}
