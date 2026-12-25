/**
 * Estado de conexión de un miembro en la pantalla Usuarios (D-195), decidido con la hora
 * del servidor de la lista (`server_time`), nunca con el reloj del navegador.
 */
import type { MemberRow } from '../api/usersContract';

/**
 * «En línea»: actividad en los últimos 5 minutos (límite incluido) Y alguna sesión abierta
 * en la empresa. Sin la segunda condición, quien cierra sesión seguía «en línea» hasta 5
 * minutos (su última actividad era reciente); al cerrar sesión pasa a «Visto hace…».
 */
export const ONLINE_WINDOW_MS = 5 * 60_000;

export type Presence =
  /** Cuenta desactivada: no se muestra estado de conexión. */
  | { kind: 'none' }
  /** `self`: quien mira la lista (su `last_seen_at` llega con el valor anterior). */
  | { kind: 'online'; self: boolean; lastSeenAt: string | null }
  | { kind: 'session'; lastSeenAt: string | null }
  /** Visto hace…: por su última actividad o, si no consta, por su último acceso. */
  | { kind: 'seen'; at: string; source: 'activity' | 'login' }
  | { kind: 'never' };

export function memberPresence(member: MemberRow, serverTime: string, self: boolean): Presence {
  if (!member.userIsActive) return { kind: 'none' };
  const { lastSeenAt } = member;
  if (self) return { kind: 'online', self: true, lastSeenAt };
  // Ventana simétrica: unos segundos por delante (relojes de dos servidores) cuentan; un
  // valor muy en el futuro (reloj del servidor adelantado y luego corregido) no deja al
  // miembro «en línea» para siempre.
  if (
    member.hasOpenSession &&
    lastSeenAt !== null &&
    Math.abs(Date.parse(serverTime) - Date.parse(lastSeenAt)) <= ONLINE_WINDOW_MS
  ) {
    return { kind: 'online', self: false, lastSeenAt };
  }
  if (member.hasOpenSession) return { kind: 'session', lastSeenAt };
  if (lastSeenAt !== null) return { kind: 'seen', at: lastSeenAt, source: 'activity' };
  if (member.lastLoginAt !== null) return { kind: 'seen', at: member.lastLoginAt, source: 'login' };
  return { kind: 'never' };
}
