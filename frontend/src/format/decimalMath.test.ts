import { describe, expect, it } from 'vitest';
import { absDecimal, compareDecimals, scaleOf, subtractDecimals, sumDecimals } from './decimalMath';

describe('aritmética decimal exacta (BigInt sobre texto)', () => {
  it('suma con la escala mayor de los sumandos, sin errores de coma flotante', () => {
    expect(sumDecimals(['0.1', '0.2'])).toBe('0.3');
    expect(sumDecimals(['1837500.00', '0.00', '500'])).toBe('1838000.00');
    expect(sumDecimals([])).toBe('0');
    // Más allá de Number.MAX_SAFE_INTEGER: 18 cifras enteras.
    expect(sumDecimals(['999999999999999999', '1'])).toBe('1000000000000000000');
  });

  it('resta, compara y valor absoluto', () => {
    expect(subtractDecimals('1000', '1000.50')).toBe('-0.50');
    expect(subtractDecimals('10.5', '10.50')).toBe('0.00');
    expect(compareDecimals('10.5', '10.50')).toBe(0);
    expect(compareDecimals('9.99', '10')).toBe(-1);
    expect(compareDecimals('-1', '-2')).toBe(1);
    expect(absDecimal('-0.50')).toBe('0.50');
    expect(absDecimal('12')).toBe('12');
  });

  it('escala y texto no válido', () => {
    expect(scaleOf('655.95700000')).toBe(8);
    expect(scaleOf('1000')).toBe(0);
    expect(() => sumDecimals(['1e3'])).toThrow();
    expect(() => sumDecimals(['1,5'])).toThrow();
  });
});
