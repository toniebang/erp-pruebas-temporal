import { describe, expect, it } from 'vitest';
import { ContractError } from './contract';
import {
  fieldMessages,
  invitationAcceptBody,
  invitationCreateBody,
  invitationLookupBody,
  memberRoleBody,
  parseAcceptedInvitation,
  parseInvitation,
  parseInvitationDetails,
  parseInvitationPage,
  parseMember,
  isIsoInstant,
  parseMemberPage,
  userErrorInfo,
} from './usersContract';
import { defined } from '../test/fakeApi';

const MEMBER = {
  id: 3,
  email: 'bea@example.com',
  full_name: 'Bea Obiang',
  role: 'accountant',
  last_login_at: '2026-12-10T16:05:00+00:00',
  user_is_active: true,
};

const SERVER_TIME = '2026-12-19T10:15:00.654321+01:00';

/** Fila de la lista (`MemberListSerializer`): el miembro y su actividad. */
const ROW = {
  ...MEMBER,
  last_seen_at: '2026-12-19T10:12:00.123456+01:00',
  has_open_session: true,
};

const INVITATION = {
  id: 9,
  email: 'dora@example.com',
  role: 'viewer',
  language: 'fr',
  created_at: '2026-12-15T10:00:00+00:00',
  expires_at: '2026-12-18T10:00:00+00:00',
  last_sent_at: null,
  invited_by: 'ana@example.com',
};

describe('contrato de usuarios: miembros', () => {
  it('lee un miembro', () => {
    expect(parseMember(MEMBER)).toEqual({
      id: '3',
      email: 'bea@example.com',
      fullName: 'Bea Obiang',
      role: 'accountant',
      lastLoginAt: '2026-12-10T16:05:00+00:00',
      userIsActive: true,
    });
  });

  it('último acceso null (nunca) y nombre vacío se admiten', () => {
    const parsed = parseMember({ ...MEMBER, last_login_at: null, full_name: '' });
    expect(parsed.lastLoginAt).toBeNull();
    expect(parsed.fullName).toBe('');
  });

  it.each([
    ['rol desconocido', { role: 'owner' }],
    ['email vacío', { email: ' ' }],
    ['instante no válido', { last_login_at: 'ayer' }],
    ['user_is_active no booleano', { user_is_active: 'true' }],
    ['sin id', { id: undefined }],
  ])('rechaza %s', (_name, change) => {
    expect(() => parseMember({ ...MEMBER, ...change })).toThrow(ContractError);
  });

  it('lista paginada con el total, la actividad de cada fila y la hora del servidor', () => {
    const page = parseMemberPage({
      count: 51,
      next: 'x',
      previous: null,
      results: [ROW],
      server_time: SERVER_TIME,
    });
    expect(page.count).toBe(51);
    expect(page.hasNext).toBe(true);
    expect(page.serverTime).toBe(SERVER_TIME);
    expect(page.results).toEqual([
      {
        id: '3',
        email: 'bea@example.com',
        fullName: 'Bea Obiang',
        role: 'accountant',
        lastLoginAt: '2026-12-10T16:05:00+00:00',
        userIsActive: true,
        lastSeenAt: '2026-12-19T10:12:00.123456+01:00',
        hasOpenSession: true,
      },
    ]);
    expect(() => parseMemberPage({ results: [ROW], server_time: SERVER_TIME })).toThrow(
      ContractError,
    );
  });
});

