import { apiConfig } from '../api/config';
import type { FiscalYear } from '../api/contract';
import { nextDay, todayIn } from '../format/today';

/** Hoy según el backend (Africa/Malabo), no según la zona del navegador. */
export function businessToday(now: Date = new Date()): string {
  return todayIn(apiConfig.businessTimeZone, now);
}

/** Ejercicio que contiene la fecha (ISO; la comparación de texto ISO ordena bien). */
export function fiscalYearContaining(
  years: readonly FiscalYear[],
  isoDate: string,
): FiscalYear | null {
  return years.find((year) => year.startDate <= isoDate && isoDate <= year.endDate) ?? null;
}

export function lastFiscalYear(years: readonly FiscalYear[]): FiscalYear | null {
  return years.reduce<FiscalYear | null>(
    (last, year) => (last === null || year.endDate > last.endDate ? year : last),
    null,
  );
}

export interface NextFiscalYear {
  startDate: string;
  endDate: string;
}

/** El siguiente ejercicio tras el último: empieza el día después y acaba el 31-dic. */
export function nextFiscalYear(last: FiscalYear): NextFiscalYear {
  const startDate = nextDay(last.endDate);
  return { startDate, endDate: `${startDate.slice(0, 4)}-12-31` };
}

/** Fechas de fin admitidas para el primer ejercicio (regla del backend, POR VERIFICAR). */
export function firstYearEndOptions(startDate: string): string[] {
  const year = Number(startDate.slice(0, 4));
  const month = Number(startDate.slice(5, 7));
  const options = [`${String(year).padStart(4, '0')}-12-31`];
  if (month >= 7) options.push(`${String(year + 1).padStart(4, '0')}-12-31`);
  return options;
}
