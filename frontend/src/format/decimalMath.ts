/**
 * Aritmética exacta sobre importes en texto decimal («1837500», «12.50»), con BigInt:
 * cada importe se pasa a un entero de unidades de la escala común (céntimos, por
 * ejemplo), se suma como entero y se vuelve a escribir como texto. Nunca pasa por
 * `number` (regla 1): sirve para totales en vivo de un formulario (Debe, Haber y la
 * diferencia) y para comprobar que un asiento cuadra. Los totales de los informes los
 * sigue calculando el servidor.
 */
const DECIMAL = /^([+-]?)(\d+)(?:\.(\d+))?$/;

interface Parsed {
  negative: boolean;
  integer: string;
  fraction: string;
}

function parse(value: string): Parsed {
  const match = DECIMAL.exec(value.trim());
  if (!match) throw new Error(`Importe no válido: «${value}»`);
  const [, sign = '', integer = '0', fraction = ''] = match;
  return { negative: sign === '-', integer, fraction };
}

/** Número de decimales escritos en el texto («12.50» → 2). */
export function scaleOf(value: string): number {
  return parse(value).fraction.length;
}

function toUnits(value: string, scale: number): bigint {
  const { negative, integer, fraction } = parse(value);
  const units = BigInt(integer + fraction.padEnd(scale, '0'));
  return negative ? -units : units;
}

function fromUnits(units: bigint, scale: number): string {
  const negative = units < 0n;
  const digits = (negative ? -units : units).toString().padStart(scale + 1, '0');
  const integer = digits.slice(0, digits.length - scale);
  const text = scale > 0 ? `${integer}.${digits.slice(-scale)}` : integer;
  return negative ? `-${text}` : text;
}

/** Suma exacta. El resultado lleva la mayor escala de los sumandos («0» si no hay). */
export function sumDecimals(values: readonly string[]): string {
  const scale = values.reduce((max, value) => Math.max(max, scaleOf(value)), 0);
  const total = values.reduce((sum, value) => sum + toUnits(value, scale), 0n);
  return fromUnits(total, scale);
}

/** `a − b`, exacto. */
export function subtractDecimals(a: string, b: string): string {
  const scale = Math.max(scaleOf(a), scaleOf(b));
  return fromUnits(toUnits(a, scale) - toUnits(b, scale), scale);
}

/** −1, 0 o 1 según `a` sea menor, igual o mayor que `b` («1.0» = «1»). */
export function compareDecimals(a: string, b: string): -1 | 0 | 1 {
  const scale = Math.max(scaleOf(a), scaleOf(b));
  const diff = toUnits(a, scale) - toUnits(b, scale);
  return diff < 0n ? -1 : diff > 0n ? 1 : 0;
}

/** Valor absoluto («-5000» → «5000»). */
export function absDecimal(value: string): string {
  const { integer, fraction } = parse(value);
  return fraction === '' ? integer : `${integer}.${fraction}`;
}

/**
 * Importe de una línea de factura, como `services.line_amount` del backend: cantidad ×
 * precio × (100 − descuento) / 100, exacto, y redondeado una sola vez al final a
 * `decimals` cifras con la mitad hacia arriba (importes no negativos). Solo para el
 * aviso en vivo del formulario: el importe que cuenta lo calcula el servidor.
 */
export function lineAmount(
  quantity: string,
  unitPrice: string,
  discountPercent: string,
  decimals: number,
): string {
  const remaining = subtractDecimals('100', discountPercent);
  const scale = scaleOf(quantity) + scaleOf(unitPrice) + scaleOf(remaining) + 2;
  const product =
    toUnits(quantity, scaleOf(quantity)) *
    toUnits(unitPrice, scaleOf(unitPrice)) *
    toUnits(remaining, scaleOf(remaining));
  if (product < 0n) throw new Error('Importe de línea negativo');
  if (scale <= decimals) return fromUnits(product * 10n ** BigInt(decimals - scale), decimals);
  const divisor = 10n ** BigInt(scale - decimals);
  return fromUnits((product + divisor / 2n) / divisor, decimals);
}

/**
 * Impuesto de un mes por tramos anuales, como `income_tax.monthly_tax` del backend: el mes
 * se proyecta a doce, cada tipo grava solo la parte que cae en su tramo y la cuota se
 * divide entre doce. Exacto, y redondeado una sola vez al franco con la mitad hacia
 * arriba. Solo para el aviso en vivo: el importe que cuenta lo calcula el servidor.
 */
export function monthlyBracketTax(
  base: string,
  brackets: readonly { from: string; rate: string }[],
): string {
  const scale = Math.max(scaleOf(base), ...brackets.map((b) => scaleOf(b.from)));
  const rateScale = Math.max(0, ...brackets.map((b) => scaleOf(b.rate)));
  const annual = toUnits(base, scale) * 12n;
  let total = 0n;
  brackets.forEach(({ from, rate }, index) => {
    const start = toUnits(from, scale);
    const next = brackets[index + 1];
    const end = next ? toUnits(next.from, scale) : annual;
    const top = annual < end ? annual : end;
    if (top > start) total += (top - start) * toUnits(rate, rateScale);
  });
  const divisor = 1200n * 10n ** BigInt(scale + rateScale);
  return fromUnits((total + divisor / 2n) / divisor, 0);
}