describe('contrato de usuarios: actividad de la lista (D-195)', () => {
  const pageWith = (row: Record<string, unknown>, extra: Record<string, unknown> = {}) => ({
    count: 1,
    next: null,
    previous: null,
    results: [row],
    server_time: SERVER_TIME,
    ...extra,
  });

  it('last_seen_at null (sin actividad registrada) se admite', () => {
    const page = parseMemberPage(pageWith({ ...ROW, last_seen_at: null }));
    expect(defined(page.results[0]).lastSeenAt).toBeNull();
  });

  it('admite instantes con «Z», sin segundos y con microsegundos', () => {
    for (const value of ['2026-12-19T09:12:00Z', '2026-12-19T10:12+01:00', SERVER_TIME]) {
      expect(isIsoInstant(value), value).toBe(true);
    }
  });

  it.each([
    ['last_seen_at ausente', { last_seen_at: undefined }],
    ['last_seen_at sin zona', { last_seen_at: '2026-12-19T10:12:00' }],
    ['last_seen_at solo fecha', { last_seen_at: '2026-12-19' }],
    ['last_seen_at en texto libre', { last_seen_at: 'Dec 19, 2026 10:12' }],
    ['last_seen_at día inexistente', { last_seen_at: '2026-02-30T10:12:00Z' }],
    ['last_seen_at hora inexistente', { last_seen_at: '2026-12-19T24:00:00Z' }],
    ['last_seen_at número', { last_seen_at: 1766139120000 }],
    ['has_open_session ausente', { has_open_session: undefined }],
    ['has_open_session en texto', { has_open_session: 'false' }],
    ['has_open_session null', { has_open_session: null }],
  ])('rechaza %s', (_name, change) => {
    // Un valor undefined es un campo que falta (como en el JSON del servidor).
    const row = Object.fromEntries(
      Object.entries({ ...ROW, ...change }).filter(([, value]) => value !== undefined),
    );
    expect(() => parseMemberPage(pageWith(row))).toThrow(ContractError);
  });

  it.each([
    ['ausente', undefined],
    ['null', null],
    ['vacío', ''],
    ['sin zona', '2026-12-19T10:15:00'],
    ['no es un instante', 'ahora'],
    ['mes inexistente', '2026-13-01T10:15:00Z'],
  ])('rechaza una página con server_time %s', (_name, value) => {
    const body: Record<string, unknown> = pageWith(ROW, { server_time: value });
    if (value === undefined) delete body['server_time'];
    expect(() => parseMemberPage(body)).toThrow(ContractError);
  });

  it('el miembro del PATCH no necesita la actividad (MemberSerializer)', () => {
    expect(parseMember(MEMBER)).not.toHaveProperty('lastSeenAt');
  });

  it.each([
    ['primer instante de la época', '1970-01-01T00:00:00Z'],
    ['máximo de DRF', '9999-12-31T23:59:59.999999Z'],
    ['29 de febrero bisiesto', '2028-02-29T12:00:00+01:00'],
    ['zona +14:00', '2026-12-19T10:15:00+14:00'],
    ['zona -12:00', '2026-12-19T10:15:00-12:00'],
    ['nanosegundos', '2026-12-19T10:15:00.123456789Z'],
  ])('admite el instante límite: %s', (_name, value) => {
    expect(isIsoInstant(value)).toBe(true);
    expect(
      parseMemberPage(pageWith({ ...ROW, last_seen_at: value }, { server_time: value })).serverTime,
    ).toBe(value);
  });

  it.each([
    ['29 de febrero no bisiesto', '2027-02-29T12:00:00Z'],
    ['segundo 60', '2026-12-19T10:15:60Z'],
    ['minuto 60', '2026-12-19T10:60:00Z'],
    ['zona +25:00', '2026-12-19T10:15:00+25:00'],
    ['zona +00:60', '2026-12-19T10:15:00+00:60'],
    ['zona sin dos puntos', '2026-12-19T10:15:00+0100'],
    ['z minúscula', '2026-12-19T10:15:00z'],
    ['espacio en vez de T', '2026-12-19 10:15:00Z'],
    ['espacio delante', ' 2026-12-19T10:15:00Z'],
    ['salto de línea detrás', '2026-12-19T10:15:00Z\n'],
    ['10 decimales', '2026-12-19T10:15:00.1234567890Z'],
    ['año extendido', '+002026-12-19T10:15:00Z'],
    ['año negativo', '-002026-12-19T10:15:00Z'],
    ['dígitos de ancho completo', '２０２６-12-19T10:15:00Z'],
    ['inyección de HTML', '2026-12-19T10:15:00Z<img src=x onerror=alert(1)>'],
    ['texto enorme', '2026-12-19T10:15:00Z'.repeat(50_000)],
  ])('rechaza el instante hostil: %s', (_name, value) => {
    expect(isIsoInstant(value)).toBe(false);
    expect(() => parseMemberPage(pageWith({ ...ROW, last_seen_at: value }))).toThrow(ContractError);
    expect(() => parseMemberPage(pageWith(ROW, { server_time: value }))).toThrow(ContractError);
  });

  it.each([
    ['last_seen_at objeto', { last_seen_at: { toString: (): string => SERVER_TIME } }],
    ['last_seen_at lista', { last_seen_at: [SERVER_TIME] }],
    ['last_seen_at booleano', { last_seen_at: true }],
    ['has_open_session 1', { has_open_session: 1 }],
    ['has_open_session 0', { has_open_session: 0 }],
    ['has_open_session objeto', { has_open_session: {} }],
    ['has_open_session lista', { has_open_session: [true] }],
  ])('rechaza el tipo hostil: %s', (_name, change) => {
    expect(() => parseMemberPage(pageWith({ ...ROW, ...change }))).toThrow(ContractError);
  });

  it.each([
    ['número', 1797675300000],
    ['objeto', { iso: SERVER_TIME }],
    ['lista', [SERVER_TIME]],
    ['booleano', true],
  ])('rechaza server_time de tipo %s', (_name, value) => {
    expect(() => parseMemberPage(pageWith(ROW, { server_time: value }))).toThrow(ContractError);
  });

  it('una fila hostil invalida la página entera (no se muestra a medias)', () => {
    const bad = { ...ROW, id: 4, last_seen_at: 'ayer' };
    expect(() =>
      parseMemberPage({
        count: 2,
        next: null,
        previous: null,
        results: [ROW, bad],
        server_time: SERVER_TIME,
      }),
    ).toThrow(ContractError);
  });

  it('campos de más (p. ej. __proto__ o datos de otra vista) no pasan a la fila', () => {
    const raw = JSON.parse(
      JSON.stringify({ ...ROW, token: 'secreto', company_id: 2 }).replace(
        '{',
        '{"__proto__":{"hasOpenSession":false,"polluted":true},',
      ),
    ) as Record<string, unknown>;
    const row = defined(parseMemberPage(pageWith(raw)).results[0]);
    expect(row).not.toHaveProperty('token');
    expect(row).not.toHaveProperty('company_id');
    expect(row.hasOpenSession).toBe(true);
    expect(({} as Record<string, unknown>)['polluted']).toBeUndefined();
  });
});

