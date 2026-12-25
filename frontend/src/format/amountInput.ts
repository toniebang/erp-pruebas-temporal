/**
 * Importes escritos por el usuario en un campo de texto («1.837.500», «1 837 500»,
 * «12,50») pasados al texto decimal que exige la API («1837500», «12.5»), sin `number`.
 *
 * Reglas:
 * - Se ignoran los espacios (también los de no separación que usa el francés).
 * - La coma y el punto valen como separador decimal (es-GQ, fr-GQ y en-GB).
 * - Si el idioma agrupa los miles con punto (español), o coma (inglés), se admiten
 *   grupos de tres con un primer grupo de 1 a 3 cifras que no empieza por 0
 *   («1.837.500» o «1,837,500»).
 * - Nada que se pueda leer de dos formas se acepta en silencio: un único separador
 *   seguido de exactamente tres cifras que no es un grupo de miles válido del idioma
 *   («1.000» en francés, «1,000» o «0.500» en español) puede ser mil o uno: es
 *   `ambiguous` y el usuario debe escribirlo de otra forma. Nunca se recorta a 1.
 *   En una moneda con decimales (EUR), un único grupo de miles con punto y sin coma
 *   («1.500» en español) también es `ambiguous`: «1.50» se acepta como decimal, así que
 *   «1.500» podría ser 1,5. Con varios grupos («1.500.000») o con coma («1.500,50») no
 *   hay duda.
 * - Sin signo: un asiento lleva importes positivos en el Debe o en el Haber. Un importe
 *   con signo menos («-500», «−500») que por lo demás se puede leer es `negative`, para
 *   explicar que los negativos solo los genera la corrección por storno (migración 0021).
 * - Como máximo los decimales de la moneda (XAF 0, EUR 2) y 18 cifras enteras
 *   (`AMOUNT_RE` de backend/apps/accounting/serializers.py).
 *
 * Valor guardado (`toStoredAmount`): en cuanto lo escrito se puede leer, el borrador
 * guarda el valor canónico (texto decimal con punto y sin separadores, «1500», «12.5»),
 * que no depende del idioma; el texto con formato es solo para mostrar
 * (`displayAmount`). Si no se puede leer, se guarda lo escrito tal cual (para señalar
 * el error). `readAmount` lee lo guardado: el canónico directamente, lo demás con las
 * reglas del idioma.
 */
import { LANGUAGES } from '../i18n/languages';
import { intlLocale } from './locale';
import { formatAmount, separatorsFor } from './amount';

/** serializers.AMOUNT_RE: hasta 18 cifras enteras. */
export const AMOUNT_MAX_INTEGER_DIGITS = 18;

export type AmountInput =
  | { kind: 'empty' }
  | { kind: 'ok'; value: string }
  | { kind: 'format' }
  /** Importe legible con signo menos: no se admite en la entrada manual (storno). */
  | { kind: 'negative' }
  | { kind: 'ambiguous' }
  | { kind: 'decimals' }
  | { kind: 'tooLarge' };

const SPACES = /\s/g; // \s incluye NBSP (U+00A0) y NNBSP (U+202F)
/** Miles con punto (español): primer grupo de 1 a 3 cifras sin cero inicial. */
const GROUPED_WITH_DOTS = /^[1-9]\d{0,2}(\.\d{3})+(,\d*)?$/;
/** Un solo grupo de miles con punto y sin parte decimal: «1.500». */
const SINGLE_DOT_GROUP = /^[1-9]\d{0,2}\.\d{3}$/;
/** Idiomas de la interfaz (i18n): lo que es ambiguo en uno no se acepta en otro. */
const INTERFACE_LOCALES = LANGUAGES.map(intlLocale);
/** Valor canónico: sin ceros a la izquierda ni ceros decimales finales. */
const CANONICAL = /^(0|[1-9]\d*)(?:\.(\d*[1-9]))?$/;

