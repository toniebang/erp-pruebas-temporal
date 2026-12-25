export type DayPart = 'morning' | 'afternoon' | 'evening';

/** Hora (0–23) en una zona horaria concreta, no en la del navegador. */
export function hourIn(timeZone: string, now: Date = new Date()): number {
  const hour = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    hourCycle: 'h23',
    hour: '2-digit',
  }).format(now);
  return Number(hour);
}

/** Mañana de 5 a 11, tarde de 12 a 19 y noche de 20 a 4. */
export function dayPart(hour: number): DayPart {
  if (hour >= 5 && hour < 12) return 'morning';
  if (hour >= 12 && hour < 20) return 'afternoon';
  return 'evening';
}
