import { describe, expect, it } from 'vitest';
import type { Inputs, OvertimeItem, Slip } from '../api/monthly';
import { includedHours, unsetRates } from './reviewHours';

const rates = {
  day_overtime_rate: '2500',
  night_overtime_rate: null,
  social_rate: '4.500',
  fund_rate: null,
  employer_rate: '10.000',
};
const overtime: OvertimeItem[] = [
  { revision: 41, kind: 'day_overtime', date: '2026-02-20', hours: '2.25', incident: 7 },
  { revision: 42, kind: 'day_overtime', date: '2026-03-01', hours: '1.50', incident: 8 },
  { revision: 43, kind: 'night_overtime', date: '2026-03-02', hours: '1.00', incident: 9 },
];

function slip(extra: Partial<Slip>): Slip {
  return { day: '0', night: '0', overtime: null, rates: null, taxScale: null, ...extra } as Slip;
}
const values = (excluded?: number[]) => ({ excluded_overtime: excluded }) as Inputs;

describe('includedHours', () => {
  it('suma con exactitud decimal las horas ofrecidas de cada tipo', () => {
    const row = slip({ overtime });
    expect(includedHours(row, values(), 'day_overtime')).toBe('3.75');
    expect(includedHours(row, values(), 'night_overtime')).toBe('1.00');
  });

  it('descuenta las horas excluidas, que pasan al mes siguiente', () => {
    const row = slip({ overtime });
    expect(includedHours(row, values([41]), 'day_overtime')).toBe('1.50');
    expect(includedHours(row, values([41, 42]), 'day_overtime')).toBe('0');
    expect(includedHours(row, values([41, 42]), 'night_overtime')).toBe('1.00');
  });

  it('en un recibo anterior a D-233 usa las horas guardadas en el recibo', () => {
    const row = slip({ day: '3', night: '1.5' });
    expect(includedHours(row, values([41]), 'day_overtime')).toBe('3');
    expect(includedHours(row, values(), 'night_overtime')).toBe('1.5');
  });

  it('sin horas extra en el periodo devuelve 0', () => {
    expect(includedHours(slip({ overtime: [] }), values(), 'day_overtime')).toBe('0');
  });
});

describe('unsetRates', () => {
  it('avisa de las cotizaciones sin configurar y de las tarifas solo si hay horas', () => {
    expect(unsetRates(slip({ overtime, rates }), values())).toEqual([
      'night_overtime_rate',
      'fund_rate',
    ]);
    expect(unsetRates(slip({ overtime, rates }), values([43]))).toEqual(['fund_rate']);
  });

  it('un recibo anterior a los ajustes de nómina no avisa de nada', () => {
    expect(unsetRates(slip({ day: '3', night: '1' }), values())).toEqual([]);
  });

  it('con todos los ajustes configurados no hay aviso', () => {
    const all = { ...rates, night_overtime_rate: '3000', fund_rate: '0.500' };
    expect(unsetRates(slip({ overtime, rates: all }), values())).toEqual([]);
  });
});
