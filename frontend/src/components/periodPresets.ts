import type { ReportPeriod } from '../api/contract';

/** Periodos rápidos de los filtros de informes (adoptados del prototipo, D-161). */
export const PERIOD_PRESETS = ['thisMonth', 'lastMonth', 'thisQuarter', 'fiscalYear'] as const;
export type PeriodPreset = (typeof PERIOD_PRESETS)[number];

const pad = (value: number) => String(value).padStart(2, '0');
const iso = (year: number, month: number, day: number) => `${year}-${pad(month)}-${pad(day)}`;
/** Último día del mes (``month`` de 1 a 12), sin depender de la zona horaria. */
const lastDay = (year: number, month: number) => new Date(Date.UTC(year, month, 0)).getUTCDate();
const fullMonths = (year: number, from: number, to: number): ReportPeriod => ({
  dateFrom: iso(year, from, 1),
  dateTo: iso(year, to, lastDay(year, to)),
});

/**
 * Fechas de un periodo rápido a partir de «hoy» (``YYYY-MM-DD``, en la zona de la
 * empresa). Meses y trimestres son naturales y completos. «Ejercicio completo» usa el
 * ejercicio que contiene hoy; si no se conoce, el año natural (el ejercicio coincide con
 * el año natural según el contador, A9/P17).
 */
export function presetPeriod(
  preset: PeriodPreset,
  today: string,
  fiscalYear: ReportPeriod | null,
): ReportPeriod {
  const year = Number(today.slice(0, 4));
  const month = Number(today.slice(5, 7));
  switch (preset) {
    case 'thisMonth':
      return fullMonths(year, month, month);
    case 'lastMonth':
      return month === 1 ? fullMonths(year - 1, 12, 12) : fullMonths(year, month - 1, month - 1);
    case 'thisQuarter': {
      const first = Math.floor((month - 1) / 3) * 3 + 1;
      return fullMonths(year, first, first + 2);
    }
    case 'fiscalYear':
      return fiscalYear ?? fullMonths(year, 1, 12);
  }
}
