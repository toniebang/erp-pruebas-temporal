/**
 * Fechas de la API en formato ISO "AAAA-MM-DD" (fechas contables, sin hora).
 * Se formatean en UTC para que la zona horaria del navegador no cambie el día.
 */
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

export function formatDate(isoDate: string, locale: string): string {
  const match = ISO_DATE.exec(isoDate);
  if (!match) throw new Error(`Fecha no válida: «${isoDate}»`);
  const [, year, month, day] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
  return new Intl.DateTimeFormat(locale, {
    timeZone: 'UTC',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).format(date);
}

/** Mes y año de una fecha ISO («enero de 2026», «janvier 2026»). */
export function formatMonth(isoDate: string, locale: string): string {
  const match = ISO_DATE.exec(isoDate);
  if (!match) throw new Error(`Fecha no válida: «${isoDate}»`);
  const [, year, month] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, 1));
  return new Intl.DateTimeFormat(locale, {
    timeZone: 'UTC',
    month: 'long',
    year: 'numeric',
  }).format(date);
}

/**
 * Fecha y hora de un instante ISO 8601 del servidor («2026-12-10T09:15:00+00:00»), en la
 * zona horaria indicada (la del negocio, Africa/Malabo), no en la del navegador.
 */
export function formatDateTime(isoInstant: string, locale: string, timeZone: string): string {
  const date = new Date(isoInstant);
  if (Number.isNaN(date.getTime())) throw new Error(`Instante no válido: «${isoInstant}»`);
  return new Intl.DateTimeFormat(locale, {
    timeZone,
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

/** Solo el día de un instante, en la zona horaria indicada. */
export function formatInstantDate(isoInstant: string, locale: string, timeZone: string): string {
  const date = new Date(isoInstant);
  if (Number.isNaN(date.getTime())) throw new Error(`Instante no válido: «${isoInstant}»`);
  return new Intl.DateTimeFormat(locale, {
    timeZone,
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).format(date);
}
