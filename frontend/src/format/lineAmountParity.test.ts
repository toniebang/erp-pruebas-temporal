/**
 * `lineAmount` (frontend) frente a `services.line_amount` (backend): cantidad × precio ×
 * (100 − descuento) / 100, exacto y redondeado una sola vez con la mitad hacia arriba a
 * los decimales de la moneda (XAF 0, EUR 2).
 *
 * - Vectores calculados con `decimal` de Python con el mismo código que `line_amount`
 *   (contexto de 60 cifras, ROUND_HALF_UP): extremos de QUANTITY_RE/PRICE_RE/DISCOUNT_RE,
 *   mitades exactas, 0 y 100 % de descuento.
 * - Propiedades con un generador con semilla fija (fast-check no está instalado) contra
 *   una referencia racional independiente (numerador/denominador y resto ≥ mitad).
 */
import { describe, expect, it } from 'vitest';
import { lineAmount } from './decimalMath';

/** [cantidad, precio, descuento, decimales, importe según Python]. */
const PYTHON_VECTORS: readonly (readonly [string, string, string, number, string])[] = [
  ['1', '0.5', '0', 0, '1'],
  ['1', '1.5', '0', 0, '2'],
  ['1', '2.5', '0', 0, '3'],
  ['1', '0.005', '0', 2, '0.01'],
  ['1', '0.015', '0', 2, '0.02'],
  ['3', '333.335', '0', 2, '1000.01'],
  ['1', '1000', '12.5', 0, '875'],
  ['1', '1', '50', 0, '1'],
  ['99999999999999.9999', '9999999999999999.9999', '0', 2, '999999999999999998990000000000.00'],
  ['99999999999999.9999', '9999999999999999.9999', '99.99', 0, '99999999999999999899000000'],
  ['0.0001', '0.0001', '99.99', 2, '0.00'],
  ['7', '0.0715', '33.33', 2, '0.33'],
  ['1', '10', '100', 0, '0'],
  ['1', '10', '100.00', 2, '0.00'],
  ['2.5', '0.0002', '0', 0, '0'],
  ['1', '0.4999', '0', 0, '0'],
  ['4663.78', '0.3764', '99.99', 2, '0.18'],
  ['8', '8668.29', '33.33', 0, '46233'],
  ['640331', '9639619793126123.53', '99.99', 0, '617254738175224381'],
  ['33650', '61550700', '99.99', 0, '207118106'],
  ['91666758', '336178.663', '12.5', 2, '26964357127736.48'],
  ['636821233451.504', '91244474110.4043', '12.5', 0, '50843116230043803306590'],
  ['5464769456440.53', '81048647', '33.33', 0, '295289544146640642655'],
  ['99999999999999.8374', '9999999999999999.8606', '0.01', 0, '999899999999998360223994000000'],
  ['354027368802.720', '9999999999999999', '99.99', 0, '354027368802719964597263'],
  ['3122188790.9', '8685834.9639', '99.99', 0, '2711881656390'],
  ['99514292980.4688', '26285510.71', '0', 2, '2615784013936190463.22'],
  ['6.0', '9999999999999999.776', '6.0', 0, '56399999999999999'],
  ['63113929749902.7', '744357594.069', '33.33', 2, '31321121245015000354453.35'],
  ['6387560280', '599367.013', '0.01', 0, '3828110076088506'],
  ['99999999999999', '768.899', '100', 0, '0'],
  ['7602739102484.74', '2.0', '100', 2, '0.00'],
  ['31223497.2', '82863598.39', '0', 0, '2587291332312090'],
  ['61.066', '8.486', '0', 2, '518.21'],
  ['3040397140263.0', '7578', '0', 2, '23040129528913014.00'],
  ['983611283.2', '27107651', '0.01', 0, '26660725045509298'],
  ['90272286.7', '572043308455255', '99.99', 0, '5163965754568931348'],
  ['870159411660.280', '265899500.787', '0.01', 2, '231351815670261521028.76'],
  ['65757686.47', '791749.8', '50', 0, '26031817555543'],
  ['0.16', '0.9402', '50', 0, '0'],
  ['602100.36', '9999999999999999.773', '6.60', 2, '5623617362399999872343.89'],
  ['99677320322515.1', '1568734542580149.99', '0.01', 2, '156351618776205638493510640226.65'],
  ['382018344', '86348908.6', '33.33', 0, '21992344275288558'],
  ['60168', '8822608840.894', '0', 0, '530838728738910'],
  ['99999999999999.1', '16.0', '33.33', 2, '1066719999999990.40'],
  ['99999999999999', '79.63', '0', 2, '7962999999999920.37'],
  ['1', '5.83', '33.33', 0, '4'],
  ['8.61', '923705453', '29.18', 2, '5632388217.62'],
  ['286835797830', '976238607828.5', '100', 0, '0'],
  ['99999999999999.2550', '5928443451', '1.52', 0, '583833111054475650443323'],
  ['0.7', '348939524611', '99.99', 0, '24425767'],
  ['377560.65', '0.7', '0', 0, '264292'],
  ['0.7', '37658221.6', '50', 0, '13180378'],
  ['4.7983', '34464224.44', '0', 0, '165369688'],
  ['399298.9701', '3484227438189907.808', '12.5', 2, '1217342374205467646454.80'],
  ['8809438547.7', '890284062590765.6', '0', 0, '7842902739390050006695119'],
  ['37', '620491322', '0', 2, '22958178914.00'],
  ['496.7746', '61322860073705.872', '0.01', 0, '30460592920042808'],
  ['2548.402', '110951568473886.2', '99.99', 2, '28274919900198.85'],
  ['8094797925', '53007719.676', '0.01', 2, '429043870564342245.65'],
  ['7', '4.3', '99.99', 0, '0'],
  ['203734334.298', '62.009', '0', 0, '12633362335'],
  ['58', '7703511703', '100', 0, '0'],
  ['99999999999999.35', '23549926642407.4370', '100', 2, '0.00'],
  ['639171061', '11510358.664', '33.33', 2, '4904970676111606.98'],
  ['42790866.64', '1845471978578323.3912', '0.01', 0, '78961448388669652830329'],
  ['1307.7', '9999999999999999', '0.01', 2, '13075692299999998692.43'],
  ['6342327', '8', '50', 0, '25369308'],
  ['123', '12025974363828', '100', 2, '0.00'],
  ['99999999999999.4990', '25', '0', 0, '2499999999999987'],
  ['507113970978', '7069202', '50', 2, '1792445548932809778.00'],
  ['81185572', '9999999999999999', '33.33', 2, '541264208523999945873579.15'],
  ['132559665621', '745717276952', '0', 0, '98852032880559770067192'],
  ['9094588801', '64285942', '100', 2, '0.00'],
  ['1083', '9287678710621808.0438', '0', 0, '10058556043603418111'],
  ['7114785.7882', '9999999999999999', '33.33', 0, '47434276849929395256572'],
];

