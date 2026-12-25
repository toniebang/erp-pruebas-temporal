/**
 * Pruebas de ataque de `dateText` (commit 1cfdfae): entradas maliciosas o raras al
 * escribir una fecha y conversión ISO <-> fecha local sin desfase de día en zonas
 * horarias extremas o con cambio de hora a medianoche.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { datePattern, isoToLocalDate, isoToText, localDateToIso, parseDateText } from './dateText';

const LOCALES = ['es-GQ', 'fr-GQ', 'en-GB'] as const;
const invalid = { kind: 'invalid' } as const;

describe('parseDateText: entradas que no son una fecha', () => {
  const cases: [string, string][] = [
    ['texto enorme de cifras', '1'.repeat(100_000)],
    ['texto enorme con separadores', '1/'.repeat(50_000)],
    ['texto enorme de letras', 'a'.repeat(100_000)],
    ['NUL delante', '\u000017/12/2026'],
    ['NUL en medio', '17/12\u0000/2026'],
    ['campana al final', '17/12/2026\u0007'],
    ['escape ANSI', '\u001b[31m17/12/2026'],
    ['espacio de ancho cero', '17/12/​2026'],
    ['espacio de ancho cero al final', '17/12/2026​'],
    ['unión de ancho cero', '17‍/12/2026'],
    ['marca de dirección RTL', '‏17/12/2026'],
    ['anulación bidi', '‮6202/21/71'],
    ['aislamiento bidi', '⁦17/12/2026⁩'],
    ['guion suave', '17/12/20­26'],
    ['cifras arábigo-índicas', '١٧/١٢/٢٠٢٦'],
    ['cifras persas', '۱۷/۱۲/۲۰۲۶'],
    ['cifras devanagari', '१७/१२/२०२६'],
    ['cifras de ancho completo', '１７/１２/２０２６'],
    ['cifras matemáticas', '𝟏𝟕/𝟏𝟐/𝟐𝟎𝟐𝟔'],
    ['superíndices', '¹⁷/¹²/²⁰²⁶'],
    ['una cifra ASCII cambiada por otra de otro alfabeto', '17/12/202٦'],
    ['barra de ancho completo', '17／12／2026'],
    ['31 de febrero', '31/02/2026'],
    ['30 de febrero', '30/02/2024'],
    ['29 de febrero en año no bisiesto', '29/02/2026'],
    ['29 de febrero en año secular no bisiesto', '29/02/2100'],
    ['31 de abril', '31/04/2026'],
    ['día 0', '00/12/2026'],
    ['mes 0', '17/00/2026'],
    ['mes 13', '17/13/2026'],
    ['día de 3 cifras', '017/12/2026'],
    ['año de 1 cifra', '1/1/1'],
    ['año de 3 cifras', '1/1/202'],
    ['año de 5 cifras', '1/1/20266'],
    ['año 0000', '01/01/0000'],
    ['año de 6 cifras ISO extendido', '+020266-12-17'],
    ['ISO con hora', '2026-12-17T10:00'],
    ['ISO con hora y zona', '2026-12-17T00:00:00.000Z'],
    ['ISO con desplazamiento', '2026-12-17+01:00'],
    ['ISO con hora separada por espacio', '2026-12-17 10:00'],
    ['fecha y hora en local', '17/12/2026 10:00'],
    ['ISO imposible', '2026-02-30'],
    ['semana ISO', '2026-W51-4'],
    ['ordinal ISO', '2026-351'],
    ['cuatro piezas', '17/12/2026/5'],
    ['dos piezas', '17/12'],
    ['solo separadores', '//'],
    ['siete cifras seguidas', '1712202'],
    ['negativo con letra', '-1e3'],
    ['notación científica', '1e10'],
    ['nombre del mes', '17 dic 2026'],
    ['inyección', "17/12/2026' OR '1'='1"],
    ['etiqueta HTML', '<b>17/12/2026</b>'],
    ['emoji', '17/12/2026🎉'],
    ['NaN', 'NaN'],
    ['Infinity', 'Infinity'],
    ['undefined', 'undefined'],
  ];

  it.each(cases)('%s → inválida en los tres idiomas', (_name, text) => {
    for (const locale of LOCALES) expect(parseDateText(text, locale)).toEqual(invalid);
  });

  it('un texto enorme se resuelve rápido (sin retroceso catastrófico)', () => {
    const texts = ['1'.repeat(200_000), '1/'.repeat(100_000) + 'x', ' '.repeat(100_000) + 'x'];
    const start = performance.now();
    for (const text of texts) parseDateText(text, 'es-GQ');
    expect(performance.now() - start).toBeLessThan(1_000);
  });
});

describe('parseDateText: entradas raras pero válidas', () => {
  const cases: [string, string, string][] = [
    ['espacios alrededor', '   17/12/2026   ', '2026-12-17'],
    ['tabuladores y saltos alrededor', '\t\n17/12/2026\r\n', '2026-12-17'],
    ['espacios de no separación alrededor', ' 17/12/2026 ', '2026-12-17'],
    ['BOM delante', '﻿17/12/2026', '2026-12-17'],
    ['espacios como separador', '17 12 2026', '2026-12-17'],
    ['separadores mezclados', '17.12-2026', '2026-12-17'],
    ['29 de febrero bisiesto', '29/02/2024', '2024-02-29'],
    ['29 de febrero secular bisiesto', '29/02/2000', '2000-02-29'],
    ['31 de diciembre de 9999', '31/12/9999', '9999-12-31'],
    ['ISO del último día posible', '9999-12-31', '9999-12-31'],
    ['año delante con barras', '2026/12/17', '2026-12-17'],
    ['año corto', '17/12/26', '2026-12-17'],
    ['ocho cifras', '29022024', '2024-02-29'],
    ['seis cifras', '010326', '2026-03-01'],
  ];

  it.each(cases)('%s', (_name, text, iso) => {
    for (const locale of LOCALES)
      expect(parseDateText(text, locale)).toEqual({ kind: 'valid', iso });
  });

  it('solo espacios (también de no separación) es vacío, no inválido', () => {
    for (const text of ['', '   ', '\t', '  ', '﻿'])
      expect(parseDateText(text, 'es-GQ')).toEqual({ kind: 'empty' });
  });

  it('el día va antes que el mes en los tres idiomas (05/03 nunca es 3 de mayo)', () => {
    for (const locale of LOCALES) {
      expect(datePattern(locale).order).toEqual(['day', 'month', 'year']);
      expect(parseDateText('05/03/2026', locale)).toEqual({ kind: 'valid', iso: '2026-03-05' });
    }
  });
});

describe('isoToText con valores que no son una fecha ISO', () => {
  it.each([
    '',
    '2026-02-30',
    '2026-12-17T00:00',
    ' 2026-12-17',
    '17/12/2026',
    '0000-01-01',
    '١٠٢٦-١٢-١٧',
    'x'.repeat(10_000),
  ])('«%s» → vacío, sin excepción', (iso) => {
    expect(isoToText(iso, 'es-GQ')).toBe('');
  });
});

// ------------------------------------------------------------ zonas horarias

afterEach(() => {
  vi.unstubAllEnvs();
});

function* everyDay(fromYear: number, toYear: number) {
  const date = new Date(Date.UTC(fromYear, 0, 1));
  while (date.getUTCFullYear() <= toYear) {
    yield date.toISOString().slice(0, 10);
    date.setUTCDate(date.getUTCDate() + 1);
  }
}

describe('ISO <-> fecha local sin desfase de día', () => {
  const zones = [
    'Africa/Malabo',
    'Pacific/Kiritimati', // UTC+14
    'Pacific/Pago_Pago', // UTC-11
    'America/Havana', // cambio de hora a medianoche (00:00 no existe ese día)
    'America/Santiago', // cambio de hora a medianoche
    'Asia/Beirut', // cambio de hora a medianoche
    'Australia/Lord_Howe', // cambio de 30 minutos
    'Asia/Kathmandu', // +05:45
    'America/St_Johns', // -03:30 con horario de verano
  ];

  it.each(zones)('en %s, cada día de 2024 a 2028 vuelve igual', (zone) => {
    vi.stubEnv('TZ', zone);
    // La zona surte efecto (si no, la prueba no probaría nada).
    if (zone === 'Pacific/Kiritimati') expect(new Date(2026, 0, 1).getTimezoneOffset()).toBe(-840);
    for (const iso of everyDay(2024, 2028)) {
      const date = isoToLocalDate(iso);
      expect(date, iso).toBeDefined();
      const [year, month, day] = iso.split('-').map(Number) as [number, number, number];
      expect(date?.getFullYear(), iso).toBe(year);
      expect(date?.getMonth(), iso).toBe(month - 1);
      expect(date?.getDate(), iso).toBe(day);
      expect(localDateToIso(date as Date), iso).toBe(iso);
    }
  });

  it.each(zones)('en %s, años extremos (0100, 1000, 9999) vuelven igual', (zone) => {
    vi.stubEnv('TZ', zone);
    for (const iso of ['0100-03-01', '1000-01-01', '1900-02-28', '9999-12-31']) {
      const date = isoToLocalDate(iso);
      expect(localDateToIso(date as Date), iso).toBe(iso);
    }
  });

  it('isoToLocalDate rechaza lo que no es una fecha real', () => {
    for (const iso of ['', '2026-02-29', '2026-13-01', '2026-12-17T00:00', '17/12/2026'])
      expect(isoToLocalDate(iso)).toBeUndefined();
  });

  it('isoToText no depende de la zona del navegador', () => {
    for (const zone of ['Pacific/Kiritimati', 'Pacific/Pago_Pago', 'America/Havana']) {
      vi.stubEnv('TZ', zone);
      expect(isoToText('2026-03-08', 'es-GQ')).toBe('08/03/2026');
      expect(isoToText('2026-01-01', 'fr-GQ')).toBe('01/01/2026');
      expect(isoToText('2026-12-31', 'en-GB')).toBe('31/12/2026');
    }
  });
});