export function parseAmountInput(text: string, locale: string, maxDecimals: number): AmountInput {
  let compact = text.replace(SPACES, '');
  if (compact === '') return { kind: 'empty' };
  if (/^[-\u2212]./.test(compact)) {
    const rest = parseAmountInput(compact.slice(1), locale, maxDecimals);
    if (rest.kind === 'ok') return { kind: 'negative' };
    // «--5» o «-» seguido de nada legible: no es un número.
    return rest.kind === 'negative' || rest.kind === 'empty' ? { kind: 'format' } : rest;
  }
  const { group } = separatorsFor(locale);
  // Normalizamos la agrupación inglesa solo para validar el patrón de miles.
  const candidate =
    group === ',' ? compact.replace(/[.,]/g, (c) => (c === ',' ? '.' : ',')) : compact;
  const grouped = (group === '.' || group === ',') && GROUPED_WITH_DOTS.test(candidate);
  // Con decimales en la moneda, «1.500» puede ser mil quinientos o uno y medio.
  if (grouped && maxDecimals > 0 && SINGLE_DOT_GROUP.test(candidate)) return { kind: 'ambiguous' };
  if (grouped) compact = compact.replaceAll(group, '');
  const match = /^(\d+)(?:[.,](\d*))?$/.exec(compact);
  if (!match) return { kind: 'format' };
  const [, rawInteger = '0', rawFraction = ''] = match;
  // Un separador seguido de exactamente tres cifras sin ser un grupo de miles válido:
  // puede ser de miles o decimal (antes de quitar ceros: «1.000» nunca pasa a ser 1).
  if (!grouped && rawFraction.length === 3) return { kind: 'ambiguous' };
  const integer = rawInteger.replace(/^0+(?=\d)/, '');
  const fraction = rawFraction.replace(/0+$/, '');
  if (integer.length > AMOUNT_MAX_INTEGER_DIGITS) return { kind: 'tooLarge' };
  if (fraction.length > maxDecimals) return { kind: 'decimals' };
  return { kind: 'ok', value: fraction === '' ? integer : `${integer}.${fraction}` };
}

/** Lo que guarda el borrador: el valor canónico si se puede leer; si no, lo escrito. */
export function toStoredAmount(text: string, locale: string, maxDecimals: number): string {
  const parsed = parseAmountInput(text, locale, maxDecimals);
  return parsed.kind === 'ok' ? parsed.value : text;
}

/**
 * Lee lo guardado. El valor canónico, tal cual y sin depender del idioma, solo si no
 * pasa de los decimales de la moneda (un texto guardado con 3 cifras tras el punto no se
 * lee como canónico). Lo demás es lo escrito que no se pudo leer: se vuelve a leer en el
 * idioma actual, pero si es ambiguo en alguno de los idiomas de la interfaz sigue siendo
 * `ambiguous` (p. ej. «1.000» escrito en francés no pasa a ser mil al cambiar a español).
 */
export function readAmount(stored: string, locale: string, maxDecimals: number): AmountInput {
  const canonical = CANONICAL.exec(stored);
  if (canonical && (canonical[2]?.length ?? 0) <= maxDecimals) {
    if ((canonical[1]?.length ?? 0) > AMOUNT_MAX_INTEGER_DIGITS) return { kind: 'tooLarge' };
    return { kind: 'ok', value: stored };
  }
  const parsed = parseAmountInput(stored, locale, maxDecimals);
  if (parsed.kind !== 'ok') return parsed;
  const ambiguousSomewhere = INTERFACE_LOCALES.some(
    (other) => parseAmountInput(stored, other, maxDecimals).kind === 'ambiguous',
  );
  return ambiguousSomewhere ? { kind: 'ambiguous' } : parsed;
}

/**
 * Texto para mostrar lo guardado: con el formato del idioma y, si se indica la moneda,
 * con sus decimales («1.500,00» en EUR: así, al volver a editarlo, no es ambiguo).
 */
export function displayAmount(
  stored: string,
  locale: string,
  maxDecimals: number,
  currency?: string,
): string {
  const amount = readAmount(stored, locale, maxDecimals);
  if (amount.kind !== 'ok') return stored;
  return formatAmount(amount.value, locale, currency ? { currency } : {});
}
