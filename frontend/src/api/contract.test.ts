import { describe, expect, it } from 'vitest';
import { ME_BODY } from '../test/fakeApi';
import { ContractError, parseAccessToken, parseMe, TenantMismatchError } from './contract';
import { parseRetryAfter } from './errors';

describe('contrato de la API', () => {
  it('mapea /api/me/ (empresa del Host y rol en ella) a los tipos de la aplicación', () => {
    const me = parseMe(ME_BODY, 'alfa');
    expect(me).toEqual({
      id: '7',
      email: 'ana@example.com',
      fullName: 'Ana Nguema',
      company: { id: '1', name: 'Alfa SA', subdomain: 'alfa', currency: 'XAF', role: 'admin' },
    });
  });

  it('rechaza respuestas con otra forma', () => {
    expect(() => parseMe({ id: 1 }, 'alfa')).toThrow(ContractError);
    expect(() => parseAccessToken({})).toThrow(ContractError);
    expect(() => parseAccessToken({ access: '' })).toThrow(ContractError);
  });

  it('una empresa distinta de la de la dirección es una sesión no válida', () => {
    expect(() => parseMe(ME_BODY, 'beta-sarl')).toThrow(TenantMismatchError);
  });

  it('lee Retry-After en segundos o como fecha', () => {
    expect(parseRetryAfter('12')).toBe(12);
    expect(parseRetryAfter(null)).toBeNull();
    expect(parseRetryAfter('basura')).toBeNull();
    const now = Date.parse('2026-12-07T10:00:00Z');
    expect(parseRetryAfter('Mon, 07 Dec 2026 10:00:30 GMT', now)).toBe(30);
  });
});

describe('roles', () => {
  it('rechaza un rol que no existe en el contrato', () => {
    expect(() => parseMe({ ...ME_BODY, role: 'root' }, 'alfa')).toThrow(ContractError);
  });
});
