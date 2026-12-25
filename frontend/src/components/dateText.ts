import { formatDate } from '../format/date';
import { isValidIsoDate } from '../format/today';

/**
 * Conversión entre la fecha que se escribe en un `DateField` («17/12/2026») y la fecha
 * ISO sin hora que manejan los formularios y la API («2026-12-17»). Sin zonas horarias:
 * se trabaja con año, mes y día; nunca con `new Date('AAAA-MM-DD')`, que es UTC y puede
 * mover el día.
 */

export type DatePart = 'day' | 'month' | 'year';

export interface DatePattern {
  /** Orden de las partes en el idioma (es, fr y en-GB: día, mes, año). */
  order: readonly DatePart[];
  /** Separador que usa el idioma («/»). */
  separator: string;
}

const SAMPLE = new Date(Date.UTC(2026, 11, 17));
const patterns = new Map<string, DatePattern>();

/** Orden y separador de la fecha corta del idioma, sacados de `Intl` (como `formatDate`). */
export function datePattern(locale: string): DatePattern {
  const cached = patterns.get(locale);
  if (cached) return cached;
  const parts = new Intl.DateTimeFormat(locale, {
    timeZone: 'UTC',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).formatToParts(SAMPLE);
  const order = parts
    .map((part) => part.type)
    .filter((type): type is DatePart => type === 'day' || type === 'month' || type === 'year');
  const separator = parts.find((part) => part.type === 'literal')?.value ?? '/';
  const pattern: DatePattern =
    order.length === 3 ? { order, separator } : { order: ['day', 'month', 'year'], separator: '/' };
  patterns.set(locale, pattern);
  return pattern;
}

/** Texto que se ve en el campo para un valor: la fecha en el formato del idioma. */
export function isoToText(iso: string, locale: string): string {
  return isValidIsoDate(iso) ? formatDate(iso, locale) : '';
}

export type ParsedDate = { kind: 'empty' } | { kind: 'valid'; iso: string } | { kind: 'invalid' };

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const PART_LENGTHS: Record<DatePart, number> = { day: 2, month: 2, year: 4 };

/**
 * Lee lo escrito en el orden del idioma. Acepta cualquier separador («17/12/2026»,
 * «17.12.2026», «17-12-26»), día y mes de una cifra («1/3/2026»), año de dos cifras
 * (2000 + AA), las cifras seguidas («17122026», «171226») y la fecha ISO pegada
 * («2026-12-17»). Una fecha que no existe en el calendario (31/02) es inválida.
 */
export function parseDateText(text: string, locale: string): ParsedDate {
  const trimmed = text.trim();
  if (trimmed === '') return { kind: 'empty' };
  if (ISO_DATE.test(trimmed)) {
    return isValidIsoDate(trimmed) ? { kind: 'valid', iso: trimmed } : { kind: 'invalid' };
  }
  const { order } = datePattern(locale);
  let pieces = trimmed.split(/[^0-9]+/).filter((piece) => piece !== '');
  // Algo que no sean cifras y separadores («12/ab/2026») no es una fecha.
  if (/[^0-9\s./-]/.test(trimmed)) return { kind: 'invalid' };
  if (pieces.length === 1) {
    const digits = pieces[0] ?? '';
    const yearLength = digits.length === 8 ? 4 : digits.length === 6 ? 2 : 0;
    if (yearLength === 0) return { kind: 'invalid' };
    pieces = [];
    let at = 0;
    for (const part of order) {
      const length = part === 'year' ? yearLength : PART_LENGTHS[part];
      pieces.push(digits.slice(at, at + length));
      at += length;
    }
  }
  if (pieces.length !== 3) return { kind: 'invalid' };
  // Año delante («2026/12/17») aunque el idioma lo ponga detrás.
  const partOrder: readonly DatePart[] =
    (pieces[0]?.length ?? 0) === 4 ? ['year', 'month', 'day'] : order;
  const value: Record<DatePart, string> = { day: '', month: '', year: '' };
  partOrder.forEach((part, index) => {
    value[part] = pieces[index] ?? '';
  });
  if (value.day.length > 2 || value.month.length > 2) return { kind: 'invalid' };
  let year = value.year;
  if (year.length === 2) year = `20${year}`;
  if (year.length !== 4) return { kind: 'invalid' };
  const iso = `${year}-${value.month.padStart(2, '0')}-${value.day.padStart(2, '0')}`;
  return isValidIsoDate(iso) ? { kind: 'valid', iso } : { kind: 'invalid' };
}

/** Fecha ISO a `Date` a medianoche local (para el calendario), sin desfase de zona. */
export function isoToLocalDate(iso: string): Date | undefined {
  if (!isValidIsoDate(iso)) return undefined;
  const [year, month, day] = iso.split('-').map(Number) as [number, number, number];
  const date = new Date(year, month - 1, day);
  // Años 0-99: el constructor los toma como 19xx.
  date.setFullYear(year);
  return date;
}

/** `Date` local (la del calendario) a fecha ISO, leyendo año, mes y día locales. */
export function localDateToIso(date: Date): string {
  const year = String(date.getFullYear()).padStart(4, '0');
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}
