import type { FiscalYear } from '../api/contract';

/**
 * Borrador de venta con fecha de emisión en un periodo cerrado (4a-bis, provisional,
 * POR VERIFICAR con asesor). No se emite con esa fecha ni se traslada en silencio: se
 * propone emitir con la fecha de hoy, dentro del mismo ejercicio.
 *
 * - `undefined`: la fecha no pertenece a un periodo cerrado (emisión ordinaria).
 * - `null`: periodo cerrado, pero hoy no hay un periodo abierto del mismo ejercicio.
 * - En otro caso, la fecha propuesta (hoy).
 */
export function closedIssueProposal(
  date: string | null,
  years: readonly FiscalYear[],
  today: string,
): string | null | undefined {
  if (date === null || date > today) return undefined;
  const year = years.find((y) => y.startDate <= date && date <= y.endDate);
  if (!year?.periods.some((p) => p.startDate <= date && date <= p.endDate && p.status === 'closed'))
    return undefined;
  const current = year.periods.find((p) => p.startDate <= today && today <= p.endDate);
  return current?.status === 'open' ? today : null;
}
