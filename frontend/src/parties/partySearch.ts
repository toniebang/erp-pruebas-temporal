import { PARTY_SEARCH_MAX_LENGTH } from '../api/contract';
import { sliceChars, stripControlChars } from '../format/unicodeText';

/**
 * Texto que se envía al buscar: sin los caracteres de control e invisibles que el
 * backend rechaza (un texto pegado de un PDF puede traerlos), sin espacios sobrantes y
 * con 100 caracteres como mucho (contados como Python).
 */
export function searchTerm(value: string): string {
  return sliceChars(stripControlChars(value).trim(), PARTY_SEARCH_MAX_LENGTH).trim();
}
