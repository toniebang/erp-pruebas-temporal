import { describe, expect, it } from 'vitest';
import type { MemberRow } from '../api/usersContract';
import { formatTimeAgo } from '../format/relativeTime';
import { memberPresence } from './presence';

const SERVER_TIME = '2026-12-19T10:15:00Z';

function row(change: Partial<MemberRow> = {}): MemberRow {
  return {
    id: '2',
    email: 'bea@example.com',
    fullName: 'Bea Obiang',
    role: 'accountant',
    lastLoginAt: null,
    userIsActive: true,
    lastSeenAt: null,
    hasOpenSession: false,
    ...change,
  };
}

/** Miembro con alguna sesión abierta: requisito para figurar «En línea». */
function live(change: Partial<MemberRow> = {}): MemberRow {
  return row({ hasOpenSession: true, ...change });
}

describe('estado de conexión (D-195)', () => {
  it('quien cierra sesión deja de estar en línea al instante, aunque su actividad sea reciente', () => {
    const lastSeenAt = '2026-12-19T10:14:00Z';
    expect(memberPresence(row({ lastSeenAt, hasOpenSession: false }), SERVER_TIME, false)).toEqual({
      kind: 'seen',
      at: lastSeenAt,
      source: 'activity',
    });
  });

  it('en línea con actividad hace exactamente 5 minutos (límite incluido)', () => {
    expect(
      memberPresence(live({ lastSeenAt: '2026-12-19T10:10:00Z' }), SERVER_TIME, false),
    ).toEqual({ kind: 'online', self: false, lastSeenAt: '2026-12-19T10:10:00Z' });
  });

  it('a los 5 minutos y 1 segundo ya no está en línea: sesión abierta o visto hace…', () => {
    const lastSeenAt = '2026-12-19T10:09:59Z';
    expect(memberPresence(row({ lastSeenAt, hasOpenSession: true }), SERVER_TIME, false)).toEqual({
      kind: 'session',
      lastSeenAt,
    });
    expect(memberPresence(row({ lastSeenAt }), SERVER_TIME, false)).toEqual({
      kind: 'seen',
      at: lastSeenAt,
      source: 'activity',
    });
  });

  it('compara instantes con zonas distintas (Malabo +01:00 frente a UTC)', () => {
    const lastSeenAt = '2026-12-19T11:11:00+01:00'; // 10:11 UTC, hace 4 minutos
    expect(memberPresence(live({ lastSeenAt }), SERVER_TIME, false).kind).toBe('online');
  });

  it('el propio administrador figura siempre en línea, aunque su actividad sea antigua', () => {
    const presence = memberPresence(
      row({ lastSeenAt: '2026-12-01T08:00:00Z', hasOpenSession: false }),
      SERVER_TIME,
      true,
    );
    expect(presence).toEqual({ kind: 'online', self: true, lastSeenAt: '2026-12-01T08:00:00Z' });
    expect(memberPresence(row(), SERVER_TIME, true).kind).toBe('online');
  });

  it('sin actividad registrada: sesión abierta si la hay', () => {
    expect(memberPresence(row({ hasOpenSession: true }), SERVER_TIME, false)).toEqual({
      kind: 'session',
      lastSeenAt: null,
    });
  });

  it('sin actividad ni sesión: el último acceso; sin ninguno de los dos, «Nunca»', () => {
    const lastLoginAt = '2026-12-10T16:05:00Z';
    expect(memberPresence(row({ lastLoginAt }), SERVER_TIME, false)).toEqual({
      kind: 'seen',
      at: lastLoginAt,
      source: 'login',
    });
    expect(memberPresence(row(), SERVER_TIME, false)).toEqual({ kind: 'never' });
  });

  it('la cuenta desactivada no muestra estado de conexión (ni siendo la propia)', () => {
    const inactive = row({
      userIsActive: false,
      lastSeenAt: '2026-12-19T10:14:00Z',
      hasOpenSession: true,
    });
    expect(memberPresence(inactive, SERVER_TIME, false)).toEqual({ kind: 'none' });
    expect(memberPresence(inactive, SERVER_TIME, true)).toEqual({ kind: 'none' });
  });
});

