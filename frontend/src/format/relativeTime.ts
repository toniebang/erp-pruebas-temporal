/**
 * Tiempo transcurrido en texto («hace 3 días», « il y a 3 jours », «3 days ago»), con
 * Intl.RelativeTimeFormat en el idioma de la interfaz.
 *
 * Se mide entre dos instantes del SERVIDOR (`from` y `now`): el reloj del navegador no
 * interviene, así un equipo con la hora mal puesta no cambia lo que se muestra.
 */
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function instantMs(iso: string): number {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) throw new Error(`Instante no válido: «${iso}»`);
  return ms;
}

/**
 * Unidad más grande que cabe, redondeando hacia abajo (como mínimo «hace 1 minuto»: nunca
 * «ahora», que se confundiría con «en línea»). Un `from` posterior a `now` cuenta como 0.
 */
export function formatTimeAgo(fromIso: string, nowIso: string, locale: string): string {
  const elapsed = Math.max(0, instantMs(nowIso) - instantMs(fromIso));
  const format = new Intl.RelativeTimeFormat(locale, { numeric: 'always' });
  if (elapsed < HOUR) return format.format(-Math.max(1, Math.floor(elapsed / MINUTE)), 'minute');
  if (elapsed < DAY) return format.format(-Math.floor(elapsed / HOUR), 'hour');
  const days = Math.floor(elapsed / DAY);
  if (days < 30) return format.format(-days, 'day');
  if (days < 365) return format.format(-Math.floor(days / 30), 'month');
  return format.format(-Math.floor(days / 365), 'year');
}
