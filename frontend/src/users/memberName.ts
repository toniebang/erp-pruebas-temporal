import type { Member } from '../api/usersContract';
import { stripControlChars } from '../format/unicodeText';

/** Nombre con el que se nombra a un miembro en los textos: su nombre o, si no tiene, su email. */
export function memberName(member: Pick<Member, 'fullName' | 'email'>): string {
  return stripControlChars(member.fullName).trim() || stripControlChars(member.email);
}

/** La fila es la del usuario de la sesión (los emails se guardan en minúsculas). */
export function isSelf(member: Pick<Member, 'email'>, sessionEmail: string): boolean {
  return member.email.toLowerCase() === sessionEmail.toLowerCase();
}
