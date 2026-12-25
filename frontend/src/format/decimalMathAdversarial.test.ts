/**
 * Pruebas adversariales de los importes del alta de asientos: lectura de lo escrito
 * (`amountInput`), aritmética exacta (`decimalMath`) y totales del formulario
 * (`entryForm`). Las propiedades se comprueban contra una referencia BigInt escrita
 * aquí, independiente del código probado, con un generador pseudoaleatorio con semilla
 * (resultados reproducibles).
 */
import { describe, expect, it } from 'vitest';
import type { Account } from '../api/contract';
import { MAX_ENTRY_LINES } from '../api/entryContract';
import {
  emptyEntryForm,
  type EntryFormContext,
  type EntryLineValues,
  emptyLine,
  entryTotals,
  formatAmountInput,
  formToEntryInput,
  validateEntryForm,
} from '../entries/entryForm';
import i18n from '../i18n';
import { formatAmount } from './amount';
import { displayAmount, parseAmountInput, readAmount, toStoredAmount } from './amountInput';
import amountInputSource from './amountInput.ts?raw';
import { absDecimal, compareDecimals, subtractDecimals, sumDecimals } from './decimalMath';
import decimalMathSource from './decimalMath.ts?raw';

const es = (text: string, decimals = 0) => parseAmountInput(text, 'es-GQ', decimals);
const fr = (text: string, decimals = 0) => parseAmountInput(text, 'fr-GQ', decimals);

// ------------------------------------------------------------ referencia independiente

/** Generador congruencial con semilla (Park–Miller): reproducible. */
function rng(seed: number) {
  let state = seed;
  return (max: number) => {
    state = (state * 48271) % 2147483647;
    return state % max;
  };
}

function randomDigits(next: (max: number) => number, length: number): string {
  let out = '';
  for (let i = 0; i < length; i += 1) out += String(next(10));
  return out;
}

/** Decimal aleatorio de texto: signo opcional, hasta 22 cifras enteras y 0..8 decimales. */
function randomDecimal(next: (max: number) => number): string {
  const sign = next(4) === 0 ? '-' : '';
  const integer = randomDigits(next, 1 + next(22));
  const scale = next(9);
  return scale === 0 ? `${sign}${integer}` : `${sign}${integer}.${randomDigits(next, scale)}`;
}

/** Referencia: racional exacto num/10^scale con BigInt, escrita sin decimalMath. */
function ref(value: string): { units: bigint; scale: number } {
  const negative = value.startsWith('-');
  const body = negative ? value.slice(1) : value;
  const [int = '0', frac = ''] = body.split('.');
  const units = BigInt(int + frac);
  return { units: negative ? -units : units, scale: frac.length };
}

function refEqual(a: string, b: string): boolean {
  const x = ref(a);
  const y = ref(b);
  const scale = Math.max(x.scale, y.scale);
  return x.units * 10n ** BigInt(scale - x.scale) === y.units * 10n ** BigInt(scale - y.scale);
}

function refSum(values: readonly string[]): { units: bigint; scale: number } {
  const scale = values.reduce((max, v) => Math.max(max, ref(v).scale), 0);
  const units = values.reduce((sum, v) => {
    const r = ref(v);
    return sum + r.units * 10n ** BigInt(scale - r.scale);
  }, 0n);
  return { units, scale };
}

function refText({ units, scale }: { units: bigint; scale: number }): string {
  const negative = units < 0n;
  const digits = (negative ? -units : units).toString().padStart(scale + 1, '0');
  const text =
    scale === 0 ? digits : `${digits.slice(0, -scale)}.${digits.slice(digits.length - scale)}`;
  return negative && units !== 0n ? `-${text}` : text;
}

// ------------------------------------------------------------------- decimalMath