describe('contrato de usuarios: invitaciones', () => {
  it('lee una invitación', () => {
    expect(parseInvitation(INVITATION)).toEqual({
      id: '9',
      email: 'dora@example.com',
      role: 'viewer',
      language: 'fr',
      createdAt: '2026-12-15T10:00:00+00:00',
      expiresAt: '2026-12-18T10:00:00+00:00',
      lastSentAt: null,
      invitedBy: 'ana@example.com',
    });
    expect(
      parseInvitationPage({ count: 1, next: null, previous: null, results: [INVITATION] }).count,
    ).toBe(1);
  });

  it.each([
    ['rol de administrador (no invitable)', { role: 'admin' }],
    ['idioma desconocido', { language: 'de' }],
    ['caducidad no válida', { expires_at: '' }],
    ['sin quien invitó', { invited_by: null }],
  ])('rechaza %s', (_name, change) => {
    expect(() => parseInvitation({ ...INVITATION, ...change })).toThrow(ContractError);
  });

  it('detalles públicos y resultado de la aceptación', () => {
    expect(
      parseInvitationDetails({
        company_name: 'Alfa SA',
        email: 'dora@example.com',
        role: 'viewer',
        expires_at: '2026-12-18T10:00:00+00:00',
        account_exists: false,
      }),
    ).toEqual({
      companyName: 'Alfa SA',
      email: 'dora@example.com',
      role: 'viewer',
      expiresAt: '2026-12-18T10:00:00+00:00',
      accountExists: false,
    });
    expect(() =>
      parseInvitationDetails({ company_name: 'A', email: 'x@y.z', role: 'viewer' }),
    ).toThrow(ContractError);
    expect(
      parseAcceptedInvitation({
        company_name: 'Alfa SA',
        email: 'dora@example.com',
        role: 'admin',
      }),
    ).toEqual({ companyName: 'Alfa SA', email: 'dora@example.com', role: 'admin' });
  });
});

describe('contrato de usuarios: cuerpos', () => {
  it('rol, alta (email sin espacios), consulta y aceptación', () => {
    expect(memberRoleBody('viewer')).toEqual({ role: 'viewer' });
    expect(
      invitationCreateBody({ email: ' eva@example.com ', role: 'accountant', language: 'en' }),
    ).toEqual({ email: 'eva@example.com', role: 'accountant', language: 'en' });
    expect(invitationLookupBody('abc')).toEqual({ token: 'abc' });
  });

  it('el nombre solo va al crear la cuenta', () => {
    expect(invitationAcceptBody({ token: 't', password: 'p' })).toEqual({
      token: 't',
      password: 'p',
    });
    expect(invitationAcceptBody({ token: 't', password: ' p ', fullName: ' Dora ' })).toEqual({
      token: 't',
      password: ' p ',
      full_name: 'Dora',
    });
  });
});

describe('contrato de usuarios: errores', () => {
  it('reconoce los códigos de la gestión de usuarios y su campo', () => {
    expect(userErrorInfo({ detail: 'x', code: 'last_admin' })).toEqual({
      code: 'last_admin',
      field: null,
    });
    expect(userErrorInfo({ detail: 'x', code: 'already_member', field: 'email' })).toEqual({
      code: 'already_member',
      field: 'email',
    });
    expect(userErrorInfo({ detail: 'x', code: 'otra_cosa' })).toBeNull();
    expect(userErrorInfo('texto')).toBeNull();
  });

  it('mensajes de un campo de DRF', () => {
    expect(fieldMessages({ password: ['a', 'b', 3] }, 'password')).toEqual(['a', 'b']);
    expect(fieldMessages({ password: 'a' }, 'password')).toEqual(['a']);
    expect(fieldMessages(null, 'password')).toEqual([]);
  });
});
