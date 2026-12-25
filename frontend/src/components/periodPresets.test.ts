import { describe, expect, it } from 'vitest';
import { presetPeriod } from './periodPresets';

describe('periodos rápidos', () => {
  it('mes, mes pasado y trimestre naturales y completos', () => {
    expect(presetPeriod('thisMonth', '2026-02-10', null)).toEqual({
      dateFrom: '2026-02-01',
      dateTo: '2026-02-28',
    });
    expect(presetPeriod('thisMonth', '2028-02-10', null).dateTo).toBe('2028-02-29');
    expect(presetPeriod('lastMonth', '2026-03-31', null)).toEqual({
      dateFrom: '2026-02-01',
      dateTo: '2026-02-28',
    });
    expect(presetPeriod('thisQuarter', '2026-05-15', null)).toEqual({
      dateFrom: '2026-04-01',
      dateTo: '2026-06-30',
    });
    expect(presetPeriod('thisQuarter', '2026-12-31', null)).toEqual({
      dateFrom: '2026-10-01',
      dateTo: '2026-12-31',
    });
  });

  it('el mes pasado en enero es diciembre del año anterior', () => {
    expect(presetPeriod('lastMonth', '2027-01-05', null)).toEqual({
      dateFrom: '2026-12-01',
      dateTo: '2026-12-31',
    });
  });

  it('ejercicio completo: el que contiene hoy o, si no se conoce, el año natural', () => {
    const long = { dateFrom: '2025-07-01', dateTo: '2026-12-31' };
    expect(presetPeriod('fiscalYear', '2026-03-01', long)).toEqual(long);
    expect(presetPeriod('fiscalYear', '2026-03-01', null)).toEqual({
      dateFrom: '2026-01-01',
      dateTo: '2026-12-31',
    });
  });
});
