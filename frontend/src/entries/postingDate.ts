import type { FiscalYear } from '../api/contract';
import { entryCreateBody, type EntryInput } from '../api/entryContract';

/** La fecha propuesta nunca salta un bloqueo administrativo ni cambia de ejercicio. */
export function postingDate(
  input: EntryInput,
  years: readonly FiscalYear[],
  today: string,
  pending: ReadonlyMap<string, string>,
): string {
  const date = input.date;
  // Si se perdió la respuesta, repetir exactamente el envío original aunque
  // entretanto se haya cerrado otro periodo. La clave evita un segundo asiento.
  if (pending.size) {
    const body = JSON.stringify(entryCreateBody(input));
    if (pending.has(body)) return date;
    for (const saved of pending.keys()) {
      const previous = JSON.parse(saved) as { date: string; operation_date?: string };
      if (
        previous.operation_date === date &&
        saved ===
          JSON.stringify(entryCreateBody({ ...input, date: previous.date, operationDate: date }))
      )
        return previous.date;
    }
  }
  return firstOpenDate(date, years, today) ?? date;
}

/** undefined si no hay cierre, null si el cierre no admite traslado automático. */
export function firstOpenDate(
  date: string,
  years: readonly FiscalYear[],
  today: string,
): string | null | undefined {
  const periods = years.find((y) => y.startDate <= date && date <= y.endDate)?.periods;
  if (!periods?.some((p) => p.startDate <= date && date <= p.endDate && p.status === 'closed'))
    return undefined;
  const next = periods
    .filter((p) => p.startDate > date && p.status !== 'closed')
    .sort((a, b) => a.startDate.localeCompare(b.startDate))[0];
  return next?.status === 'open' && next.startDate <= today ? next.startDate : null;
}
