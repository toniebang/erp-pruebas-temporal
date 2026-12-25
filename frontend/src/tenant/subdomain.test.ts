import { describe, expect, it } from 'vitest';
import {
  companyUrl,
  isValidBaseDomain,
  normalizeCompanyAddress,
  subdomainProblem,
  tenantFromHostname,
} from './subdomain';

describe('subdomainProblem (regla de apps/core/subdomains.py)', () => {
  it.each(['abc', 'empresa-demo', 'a1b', '123', 'mi-empresa-2', 'a'.repeat(40), 'gamma'])(
    'acepta %j',
    (value) => {
      expect(subdomainProblem(value)).toBeNull();
    },
  );

  it('vacío: falta', () => {
    expect(subdomainProblem('')).toBe('required');
  });

  it.each([
    'ab', // menos de 3
    'a'.repeat(41), // más de 40
    '-abc',
    'abc-',
    'a--b', // dos guiones seguidos (prefijo punycode xn--)
    'xn--80ak6aa92e',
    'Empresa', // mayúsculas: se normalizan antes; tal cual, no valen
    'empresa.demo',
    'empresa_demo',
    'empresa demo',
    'empresá',
    'ｅｍｐｒｅｓａ', // ancho completo
    'empresa​',
  ])('rechaza el formato de %j', (value) => {
    expect(subdomainProblem(value)).toBe('format');
  });

  it.each(['www', 'api', 'admin', 'login', 'demo', 'beta', 'ohadaerp', 'no-reply', 'soporte'])(
    'rechaza el reservado %j',
    (value) => {
      expect(subdomainProblem(value)).toBe('reserved');
    },
  );
});

describe('tenantFromHostname (como subdomain_from_host)', () => {
  it.each([
    ['empresa-demo.localhost', 'localhost', 'empresa-demo'],
    ['acme.ohadaerp.com', 'ohadaerp.com', 'acme'],
    ['ACME.OHADAERP.COM', 'ohadaerp.com', 'acme'],
  ])('%s con base %s → %s', (hostname, base, expected) => {
    expect(tenantFromHostname(hostname, base)).toBe(expected);
  });

  it.each([
    ['localhost', 'localhost'], // dominio raíz
    ['ohadaerp.com', 'ohadaerp.com'],
    ['a.b.ohadaerp.com', 'ohadaerp.com'], // dos etiquetas
    ['www.ohadaerp.com', 'ohadaerp.com'], // reservado
    ['api.localhost', 'localhost'],
    ['xn--80ak6aa92e.ohadaerp.com', 'ohadaerp.com'],
    ['acme.ohadaerp.com.evil.test', 'ohadaerp.com'],
    ['acmeohadaerp.com', 'ohadaerp.com'],
    ['acme.ohadaerp.co', 'ohadaerp.com'],
    ['127.0.0.1', 'localhost'],
    ['[::1]', 'localhost'],
    ['ac.localhost', 'localhost'], // menos de 3
    ['Kacme.localhost', 'localhost'], // signo Kelvin: no ASCII
    ['acme.localhost', ''],
  ])('%s con base %j → ninguna empresa', (hostname, base) => {
    expect(tenantFromHostname(hostname, base)).toBeNull();
  });
});

describe('normalizeCompanyAddress', () => {
  it.each([
    ['empresa-demo', 'empresa-demo'],
    ['  Empresa-Demo  ', 'empresa-demo'],
    ['EMPRESA-DEMO', 'empresa-demo'],
    ['empresa-demo.ohadaerp.com', 'empresa-demo'],
    ['https://empresa-demo.ohadaerp.com/', 'empresa-demo'],
    ['http://Empresa-Demo.OhadaERP.com:8443/login?x=1#a', 'empresa-demo'],
    ['empresa-demo.otro.com', 'empresa-demo.otro.com'],
  ])('%j → %j', (input, expected) => {
    expect(normalizeCompanyAddress(input, 'ohadaerp.com')).toBe(expected);
  });

  it.each([
    'file://acme',
    'wss://acme',
    'HTTPS://https://acme',
    'javascript:1',
    'tel:5173',
    'acme:80',
  ])('%j: otro esquema no se limpia y da error de formato (nunca otra empresa)', (input) => {
    expect(subdomainProblem(normalizeCompanyAddress(input, 'ohadaerp.com'))).toBe('format');
  });

  it('solo pasa a minúsculas A-Z: una letra no ASCII nunca se convierte en otra', () => {
    expect(normalizeCompanyAddress('Kcme', 'ohadaerp.com')).toBe('Kcme');
    expect(subdomainProblem(normalizeCompanyAddress('Kcme', 'ohadaerp.com'))).toBe('format');
    expect(normalizeCompanyAddress('EMPRESÁ', 'ohadaerp.com')).toBe('empresÁ');
  });
});

describe('companyUrl', () => {
  it('conserva el esquema y el puerto de la página', () => {
    expect(companyUrl('acme', 'localhost', { protocol: 'http:', port: '5173' })).toBe(
      'http://acme.localhost:5173/',
    );
    expect(companyUrl('acme', 'ohadaerp.com', { protocol: 'https:', port: '' })).toBe(
      'https://acme.ohadaerp.com/',
    );
  });
});

describe('isValidBaseDomain (como tenant_base_domain del backend)', () => {
  it.each(['localhost', 'ohadaerp.com', 'erp.test', 'a-b.c-d.gq'])('acepta %j', (value) => {
    expect(isValidBaseDomain(value)).toBe(true);
  });

  it.each([
    '',
    '.ohadaerp.com',
    'ohadaerp.com.',
    'OhadaERP.com',
    '*.ohadaerp.com',
    'a:80',
    '-a.com',
  ])('rechaza %j', (value) => {
    expect(isValidBaseDomain(value)).toBe(false);
  });
});
