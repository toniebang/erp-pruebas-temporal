/**
 * Casos límite del contrato con el backend: /api/me/ con campos extra, nulos o de otro
 * tipo, y respuestas del login/refresh.
 */
import { describe, expect, it } from 'vitest';
import { ME_BODY } from '../test/fakeApi';
import { ContractError, parseAccessToken, parseMe, TenantMismatchError } from './contract';
import { parseRetryAfter } from './errors';

const company = ME_BODY.company;
const withCompany = (patch: Record<string, unknown>) => ({
  ...ME_BODY,
  company: { ...company, ...patch },
});
const parse = (body: unknown) => parseMe(body, 'alfa');

describe('parseMe: campos extra', () => {
  it('ignora campos que no conoce en el usuario y en la empresa', () => {
    const me = parse({
      ...ME_BODY,
      is_superuser: true,
      password: 'x',
      memberships: [{ company_id: 2, company_name: 'Beta SARL', role: 'admin' }],
      company: { ...company, permissions: ['*'], extra: null },
    });
    expect(me).toEqual({
      id: '7',
      email: 'ana@example.com',
      fullName: 'Ana Nguema',
      company: { id: '1', name: 'Alfa SA', subdomain: 'alfa', currency: 'XAF', role: 'admin' },
    });
    expect(Object.keys(me)).toEqual(['id', 'email', 'fullName', 'company']);
  });

  it('el contrato antiguo (lista de empresas, sin `company`) ya no se acepta', () => {
    const old = {
      id: 7,
      email: 'ana@example.com',
      full_name: 'Ana Nguema',
      memberships: [
        { company_id: 1, company_name: 'Alfa SA', base_currency: 'XAF', role: 'admin' },
      ],
    };
    expect(() => parse(old)).toThrow(ContractError);
  });
});

describe('parseMe: nulos y tipos erróneos', () => {
  it.each([null, undefined, 3, 'texto', [], true])('rechaza un cuerpo %j', (body) => {
    expect(() => parse(body)).toThrow(ContractError);
  });

  it.each([
    ['id', null],
    ['id', 1.5],
    ['id', ''],
    ['id', true],
    ['id', { n: 1 }],
    ['email', null],
    ['email', 7],
    ['company', null],
    ['company', []],
    ['company', 'Alfa SA'],
    ['company', 1],
    ['role', null],
    ['role', 'Admin'],
    ['role', ' admin'],
    ['role', 'superuser'],
  ])('rechaza %s = %j', (key, value) => {
    expect(() => parse({ ...ME_BODY, [key]: value })).toThrow(ContractError);
  });

  it('rechaza el rol dentro de la empresa en lugar de en el usuario', () => {
    const { role, ...withoutRole } = ME_BODY;
    expect(() => parse({ ...withoutRole, company: { ...company, role } })).toThrow(ContractError);
  });

  it.each([null, undefined, 42, {}])('un full_name %j se muestra vacío', (value) => {
    expect(parse({ ...ME_BODY, full_name: value }).fullName).toBe('');
  });

  it('acepta el id como número entero o texto y lo devuelve como texto', () => {
    expect(parse({ ...ME_BODY, id: '7' }).id).toBe('7');
    expect(parse(withCompany({ id: 0 })).company.id).toBe('0');
  });

  it.each([
    ['id', null],
    ['id', 2.5],
    ['id', ''],
    ['name', null],
    ['name', 5],
    ['subdomain', null],
    ['subdomain', 7],
    ['base_currency', null],
    ['base_currency', 978],
  ])('rechaza la empresa con %s = %j', (key, value) => {
    expect(() => parse(withCompany({ [key]: value }))).toThrow(ContractError);
  });

  // Mismo formato que el backend (apps/core/subdomains.py): un subdominio mal formado o
  // reservado nunca es el de una empresa.
  it.each([
    '',
    'ab',
    'Alfa',
    'al--fa',
    '-alfa',
    'alfa-',
    'alfa.beta',
    'alfá',
    'a'.repeat(41),
    'www',
    'api',
  ])('rechaza el subdominio %j', (subdomain) => {
    expect(() => parseMe(withCompany({ subdomain }), subdomain)).toThrow(ContractError);
  });

  // Un código no ISO 4217 ('EURO', '') llegaría a Intl, que lanza RangeError al formatear.
  it.each(['EURO', '', 'eu', '€', 'xaf', ' XAF', 'XA1'])(
    'rechaza una moneda base que no es un código ISO 4217: %j',
    (currency) => {
      expect(() => parse(withCompany({ base_currency: currency }))).toThrow(ContractError);
    },
  );

  it.each(['XAF', 'EUR', 'USD'])('acepta la moneda base %j', (currency) => {
    expect(parse(withCompany({ base_currency: currency })).company.currency).toBe(currency);
  });
});

