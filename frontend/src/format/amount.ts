/**
 * Formato de importes que llegan del servidor como texto decimal ("1837500.00").
 *
 * Nunca pasa el importe por `number`: los dígitos se tratan como texto y de Intl
 * solo se toman los separadores del idioma. Así un importe de cualquier tamaño se
 * muestra exacto. Sin aritmética: los totales los calcula el servidor.
 */

const DECIMAL_PATTERN = /^([+-]?)(\d+)(?:\.(\d+))?$/;
const MINUS_SIGN = '-';
/** Espacio que no se parte entre la cifra y el código de moneda. */
const NO_BREAK_SPACE = String.fromCharCode(0xa0);

export class InvalidDecimalError extends Error {
  constructor(value: string) {
    super(`Importe no válido: «${value}»`);
    this.name = 'InvalidDecimalError';
  }
}

export interface FormatAmountOptions {
  /** Código ISO 4217; fija los decimales mínimos (XAF 0, EUR 2…). */
  currency?: string;
  /** Añade el código de la moneda tras la cifra («5.000 XAF»). */
  withCurrencyCode?: boolean;
}

interface Separators {
  group: string;
  decimal: string;
}

const separatorCache = new Map<string, Separators>();

/** Separadores de miles y de decimales del idioma («.» y «,» en es-GQ). */
export function separatorsFor(locale: string): Separators {
  const cached = separatorCache.get(locale);
  if (cached) return cached;
  const parts = new Intl.NumberFormat(locale, { useGrouping: 'always' }).formatToParts(1234567.5);
  const separators = {
    group: parts.find((part) => part.type === 'group')?.value ?? '',
    decimal: parts.find((part) => part.type === 'decimal')?.value ?? '.',
  };
  separatorCache.set(locale, separators);
  return separators;
}

/** Decimales de una moneda según Intl (XAF → 0, EUR → 2). */
export function currencyFractionDigits(currency: string): number {
  return (
    new Intl.NumberFormat('en', { style: 'currency', currency }).resolvedOptions()
      .maximumFractionDigits ?? 2
  );
}

function groupDigits(digits: string, separator: string): string {
  const groups: string[] = [];
  for (let end = digits.length; end > 0; end -= 3) {
    groups.unshift(digits.slice(Math.max(0, end - 3), end));
  }
  return groups.join(separator);
}

/**
 * Formatea un decimal en texto. Muestra al menos los decimales de la moneda y nunca
 * oculta decimales significativos que traiga el valor (no redondea).
 *
 *   formatAmount("1837500.00", "es-GQ", { currency: "XAF" }) → "1.837.500"
 *   formatAmount("-5000", "es-GQ", { currency: "XAF", withCurrencyCode: true }) → "-5.000 XAF"
 */
export function formatAmount(
  value: string,
  locale: string,
  options: FormatAmountOptions = {},
): string {
  const match = DECIMAL_PATTERN.exec(value.trim());
  if (!match) throw new InvalidDecimalError(value);
  const [, sign = '', rawInteger = '0', rawFraction = ''] = match;

  const integer = rawInteger.replace(/^0+(?=\d)/, '');
  const minFraction = options.currency ? currencyFractionDigits(options.currency) : 0;
  let fraction = rawFraction.replace(/0+$/, '');
  if (fraction.length < minFraction) fraction = fraction.padEnd(minFraction, '0');

  const isZero = /^0*$/.test(integer) && /^0*$/.test(fraction);
  const { group, decimal } = separatorsFor(locale);

  let text = groupDigits(integer, group);
  if (fraction !== '') text += decimal + fraction;
  if (sign === '-' && !isZero) text = MINUS_SIGN + text;
  if (options.withCurrencyCode && options.currency) text += NO_BREAK_SPACE + options.currency;
  return text;
}