/** Referencia independiente: fracción exacta y redondeo de la mitad hacia arriba. */
function fraction(value: string): { num: bigint; den: bigint } {
  const [int = '0', frac = ''] = value.split('.');
  return { num: BigInt(int + frac), den: 10n ** BigInt(frac.length) };
}

function reference(q: string, p: string, d: string, decimals: number): string {
  const a = fraction(q);
  const b = fraction(p);
  const c = fraction(d);
  // q × p × (100 − d) / 100, todo como fracción.
  const num = a.num * b.num * (100n * c.den - c.num) * 10n ** BigInt(decimals);
  const den = a.den * b.den * c.den * 100n;
  const quotient = num / den;
  const rest = num % den;
  const units = 2n * rest >= den ? quotient + 1n : quotient;
  const digits = units.toString().padStart(decimals + 1, '0');
  return decimals === 0 ? digits : `${digits.slice(0, -decimals)}.${digits.slice(-decimals)}`;
}

/** Generador con semilla (mulberry32): reproducible. */
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function digits(next: () => number, count: number): string {
  let out = '';
  for (let i = 0; i < count; i += 1) out += String(Math.floor(next() * 10));
  return out;
}

/** Decimal aleatorio con hasta `intMax` enteros y `fracMax` decimales (ceros finales incluidos). */
function decimal(next: () => number, intMax: number, fracMax: number): string {
  const r = next();
  const int =
    r < 0.1 ? '9'.repeat(intMax) : r < 0.2 ? '0' : digits(next, 1 + Math.floor(next() * intMax));
  const fracLen = Math.floor(next() * (fracMax + 1));
  return fracLen === 0 ? int : `${int}.${digits(next, fracLen)}`;
}

function discount(next: () => number): string {
  const r = next();
  if (r < 0.15) return '0';
  if (r < 0.3) return '100';
  if (r < 0.35) return '100.00';
  if (r < 0.4) return '0.00';
  const value = decimal(next, 2, 2);
  return value;
}