describe('parseMe: la empresa debe ser la de la dirección', () => {
  it.each(['beta-sarl', 'alfa2', 'alf'])(
    'subdominio %j en la página y alfa en /me/: sesión no válida',
    (expected) => {
      expect(() => parseMe(ME_BODY, expected)).toThrow(TenantMismatchError);
    },
  );

  it('la comparación es exacta (sin mayúsculas ni espacios)', () => {
    expect(() => parseMe(ME_BODY, 'ALFA')).toThrow(TenantMismatchError);
    expect(() => parseMe(ME_BODY, ' alfa')).toThrow(TenantMismatchError);
  });

  // La empresa se compara antes que nada (revisión B1): un /me/ de otra empresa es
  // TenantMismatchError aunque además tenga otros campos rotos.
  it('un /me/ mal formado y de otra empresa falla por la empresa', () => {
    expect(() => parseMe(withCompany({ base_currency: 'EURO' }), 'beta-sarl')).toThrow(
      TenantMismatchError,
    );
  });

  it('un /me/ de esta empresa con otro campo roto falla por el contrato, no por la empresa', () => {
    expect(() => parseMe(withCompany({ base_currency: 'EURO' }), 'alfa')).toThrow(ContractError);
    expect(() => parseMe(withCompany({ base_currency: 'EURO' }), 'alfa')).not.toThrow(
      TenantMismatchError,
    );
  });

  it.each([
    ['sin subdominio', { subdomain: undefined }],
    ['subdominio en mayúsculas', { subdomain: 'ALFA' }],
    ['subdominio reservado', { subdomain: 'www' }],
    ['subdominio mal formado', { subdomain: 'al--fa' }],
  ])('%s: sesión no válida (TenantMismatchError)', (_, change) => {
    expect(() => parseMe(withCompany(change), 'alfa')).toThrow(TenantMismatchError);
  });

  it.each([null, 'texto', [], {}, { company: null }, { company: {} }])(
    'cuerpo %j: sesión no válida (TenantMismatchError)',
    (body) => {
      expect(() => parseMe(body, 'alfa')).toThrow(TenantMismatchError);
    },
  );
});

describe('parseAccessToken', () => {
  it.each([null, undefined, 'texto', [], { access: null }, { access: 5 }, { token: 'x' }])(
    'rechaza %j',
    (body) => {
      expect(() => parseAccessToken(body)).toThrow(ContractError);
    },
  );

  it('ignora un refresh que viniera en el cuerpo y solo toma el access', () => {
    expect(parseAccessToken({ access: 'A', refresh: 'R' })).toBe('A');
  });
});

describe('parseRetryAfter', () => {
  it.each([
    [' 12 ', 12],
    ['0', 0],
    ['', null],
    ['   ', null],
  ])('%j → %j', (value, expected) => {
    expect(parseRetryAfter(value)).toBe(expected);
  });

  it.each(['-5', '1.5', 'abc'])('un valor raro %j nunca da una espera negativa', (value) => {
    const result = parseRetryAfter(value);
    expect(result === null || (Number.isInteger(result) && result >= 0)).toBe(true);
  });

  it('una fecha pasada da 0, no negativo', () => {
    const now = Date.parse('2026-12-07T10:00:00Z');
    expect(parseRetryAfter('Mon, 07 Dec 2026 09:00:00 GMT', now)).toBe(0);
  });
});
