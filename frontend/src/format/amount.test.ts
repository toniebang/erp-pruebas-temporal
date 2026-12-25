import { describe, expect, it } from 'vitest';
import { formatAmount, InvalidDecimalError } from './amount';
import { formatDate } from './date';

const NBSP = String.fromCharCode(0xa0);
/** Normaliza los espacios de agrupación (fino o normal sin corte) para comparar. */
const plain = (text: string) => text.replace(/\s/g, ' ');

describe('formatAmount', () => {
  it('agrupa miles en español y oculta decimales a cero de XAF', () => {
    expect(formatAmount('1837500.00', 'es-GQ', { currency: 'XAF' })).toBe('1.837.500');
  });

  it('agrupa también los importes de cuatro cifras', () => {
    expect(formatAmount('5000', 'es-GQ')).toBe('5.000');
  });

  it('añade el código de moneda sin corte de línea', () => {
    expect(formatAmount('-5000', 'es-GQ', { currency: 'XAF', withCurrencyCode: true })).toBe(
      `-5.000${NBSP}XAF`,
    );
  });

  it('muestra al menos los decimales de la moneda (EUR, 2)', () => {
    expect(formatAmount('12.5', 'es-GQ', { currency: 'EUR' })).toBe('12,50');
  });

  it('nunca oculta decimales significativos (no redondea)', () => {
    expect(formatAmount('10.005', 'es-GQ', { currency: 'EUR' })).toBe('10,005');
    expect(formatAmount('1.50', 'es-GQ', { currency: 'XAF' })).toBe('1,5');
  });

  it('es exacto con importes que no caben en un number', () => {
    const value = '123456789012345678901.23';
    expect(formatAmount(value, 'es-GQ', { currency: 'EUR' })).toBe(
      '123.456.789.012.345.678.901,23',
    );
    // Con float se perderían las últimas cifras.
    expect(String(Number(value))).not.toBe(value);
  });

  it('usa los separadores del francés', () => {
    expect(plain(formatAmount('1837500.25', 'fr-GQ', { currency: 'EUR' }))).toBe('1 837 500,25');
  });

  it('negativos con signo menos y sin "-0"', () => {
    expect(formatAmount('-0.00', 'es-GQ', { currency: 'EUR' })).toBe('0,00');
    expect(formatAmount('-12', 'es-GQ')).toBe('-12');
  });

  it('quita ceros a la izquierda', () => {
    expect(formatAmount('000123', 'es-GQ')).toBe('123');
  });

  it.each(['', 'abc', '1,5', '1e5', '1.2.3', 'NaN', ' 12 34'])('rechaza «%s»', (value) => {
    expect(() => formatAmount(value, 'es-GQ')).toThrow(InvalidDecimalError);
  });
});

describe('formatDate', () => {
  it('formatea fechas ISO sin que la zona horaria cambie el día', () => {
    expect(formatDate('2026-01-01', 'es-GQ')).toBe('01/01/2026');
    expect(formatDate('2026-12-31', 'fr-GQ')).toBe('31/12/2026');
  });

  it('rechaza fechas mal formadas', () => {
    expect(() => formatDate('31/12/2026', 'es-GQ')).toThrow();
  });
});
