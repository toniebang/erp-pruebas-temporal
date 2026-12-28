"""Impuesto sobre Sueldos y Salarios: tabla oficial y cálculo mensual (D-311).

Fuente: Ley 1/2024, de 19 de noviembre, Ley General Tributaria (docs/normativa/nominas-ge.md).

- Art. 129: de la renta se restan las cuotas del trabajador al INSESO y al Fondo.
- Art. 130.1: baremo anual por tramos. Su columna «Impuesto» es la cuota acumulada (360.000
  al llegar a 5.000.000), así que cada tipo grava solo la parte que cae en su tramo.

POR VERIFICAR: la ley no dice cómo pasar el baremo anual a un mes. Se proyecta el mes a doce
iguales y se divide la cuota entre doce, sin acumulado ni ajuste anual: con ingresos
irregulares o un año incompleto retiene de más. Tampoco se aplica el art. 127.2 (anticipos).
No cubre a los no residentes (art. 130.3), las remuneraciones excepcionales (art. 131), las
ventajas en especie (art. 128) ni la pensión de expatriados (art. 129.1): en esos casos el
importe se corrige a mano. Más detalle en docs/nominas.md.
"""

import datetime
from decimal import Decimal

MONTHS = 12

# (vigente desde, ley, ((límite inferior anual, tipo en %), …)), de la más antigua a la más
# nueva. La ley rige desde su publicación en el BOE (fecha POR VERIFICAR): se aplica desde el
# primer ejercicio completo. En los meses anteriores el impuesto se escribe a mano.
SCALES = (
    (
        datetime.date(2025, 1, 1),
        "1/2024",
        (("1400000", "10"), ("5000000", "15"), ("12500000", "20"), ("20000000", "25")),
    ),
)


def applicable_scale(month):
    """Tabla vigente en ``month`` lista para guardarse en el recibo, o None si no hay."""
    for since, law, brackets in reversed(SCALES):
        if since <= month:
            return {"law": law, "brackets": [list(bracket) for bracket in brackets]}
    return None


def monthly_tax(base, brackets):
    """Impuesto de un mes, sin redondear, para la base imponible ``base`` de ese mes."""
    annual = Decimal(base) * MONTHS
    starts = [Decimal(start) for start, _ in brackets]
    total = Decimal(0)
    for (_, rate), start, end in zip(brackets, starts, [*starts[1:], annual], strict=True):
        if annual > start:
            total += (min(annual, end) - start) * Decimal(rate)
    return total / (100 * MONTHS)
