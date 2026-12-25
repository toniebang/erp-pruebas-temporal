import { stripControlChars } from '../format/unicodeText';

/**
 * Texto escrito por un usuario (concepto, justificante, nombre de cuenta, tercero o
 * diario): sin caracteres de control ni de formato (un control bidi podría dar la vuelta
 * a lo que se ve) y aislado del texto vecino con `<bdi>`.
 */
export function SafeText({ text }: { text: string }) {
  return <bdi>{stripControlChars(text)}</bdi>;
}
