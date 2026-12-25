/**
 * Casos límite del formateo de importes (texto decimal del servidor, sin pasar por number).
 */
import { describe, expect, it } from 'vitest';
import { formatAmount, InvalidDecimalError } from './amount';

const NBSP = String.fromCharCode(0xa0);
const plain = (text: string) => text.replace(/\s/g, ' ');

describe('formatAmount: ceros', () => {
  it.each([
    ['0', 'XAF', '0'],
    ['0.00', 'XAF', '0'],
    ['0.000', 'EUR', '0,00'],
    ['-0', 'XAF', '0'],
    ['-0.00', 'EUR', '0,00'],
    ['+0', 'XAF', '0'],
    ['000', 'XAF', '0'],
    ['-000.000', 'USD', '0,00'],
  ])('«%s» en %s se muestra «%s» (nunca "-0")', (value, currency, expected) => {
    expect(formatAmount(value, 'es-GQ', { currency })).toBe(expected);
  });

  it('el cero negativo con código de moneda tampoco lleva signo', () => {
    expect(formatAmount('-0.00', 'es-GQ', { currency: 'EUR', withCurrencyCode: true })).toBe(
      `0,00${NBSP}EUR`,
    );
  });

  it('un importe negativo muy pequeño sí conserva el signo y sus decimales', () => {
    expect(formatAmount('-0.001', 'es-GQ', { currency: 'EUR' })).toBe('-0,001');
    expect(formatAmount('-0.5', 'es-GQ', { currency: 'XAF' })).toBe('-0,5');
  });
});

describe('formatAmount: ceros a la izquierda y signos', () => {
  it.each([
    ['007.50', 'EUR', '7,50'],
    ['0000001000', 'XAF', '1.000'],
    ['-0001000.10', 'EUR', '-1.000,10'],
    ['+5000', 'XAF', '5.000'],
    ['+0.10', 'EUR', '0,10'],
  ])('«%s» → «%s»', (value, currency, expected) => {
    expect(formatAmount(value, 'es-GQ', { currency })).toBe(expected);
  });
});

describe('formatAmount: espacios', () => {
  it.each(['  5000  ', '\n5000\t', `${NBSP}5000${NBSP}`])(
    'admite espacios alrededor: %j',
    (value) => {
      expect(formatAmount(value, 'es-GQ', { currency: 'XAF' })).toBe('5.000');
    },
  );

  it.each(['5 000', `5${NBSP}000`, '- 5', '5 .00', '5. 00', '+ 5'])(
    'rechaza espacios dentro de la cifra: %j',
    (value) => {
      expect(() => formatAmount(value, 'es-GQ')).toThrow(InvalidDecimalError);
    },
  );
});

describe('formatAmount: formatos que no son decimales', () => {
  it.each([
    '1e5',
    '1E5',
    '1e-5',
    '1.5e3',
    'Infinity',
    '-Infinity',
    '0x10',
    '.5',
    '5.',
    '-',
    '+',
    '--5',
    '+-5',
    '-+5',
    '1_000',
    '1,000.00',
    '١٢٣', // dígitos arábigo-índicos
    '１２３', // dígitos de ancho completo
    '5\u0000',
  ])('rechaza %j', (value) => {
    expect(() => formatAmount(value, 'es-GQ')).toThrow(InvalidDecimalError);
  });
});

describe('formatAmount: decimales largos e importes grandes', () => {
  it('conserva todos los decimales significativos sin redondear', () => {
    expect(formatAmount('0.12345678901234567890', 'es-GQ', { currency: 'EUR' })).toBe(
      '0,1234567890123456789',
    );
    expect(formatAmount('2.675', 'es-GQ', { currency: 'EUR' })).toBe('2,675');
  });

  it('quita los ceros finales sobrantes hasta los decimales de la moneda', () => {
    expect(formatAmount('1.10000000000000000000', 'es-GQ', { currency: 'EUR' })).toBe('1,10');
    expect(formatAmount('1.10000000000000000000', 'es-GQ', { currency: 'XAF' })).toBe('1,1');
  });

  it('agrupa un importe de 40 cifras exactamente', () => {
    const digits = '1234567890'.repeat(4);
    const text = formatAmount(`-${digits}.99`, 'es-GQ', { currency: 'EUR' });
    expect(text.replace(/\./g, '')).toBe(`-${digits},99`);
    expect(text.startsWith('-1.234.567.890')).toBe(true);
  });

  it('un importe de 10 000 cifras no se cuelga ni pierde cifras', () => {
    const digits = '9'.repeat(10_000);
    expect(formatAmount(digits, 'es-GQ').replace(/\./g, '')).toBe(digits);
  });

  it('el francés agrupa y usa coma decimal también con negativos', () => {
    expect(plain(formatAmount('-1234567.5', 'fr-GQ', { currency: 'EUR' }))).toBe('-1 234 567,50');
  });
});

describe('formatAmount: monedas', () => {
  it('XAF y USD toman sus decimales mínimos (0 y 2)', () => {
    expect(formatAmount('10', 'es-GQ', { currency: 'XAF' })).toBe('10');
    expect(formatAmount('10', 'es-GQ', { currency: 'USD' })).toBe('10,00');
  });

  it('sin moneda no añade decimales ni código', () => {
    expect(formatAmount('10', 'es-GQ', { withCurrencyCode: true })).toBe('10');
  });

  it('un código de moneda mal formado lanza (no muestra un importe engañoso)', () => {
    expect(() => formatAmount('10', 'es-GQ', { currency: 'EURO' })).toThrow();
  });
});