describe('lineAmount: paridad con services.line_amount (Python)', () => {
  it.each(PYTHON_VECTORS)(
    'cantidad %s × precio %s con %s %% de descuento a %i decimales = el importe de Python',
    (q, p, d, decimals, expected) => {
      expect(lineAmount(q, p, d, decimals)).toBe(expected);
    },
  );
});

describe('lineAmount: propiedades contra la referencia racional', () => {
  it('cualquier cantidad (14+4), precio (16+4) y descuento (0–100, 2 decimales) en XAF y EUR', () => {
    const next = rng(20261212);
    for (let i = 0; i < 4000; i += 1) {
      const q = decimal(next, 14, 4);
      const p = decimal(next, 16, 4);
      const d = discount(next);
      const decimals = next() < 0.5 ? 0 : 2;
      expect(lineAmount(q, p, d, decimals), `${q} × ${p} − ${d} % (${String(decimals)})`).toBe(
        reference(q, p, d, decimals),
      );
    }
  });

  it('la mitad exacta sube siempre (XAF 0,5 → 1; EUR 0,005 → 0,01), justo por debajo baja', () => {
    for (let n = 0; n < 200; n += 1) {
      expect(lineAmount('1', `${String(n)}.5`, '0', 0)).toBe(String(n + 1));
      expect(lineAmount('1', `${String(n)}.4999`, '0', 0)).toBe(String(n));
      expect(lineAmount('1', `${String(n)}.005`, '0', 2)).toBe(`${String(n)}.01`);
      expect(lineAmount('1', `${String(n)}.0049`, '0', 2)).toBe(`${String(n)}.00`);
    }
    // La mitad que aparece solo tras el descuento: 1 × 1 × 50 % = 0,5 → 1 XAF.
    expect(lineAmount('1', '1', '50', 0)).toBe('1');
    expect(lineAmount('3', '1', '50', 0)).toBe('2');
  });

  it('se redondea una sola vez al final, no por factor (doble redondeo daría otro valor)', () => {
    // 0,45 × 1 = 0,45 → 0 XAF; redondear el precio antes (0,5) y luego subiría a 1.
    expect(lineAmount('1', '0.45', '0', 0)).toBe('0');
    // 3 × 0,1666 = 0,4998 → 0; redondear 0,1666 a 0,17 primero daría 0,51 → 1.
    expect(lineAmount('3', '0.1666', '0', 0)).toBe('0');
    expect(lineAmount('0.3333', '3', '0', 2)).toBe('1.00');
  });

  it('100 % de descuento da 0 con los decimales de la moneda; 0 % deja el producto', () => {
    const next = rng(7);
    for (let i = 0; i < 500; i += 1) {
      const q = decimal(next, 14, 4);
      const p = decimal(next, 16, 4);
      expect(lineAmount(q, p, '100', 0)).toBe('0');
      expect(lineAmount(q, p, '100.00', 2)).toBe('0.00');
      expect(lineAmount(q, p, '0', 2)).toBe(lineAmount(q, p, '0.00', 2));
      expect(lineAmount(q, p, '0', 2)).toBe(reference(q, p, '0', 2));
    }
  });

  it('precio 0 o cantidad 0: importe 0, nunca «-0»', () => {
    expect(lineAmount('5', '0', '0', 0)).toBe('0');
    expect(lineAmount('0', '5', '0', 2)).toBe('0.00');
    expect(lineAmount('0.0000', '0.0000', '99.99', 2)).toBe('0.00');
  });

  it('el máximo de cantidad y precio no pierde ni una cifra (más de 30 dígitos)', () => {
    const q = '99999999999999.9999';
    const p = '9999999999999999.9999';
    expect(lineAmount(q, p, '0', 2)).toBe('999999999999999998990000000000.00');
    expect(lineAmount(q, p, '0', 2)).toBe(reference(q, p, '0', 2));
  });

  it('descuento por encima de 100 (importe negativo): error, no un importe', () => {
    expect(() => lineAmount('1', '100', '100.01', 0)).toThrow();
  });

  it('textos que no son decimales (coma, exponente, vacío): error, nunca NaN ni 0', () => {
    for (const bad of ['1,5', '1e3', '', 'abc', '١']) {
      expect(() => lineAmount(bad, '1', '0', 0)).toThrow();
      expect(() => lineAmount('1', bad, '0', 0)).toThrow();
    }
  });
});
