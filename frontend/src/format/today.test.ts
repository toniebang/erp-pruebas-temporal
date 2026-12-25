import { describe, expect, it } from 'vitest';
import { formatMonth } from './date';
import { isValidIsoDate, nextDay, todayIn } from './today';

describe('todayIn', () => {
  it('da la fecha de la zona pedida, no la del navegador', () => {
    const now = new Date('2026-12-31T23:30:00Z');
    expect(todayIn('Africa/Malabo', now)).toBe('2027-01-01');
    expect(todayIn('UTC', now)).toBe('2026-12-31');
    expect(todayIn('America/New_York', now)).toBe('2026-12-31');
  });
});

describe('nextDay e isValidIsoDate', () => {
  it('pasa de año y de mes, también en bisiestos', () => {
    expect(nextDay('2026-12-31')).toBe('2027-01-01');
    expect(nextDay('2028-02-28')).toBe('2028-02-29');
    expect(nextDay('2026-02-28')).toBe('2026-03-01');
  });

  it('rechaza fechas que no existen', () => {
    expect(isValidIsoDate('2026-02-30')).toBe(false);
    expect(isValidIsoDate('2026-13-01')).toBe(false);
    expect(isValidIsoDate('26-01-01')).toBe(false);
    expect(isValidIsoDate('2028-02-29')).toBe(true);
  });
});

describe('formatMonth', () => {
  it('nombra el mes en el idioma de la interfaz', () => {
    expect(formatMonth('2026-01-15', 'es-GQ')).toBe('enero de 2026');
    expect(formatMonth('2026-01-15', 'fr-GQ')).toBe('janvier 2026');
  });
});
