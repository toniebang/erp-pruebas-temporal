import { describe, expect, it } from 'vitest';
import { isZeroAmount } from './decimalText';

describe('isZeroAmount (texto decimal, sin number)', () => {
  it.each(['0', '0.00', '-0', '+0.0', '000', ' 0 '])('«%s» es cero', (value) => {
    expect(isZeroAmount(value)).toBe(true);
  });

  it.each(['1', '0.01', '-5000', '10', '100000000000000000000001'])('«%s» no es cero', (value) => {
    expect(isZeroAmount(value)).toBe(false);
  });
});
