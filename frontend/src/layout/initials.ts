import { stripControlChars } from '../format/unicodeText';

/** Iniciales para el avatar: las dos primeras palabras del nombre o, si no hay, del email. */
export function initials(fullName: string, email: string): string {
  const words = stripControlChars(fullName).trim().split(/\s+/u).filter(Boolean);
  const source = words.length > 0 ? words : [stripControlChars(email).trim()];
  return source
    .slice(0, 2)
    .map((word) => Array.from(word)[0] ?? '')
    .join('')
    .toLocaleUpperCase();
}

/** Nombre de pila para el saludo: la primera palabra del nombre completo. */
export function firstName(fullName: string): string {
  return stripControlChars(fullName).trim().split(/\s+/u)[0] ?? '';
}