describe('decimalMath: propiedades contra una referencia BigInt independiente', () => {
  it('la suma de cualquier lista de decimales (también de más de 18 cifras) es exacta', () => {
    const next = rng(20261210);
    for (let round = 0; round < 400; round += 1) {
      const values = Array.from({ length: next(30) }, () => randomDecimal(next));
      const got = sumDecimals(values);
      expect(got, values.join(' + ')).toBe(refText(refSum(values)));
    }
  });

  it('resta y comparación exactas; a − b + b = a; compare coherente con el signo de a − b', () => {
    const next = rng(7);
    for (let round = 0; round < 400; round += 1) {
      const a = randomDecimal(next);
      const b = randomDecimal(next);
      const diff = subtractDecimals(a, b);
      expect(refEqual(diff, refText(refSum([a, b.startsWith('-') ? b.slice(1) : `-${b}`])))).toBe(
        true,
      );
      expect(refEqual(sumDecimals([diff, b]), a)).toBe(true);
      const sign = compareDecimals(diff, '0');
      expect(compareDecimals(a, b)).toBe(sign);
      expect(compareDecimals(b, a)).toBe(-sign || 0);
    }
  });

  it('el total de 500 líneas de 18 nueves no pierde ni una unidad (number lo redondearía)', () => {
    const nines = '999999999999999999';
    const values = Array.from({ length: MAX_ENTRY_LINES }, () => nines);
    expect(sumDecimals(values)).toBe('499999999999999999500');
    // Con number el resultado ya no es exacto: la prueba tendría sentido.
    expect(String(Number(nines) * MAX_ENTRY_LINES)).not.toBe('499999999999999999500');
    expect(subtractDecimals(sumDecimals(values), sumDecimals([...values.slice(1), '1']))).toBe(
      '999999999999999998',
    );
  });

  it('−0, ceros a la izquierda, signo + y escalas distintas son el mismo valor', () => {
    expect(compareDecimals('-0', '0')).toBe(0);
    expect(compareDecimals('-0.00', '0')).toBe(0);
    expect(sumDecimals(['-0'])).toBe('0');
    expect(sumDecimals(['-0.00'])).toBe('0.00');
    expect(absDecimal('-0')).toBe('0');
    expect(compareDecimals('0007', '7.000')).toBe(0);
    expect(compareDecimals('+5', '5')).toBe(0);
    expect(subtractDecimals('0.01', '0.010')).toBe('0.000');
  });

  it('rechaza lo que no es un decimal: exponentes, hexadecimal, comas, dígitos no ASCII, vacío', () => {
    for (const bad of [
      '1e3',
      '0x10',
      '1,5',
      '١٢٣',
      '１２３',
      '',
      ' ',
      '.5',
      '5.',
      '--1',
      'NaN',
      'Infinity',
    ]) {
      expect(() => sumDecimals([bad]), bad).toThrow();
    }
  });

  it('el código de decimalMath y amountInput nunca convierte importes a number', () => {
    for (const source of [decimalMathSource, amountInputSource]) {
      expect(source).not.toMatch(/parseFloat|parseInt|Number\(|toFixed|\+\s*value|Math\.round/);
    }
  });
});

// ------------------------------------------------------------------- amountInput

describe('importe escrito: entradas raras', () => {
  it('signos, exponentes, hexadecimal, infinitos y texto: siempre «format»', () => {
    // Con signo menos y legible: «negative» (motivo propio, storno); nunca «ok».
    for (const text of ['-100', '−100']) {
      expect(es(text).kind, text).toBe('negative');
      expect(fr(text).kind, text).toBe('negative');
    }
    for (const text of [
      '+100',
      '-1e3',
      '−0x10',
      '1e3',
      '1E3',
      '0x10',
      '0b1',
      'Infinity',
      'NaN',
      '٫5',
      '1_000',
      "1'000",
      '1/2',
    ]) {
      expect(es(text).kind, text).toBe('format');
      expect(fr(text).kind, text).toBe('format');
    }
  });

  it('dígitos no ASCII (árabes, de ancho completo, devanagari) no se aceptan como cifras', () => {
    for (const text of ['١٢٣', '１２３', '१२३', '𝟏𝟐𝟑']) {
      expect(es(text).kind, text).toBe('format');
    }
  });

  it('espacios de todo tipo (NBSP, NNBSP, fino, tabulador) se ignoran', () => {
    for (const space of [' ', ' ', ' ', '\t', ' ']) {
      expect(fr(`1${space}837${space}500`)).toEqual({ kind: 'ok', value: '1837500' });
      expect(es(`${space}1${space}000${space}`)).toEqual({ kind: 'ok', value: '1000' });
    }
  });

  it('ceros a la izquierda no cuentan para las 18 cifras; 19 cifras significativas, «tooLarge»', () => {
    expect(es(`000000${'9'.repeat(18)}`)).toEqual({ kind: 'ok', value: '9'.repeat(18) });
    expect(es('0'.repeat(40))).toEqual({ kind: 'ok', value: '0' });
    expect(es(`1${'0'.repeat(18)}`)).toEqual({ kind: 'tooLarge' });
    expect(es('9'.repeat(400))).toEqual({ kind: 'tooLarge' });
  });

  it('decimales en XAF siempre rechazados en los dos idiomas; ceros decimales admitidos', () => {
    expect(es('100,5').kind).toBe('decimals');
    expect(fr('100,5').kind).toBe('decimals');
    expect(fr('100.5').kind).toBe('decimals');
    // Corregido (antes «100»): una coma seguida de tres cifras puede ser de miles.
    expect(es('100,000')).toEqual({ kind: 'ambiguous' });
    expect(es('0,01').kind).toBe('decimals');
  });

  it('propiedad: lo que se muestra al salir del campo se vuelve a leer igual (es y fr)', () => {
    const next = rng(42);
    for (let round = 0; round < 300; round += 1) {
      const integer = randomDigits(next, 1 + next(18)).replace(/^0+(?=\d)/, '');
      for (const locale of ['es-GQ', 'fr-GQ']) {
        const shown = formatAmount(integer, locale);
        expect(parseAmountInput(shown, locale, 0), `${locale} ${shown}`).toEqual({
          kind: 'ok',
          value: integer,
        });
      }
    }
  });

  // Corregido (antes DEFECTO, `it.fails`): un primer grupo «0» no es un grupo de miles
  // válido; «0.500» es ambiguo y se rechaza.
  it('es: «0.500» no se lee como quinientos', () => {
    expect(es('0.500')).toEqual({ kind: 'ambiguous' });
    expect(es('0.500', 2)).toEqual({ kind: 'ambiguous' });
  });

  // Corregido (antes DEFECTO, `it.fails`): un separador seguido de tres cifras que no
  // es un grupo de miles del idioma es ambiguo y se rechaza.
  it('fr: «1.000» en XAF no se convierte en silencio en 1', () => {
    expect(fr('1.000')).toEqual({ kind: 'ambiguous' });
    expect(fr('1.000', 2)).toEqual({ kind: 'ambiguous' });
  });

  // Corregido (antes DEFECTO, `it.fails`). La aserción cambia con la corrección: el
  // borrador ya no guarda el texto con formato sino el valor canónico, así que lo que se
  // vuelve a leer es lo guardado («1000»), no «1.000» con las reglas del francés (que
  // ahora es ambiguo y se rechaza, nunca 1).
  it('el valor de un importe ya escrito no cambia al cambiar de idioma', () => {
    const shown = formatAmountInput('1000', 'es-GQ', 0);
    expect(shown).toBe('1.000');
    const stored = toStoredAmount(shown, 'es-GQ', 0);
    expect(stored).toBe('1000');
    expect(readAmount(stored, 'fr-GQ', 0)).toEqual({ kind: 'ok', value: '1000' });
    expect(displayAmount(stored, 'fr-GQ', 0)).toBe('1 000');
    expect(parseAmountInput(shown, 'fr-GQ', 0)).toEqual({ kind: 'ambiguous' });
    // También en EUR: «1.500,50» en español se guarda «1500.5».
    const eur = toStoredAmount('1.500,50', 'es-GQ', 2);
    expect(eur).toBe('1500.5');
    expect(readAmount(eur, 'fr-GQ', 2)).toEqual({ kind: 'ok', value: '1500.5' });
  });
});

// --------------------------------------------------------------- totales del formulario

const account = (id: string, code: string, extra: Partial<Account> = {}): Account => ({
  id,
  code,
  name: `Cuenta ${code}`,
  parentId: null,
  parentCode: null,
  isActive: true,
  allowsPosting: true,
  requiresParty: false,
  acceptsEntries: true,
  ...extra,
});

const ACCOUNTS = new Map<string, Account>([
  ['6', account('6', '57')],
  ['8', account('8', '701')],
  ['3', account('3', '411', { requiresParty: true })],
  ['2', account('2', '41', { allowsPosting: false, acceptsEntries: false })],
]);

const ctx = (): EntryFormContext => ({
  t: i18n.t.bind(i18n),
  locale: 'es-GQ',
  currency: 'XAF',
  decimals: 0,
  today: '2026-12-09',
  accounts: ACCOUNTS,
});

function line(
  accountId: string,
  debit: string,
  credit: string,
  extra: Partial<EntryLineValues> = {},
) {
  return { ...emptyLine(), accountId, accountText: accountId, debit, credit, ...extra };
}

function form(lines: EntryLineValues[]) {
  return {
    ...emptyEntryForm('2026-12-09'),
    journalId: '2',
    documentReference: 'DOC-1',
    description: 'Prueba',
    lines,
  };
}

describe('totales y cuadre del formulario', () => {
  it('propiedad: totales iguales a la referencia BigInt y diferencia exacta, sin redondeo', () => {
    const next = rng(99);
    for (let round = 0; round < 200; round += 1) {
      const lines = Array.from({ length: 2 + next(40) }, () => {
        const amount = randomDigits(next, 1 + next(18)).replace(/^0+(?=\d)/, '');
        return next(2) === 0 ? line('6', amount, '') : line('8', '', amount);
      });
      const totals = entryTotals(lines, 'es-GQ', 0);
      const debits = lines.map((l) => l.debit).filter((v) => v !== '' && v !== '0');
      const credits = lines.map((l) => l.credit).filter((v) => v !== '' && v !== '0');
      expect(refEqual(totals.debit, refText(refSum(debits.length ? debits : ['0'])))).toBe(true);
      expect(refEqual(totals.credit, refText(refSum(credits.length ? credits : ['0'])))).toBe(true);
      expect(refEqual(sumDecimals([totals.difference, totals.credit]), totals.debit)).toBe(true);
      expect(totals.balanced).toBe(compareDecimals(totals.debit, totals.credit) === 0);
    }
  });

  it('una unidad de descuadre entre importes de 18 cifras se detecta', () => {
    const big = '999999999999999999';
    const values = form([
      line('6', big, ''),
      line('6', big, ''),
      line('8', '', big),
      line('8', '', '999999999999999998'),
    ]);
    const totals = entryTotals(values.lines, 'es-GQ', 0);
    expect(totals.difference).toBe('1');
    expect(totals.balanced).toBe(false);
    expect(validateEntryForm(values, ctx()).general).toContain(
      i18n.t('entries.form.errors.unbalanced'),
    );
  });

  it('no se puede contabilizar: una línea, más de 500, Debe y Haber a la vez, ambos a cero', () => {
    const one = validateEntryForm(form([line('6', '100', '')]), ctx());
    expect(one.general).toContain(i18n.t('entries.form.errors.tooFewLines'));

    const many = Array.from({ length: MAX_ENTRY_LINES + 1 }, (_, i) =>
      i % 2 === 0 ? line('6', '1', '') : line('8', '', '1'),
    );
    // 501 líneas, 251 al Debe y 250 al Haber: también descuadra; lo importante es el máximo.
    expect(validateEntryForm(form(many), ctx()).general).toContain(
      i18n.t('entries.form.errors.tooManyLines', { max: MAX_ENTRY_LINES }),
    );

    const both = validateEntryForm(form([line('6', '100', '100'), line('8', '', '0')]), ctx());
    expect(both.lines[0]?.amount).toBe(i18n.t('entries.form.errors.amountBoth'));
    expect(both.lines[1]?.amount).toBe(i18n.t('entries.form.errors.amountRequired'));

    const zeros = validateEntryForm(form([line('6', '0', '0'), line('8', '000', '')]), ctx());
    expect(zeros.lines[0]?.amount).toBe(i18n.t('entries.form.errors.amountRequired'));
    expect(zeros.lines[1]?.amount).toBe(i18n.t('entries.form.errors.amountRequired'));
  });

  it('exactamente 500 líneas cuadradas: válido; 2 líneas cuadradas a 18 cifras: válido', () => {
    const many = Array.from({ length: MAX_ENTRY_LINES }, (_, i) =>
      i % 2 === 0 ? line('6', '999999999999999999', '') : line('8', '', '999999999999999999'),
    );
    const errors = validateEntryForm(form(many), ctx());
    expect(errors.general).toEqual([]);
    expect(Object.keys(errors.lines)).toEqual([]);
  });

  it('una cuenta de agrupación (no admite asientos) o desconocida nunca pasa la validación', () => {
    const errors = validateEntryForm(form([line('2', '100', ''), line('999', '', '100')]), ctx());
    expect(errors.lines[0]?.account).toBeDefined();
    expect(errors.lines[1]?.account).toBeDefined();
  });

  it('cuenta que exige tercero sin tercero elegido (aunque haya texto): error; con él, se envía', () => {
    const typed = validateEntryForm(
      form([line('3', '100', '', { partyText: 'Constru' }), line('8', '', '100')]),
      ctx(),
    );
    expect(typed.lines[0]?.party).toBe(i18n.t('entries.form.errors.partyFromList'));
    const chosen = form([line('3', '100', '', { partyId: '1' }), line('8', '', '100')]);
    expect(validateEntryForm(chosen, ctx()).lines).toEqual({});
    expect(formToEntryInput(chosen, 'es-GQ', 0, ACCOUNTS).lines.map((l) => l.partyId)).toEqual([
      '1',
      null,
    ]);
  });

  it('el cuerpo enviado lleva el valor leído, nunca el texto formateado', () => {
    const values = form([line('6', '1.837.500', ''), line('8', '', '1 837 500')]);
    const input = formToEntryInput(values, 'es-GQ', 0, ACCOUNTS);
    expect(input.lines.map((l) => [l.debit, l.credit])).toEqual([
      ['1837500', ''],
      ['', '1837500'],
    ]);
  });
});
