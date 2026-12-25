import { defined } from '../test/fakeApi';
import { describe, expect, it } from 'vitest';
import { parseFiscalYear } from '../api/contract';
import { fiscalYear } from '../test/fakeAccounting';
import {
  fiscalYearContaining,
  firstYearEndOptions,
  lastFiscalYear,
  nextFiscalYear,
} from './fiscalYears';

const years = [
  parseFiscalYear(fiscalYear(1, '2025-07-01', '2026-12-31')),
  parseFiscalYear(fiscalYear(2, '2027-01-01', '2027-12-31')),
];

describe('ejercicios', () => {
  it('encuentra el ejercicio que contiene una fecha, incluidos los extremos', () => {
    expect(fiscalYearContaining(years, '2025-07-01')?.id).toBe('1');
    expect(fiscalYearContaining(years, '2026-12-31')?.id).toBe('1');
    expect(fiscalYearContaining(years, '2027-01-01')?.id).toBe('2');
    expect(fiscalYearContaining(years, '2025-06-30')).toBeNull();
    expect(fiscalYearContaining([], '2026-01-01')).toBeNull();
  });

  it('propone el siguiente al último', () => {
    const last = lastFiscalYear(years);
    expect(last?.id).toBe('2');
    expect(nextFiscalYear(defined(last))).toEqual({
      startDate: '2028-01-01',
      endDate: '2028-12-31',
    });
    expect(lastFiscalYear([])).toBeNull();
  });

  it('primer ejercicio: largo solo si empieza en julio o después', () => {
    expect(firstYearEndOptions('2026-06-30')).toEqual(['2026-12-31']);
    expect(firstYearEndOptions('2026-07-01')).toEqual(['2026-12-31', '2027-12-31']);
  });
});