describe('tiempo transcurrido entre instantes del servidor', () => {
  it.each([
    ['2026-12-19T10:14:30Z', 'hace 1 minuto'],
    ['2026-12-19T10:09:59Z', 'hace 5 minutos'],
    ['2026-12-19T09:15:01Z', 'hace 59 minutos'],
    ['2026-12-19T07:15:00Z', 'hace 3 horas'],
    ['2026-12-16T10:15:00Z', 'hace 3 días'],
    ['2026-10-19T10:15:00Z', 'hace 2 meses'],
    ['2024-12-01T10:15:00Z', 'hace 2 años'],
  ])('%s → «%s»', (from, expected) => {
    expect(formatTimeAgo(from, SERVER_TIME, 'es-GQ')).toBe(expected);
  });

  it('en francés e inglés', () => {
    expect(formatTimeAgo('2026-12-16T10:15:00Z', SERVER_TIME, 'fr-GQ')).toBe('il y a 3 jours');
    expect(formatTimeAgo('2026-12-16T10:15:00Z', SERVER_TIME, 'en-GB')).toBe('3 days ago');
  });

  it('un instante posterior a la hora del servidor no da tiempo negativo', () => {
    expect(formatTimeAgo('2026-12-19T10:20:00Z', SERVER_TIME, 'es-GQ')).toBe('hace 1 minuto');
  });
});

describe('estado de conexión: zonas, relojes y fechas límite (ataque D-195)', () => {
  it.each([
    ['Malabo +01:00', '2026-12-19T11:15:00+01:00'],
    ['Nueva York -05:00', '2026-12-19T05:15:00-05:00'],
    ['Kiritimati +14:00', '2026-12-20T00:15:00+14:00'],
    ['Baker -12:00', '2026-12-18T22:15:00-12:00'],
  ])('server_time en otra zona (%s) se compara como instante', (_zone, serverTime) => {
    expect(
      memberPresence(live({ lastSeenAt: '2026-12-19T10:10:00Z' }), serverTime, false).kind,
    ).toBe('online');
    expect(
      memberPresence(row({ lastSeenAt: '2026-12-19T10:09:59Z' }), serverTime, false).kind,
    ).toBe('seen');
  });

  it('los microsegundos de DRF no cambian el límite de 5 minutos (precisión de milisegundos)', () => {
    const lastSeenAt = '2026-12-19T10:10:00.000000Z';
    expect(memberPresence(live({ lastSeenAt }), '2026-12-19T10:15:00.000999Z', false).kind).toBe(
      'online',
    );
    expect(memberPresence(row({ lastSeenAt }), '2026-12-19T10:15:00.001Z', false).kind).toBe(
      'seen',
    );
  });

  it('cambio de año y día bisiesto', () => {
    const newYear = '2027-01-01T00:02:00+01:00'; // 23:02 UTC del 31
    expect(memberPresence(live({ lastSeenAt: '2026-12-31T22:59:00Z' }), newYear, false).kind).toBe(
      'online',
    );
    const leap = '2028-02-29T00:03:00Z';
    expect(memberPresence(live({ lastSeenAt: '2028-02-28T23:59:00Z' }), leap, false).kind).toBe(
      'online',
    );
    expect(formatTimeAgo('2028-02-28T00:03:00Z', '2028-03-01T00:03:00Z', 'es-GQ')).toBe(
      'hace 2 días',
    );
  });

  it('last_seen_at unos segundos posterior a server_time (desfase entre servidores): en línea', () => {
    const presence = memberPresence(
      live({ lastSeenAt: '2026-12-19T10:15:30Z' }),
      SERVER_TIME,
      false,
    );
    expect(presence.kind).toBe('online');
  });

  it('last_seen_at posterior en exactamente 5 minutos: en línea (límite incluido)', () => {
    expect(
      memberPresence(live({ lastSeenAt: '2026-12-19T10:20:00Z' }), SERVER_TIME, false).kind,
    ).toBe('online');
  });

  it('last_seen_at muy en el futuro (reloj del servidor adelantado y corregido): no «en línea» para siempre', () => {
    const lastSeenAt = '2026-12-20T10:15:00Z'; // un día por delante
    expect(memberPresence(row({ lastSeenAt }), SERVER_TIME, false)).toEqual({
      kind: 'seen',
      at: lastSeenAt,
      source: 'activity',
    });
    expect(
      memberPresence(
        row({ lastSeenAt: '2026-12-19T10:20:01Z', hasOpenSession: true }),
        SERVER_TIME,
        false,
      ),
    ).toEqual({ kind: 'session', lastSeenAt: '2026-12-19T10:20:01Z' });
    expect(
      memberPresence(row({ lastSeenAt: '2099-01-01T00:00:00Z' }), SERVER_TIME, false).kind,
    ).toBe('seen');
  });

  it('el último acceso en el futuro no da tiempo negativo', () => {
    expect(formatTimeAgo('2030-01-01T00:00:00Z', SERVER_TIME, 'es-GQ')).toBe('hace 1 minuto');
  });

  it('un instante ilegible no se formatea en silencio', () => {
    expect(() => formatTimeAgo('ayer', SERVER_TIME, 'es-GQ')).toThrow();
    expect(() => formatTimeAgo(SERVER_TIME, 'no-es-una-fecha', 'es-GQ')).toThrow();
  });
});
