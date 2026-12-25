/**
 * «Hoy» como fecha ISO (AAAA-MM-DD) en una zona horaria concreta, no en la del
 * navegador: el backend calcula hoy en Africa/Malabo (apiConfig.businessTimeZone) y un
 * navegador con otra zona (o mal configurado) cambiaría de día antes o después.
 * Depende del reloj del equipo; si está mal, el ejercicio mostrado puede no coincidir
 * con el del servidor (solo es informativo: el servidor decide).
 */
export function todayIn(timeZone: string, now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(now);
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((item) => item.type === type)?.value ?? '';
  return `${part('year')}-${part('month')}-${part('day')}`;
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Día siguiente a una fecha ISO (sin zona horaria: aritmética de calendario en UTC). */
export function nextDay(isoDate: string): string {
  const match = ISO_DATE.exec(isoDate);
  if (!match) throw new Error(`Fecha no válida: «${isoDate}»`);
  const [, year, month, day] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day) + 1));
  return date.toISOString().slice(0, 10);
}

/** true si `isoDate` es una fecha real del calendario (descarta 2026-02-30). */
export function isValidIsoDate(isoDate: string): boolean {
  const match = ISO_DATE.exec(isoDate);
  if (!match) return false;
  const [, year, month, day] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
  return date.toISOString().slice(0, 10) === isoDate;
}
