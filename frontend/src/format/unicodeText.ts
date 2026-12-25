/**
 * Textos libres contados y limpiados como el backend (Python).
 *
 * - Python `len()` cuenta puntos de código; JavaScript `.length`, unidades UTF-16 (un
 *   emoji vale 2). Las longitudes máximas se comprueban con `charCount`.
 * - `apps/core/text.py` (`no_control_chars`) rechaza las categorías Cc, Cf, Zl, Zp y Cs
 *   y unos rellenos invisibles concretos (`INVISIBLE_FILLER_RANGES`). Aquí se usan las
 *   mismas categorías y rangos para quitarlos de la búsqueda antes de enviarla.
 */

/** Número de caracteres como los cuenta Python (puntos de código). */
export function charCount(value: string): number {
  return Array.from(value).length;
}

/** Los `max` primeros caracteres (puntos de código, sin partir un emoji). */
export function sliceChars(value: string, max: number): string {
  const chars = Array.from(value);
  return chars.length <= max ? value : chars.slice(0, max).join('');
}

/**
 * Atributo HTML `maxlength` para un campo de `max` caracteres del backend: el navegador
 * cuenta unidades UTF-16 (hasta 2 por carácter), así que se deja el doble más un margen
 * para no impedir nunca lo que el backend acepta. La longitud real se valida aparte.
 */
export function htmlMaxLength(max: number, extra = 0): number {
  return max * 2 + extra;
}

/** apps/core/text.INVISIBLE_FILLER_RANGES (rangos inclusivos). */
const INVISIBLE_FILLERS =
  '\\u{034F}\\u{115F}-\\u{1160}\\u{17B4}-\\u{17B5}\\u{180B}-\\u{180F}\\u{2800}\\u{3164}' +
  '\\u{FE00}-\\u{FE0F}\\u{FFA0}\\u{16FE4}\\u{1D159}\\u{E0100}-\\u{E01EF}';

/** apps/core/text.CONTROL_CATEGORIES más los rellenos invisibles. */
const CONTROL_OR_INVISIBLE = new RegExp(
  // eslint-disable-next-line no-misleading-character-class -- rangos sueltos a propósito (selectores de variante)
  `[\\p{Cc}\\p{Cf}\\p{Zl}\\p{Zp}\\p{Cs}${INVISIBLE_FILLERS}]`,
  'gu',
);

/** El texto contiene caracteres que `no_control_chars` rechaza. */
export function hasControlChars(value: string): boolean {
  CONTROL_OR_INVISIBLE.lastIndex = 0;
  const found = CONTROL_OR_INVISIBLE.test(value);
  CONTROL_OR_INVISIBLE.lastIndex = 0;
  return found;
}

/** Controles que separan palabras (tabulador, saltos de línea...): pasan a ser un espacio. */
// eslint-disable-next-line no-control-regex -- se buscan justo esos caracteres
const SPACING_CONTROLS = /[\t\n\v\f\r\x1c-\x1f\x85\p{Zl}\p{Zp}]/gu;

/**
 * Quita los caracteres de control e invisibles que `no_control_chars` rechaza; los que
 * separan palabras (tabulador, salto de línea) se cambian por un espacio.
 */
export function stripControlChars(value: string): string {
  return value.replace(SPACING_CONTROLS, ' ').replace(CONTROL_OR_INVISIBLE, '');
}
