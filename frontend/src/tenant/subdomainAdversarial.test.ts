/**
 * Pruebas adversariales de las reglas de subdominio de la interfaz (D-111, D-115):
 * entradas raras pegadas en «Tu empresa», detección del host y propiedades frente a la
 * regla del backend (`backend/apps/core/subdomains.py`, leída como texto).
 *
 * fast-check no está instalado: las propiedades se comprueban con un generador
 * pseudoaleatorio con semilla fija (reproducible) sobre miles de entradas.
 */
import { describe, expect, it } from 'vitest';
import subdomainsPy from '../../../backend/apps/core/subdomains.py?raw';
import {
  companyUrl,
  normalizeCompanyAddress,
  subdomainProblem,
  tenantFromHostname,
} from './subdomain';

// ---------------------------------------------------------------------------------------
// Modelo de la regla del backend, construido a partir del archivo Python (no de subdomain.ts).

function pythonCore(): RegExp {
  const match = /^SUBDOMAIN_CORE = r?"([^"]*)"/m.exec(subdomainsPy);
  if (!match?.[1]) throw new Error('No se encuentra SUBDOMAIN_CORE');
  // `fullmatch` de Python = anclado en los dos extremos.
  return new RegExp(`^(?:${match[1]})$`);
}

function pythonReserved(): Set<string> {
  const start = subdomainsPy.indexOf('RESERVED_SUBDOMAINS: tuple[str, ...] = tuple(');
  const end = subdomainsPy.indexOf(')  # fmt: skip', start);
  const block = subdomainsPy
    .slice(start, end)
    .split(/\r?\n/)
    .map((line) => line.replace(/#.*$/, ''))
    .join('\n');
  return new Set([...block.matchAll(/"([^"]+)"/g)].map((m) => m[1] ?? ''));
}

const PY_CORE = pythonCore();
const PY_RESERVED = pythonReserved();

/** `subdomain_error` del backend: true si el valor es un subdominio válido. */
function backendAccepts(value: string): boolean {
  return PY_CORE.test(value) && !value.includes('--') && !PY_RESERVED.has(value);
}

/** `str.isascii()` de Python. */
function isAscii(value: string): boolean {
  return Array.from(value).every((char) => (char.codePointAt(0) ?? 0) < 128);
}

/**
 * `subdomain_from_host` del backend para un hostname SIN puerto (lo que da
 * `location.hostname`). `split_domain_port` quita el punto final, pero el backend lo
 * rechaza explícitamente; tampoco admite IPv6 entre corchetes como empresa.
 */
function backendSubdomainFromHostname(hostname: string, base: string): string | null {
  if (base === '' || !isAscii(hostname)) return null;
  const host = hostname.toLowerCase();
  if (host === '' || host.endsWith('.')) return null;
  const suffix = `.${base.toLowerCase()}`;
  if (!host.endsWith(suffix)) return null;
  const label = host.slice(0, -suffix.length);
  if (label.includes('.') || !backendAccepts(label)) return null;
  return label;
}

// ---------------------------------------------------------------------------------------
// Generador pseudoaleatorio reproducible (mulberry32).

function rng(seed: number) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const PIECES = [
  'a',
  'z',
  'k',
  '0',
  '9',
  '-',
  '--',
  '.',
  '..',
  ' ',
  '\t',
  '@',
  '\\',
  '/',
  '//',
  ':',
  ':5173',
  '?',
  '#',
  '%2e',
  'A',
  'Z',
  '\u212A', // signo Kelvin
  '\u0430', // a cirílica
  '\u0435', // e cirílica
  '\u0131', // i sin punto
  '\u017F', // s larga (toUpperCase → S)
  '\uFF41', // a de ancho completo
  '\u200B', // espacio de ancho cero
  '\u202E', // RLO
  '\u00A0',
  '\u3002',
  'xn--',
  'https://',
  'http://',
  'HTTPS://',
  'javascript:',
  'data:',
  'file://',
  'ftp://',
  'www.',
  'localhost',
  '.localhost',
  'ohadaerp.com',
  '.ohadaerp.com',
  'evil.com',
  'acme',
  'empresa-demo',
  'www',
  'api',
];

function randomInput(next: () => number): string {
  const parts = Math.floor(next() * 7);
  let out = '';
  for (let i = 0; i < parts; i += 1) {
    out += PIECES[Math.floor(next() * PIECES.length)] ?? '';
  }
  return out;
}

const LOCATIONS = [
  { protocol: 'http:', port: '5173' },
  { protocol: 'https:', port: '' },
  { protocol: 'https:', port: '8443' },
] as const;

/** Lo que hace la página «Tu empresa» al enviar: la URL de destino o null si no redirige. */
function destinationFor(
  input: string,
  base: string,
  location: { protocol: string; port: string },
): string | null {
  const subdomain = normalizeCompanyAddress(input, base);
  if (subdomainProblem(subdomain) !== null) return null;
  return companyUrl(subdomain, base, location);
}

// ---------------------------------------------------------------------------------------

describe('«Tu empresa»: entradas raras pegadas por el usuario', () => {
  const BASE = 'ohadaerp.com';

  it.each([
    // [entrada, destino esperado o null]
    ['javascript:alert(1)', null],
    ['javascript:alert(document.domain)//acme', null],
    ['data:text/html,<script>alert(1)</script>', null],
    ['//evil.com', null],
    ['//acme.ohadaerp.com', null],
    ['https://evil.com', null],
    ['https://evil.com/.ohadaerp.com', null],
    ['https://acme.ohadaerp.com.evil.com/', null],
    ['https://evil.com#acme.ohadaerp.com', null],
    ['https://evil.com?acme.ohadaerp.com', null],
    ['acme@evil.com', null],
    ['https://user:pass@acme.ohadaerp.com/', null],
    ['https://acme.ohadaerp.com@evil.com/', null],
    ['evil.com\\@acme', null],
    ['acme\\evil.com', null],
    ['\\\\evil.com\\acme', null],
    ['acme evil', null],
    ['ac me', null],
    ['acme\u200B', null], // espacio de ancho cero
    ['\u0430cme', null], // a cirílica (homógrafo)
    ['\uFF41\uFF43\uFF4D\uFF45', null], // ancho completo
    ['\u212Aacme', null], // signo Kelvin
    ['xn--80ak6aa92e', null], // punycode
    ['https://xn--80ak6aa92e.ohadaerp.com/', null],
    ['acme.', null], // punto final
    ['acme.ohadaerp.com.', null], // dominio base con punto final
    ['acme.ohadaerp.com.ohadaerp.com', null], // dominio base repetido
    ['acme.otro.com', null],
    ['acme.ohadaerp.co', null],
    ['acme\u3002ohadaerp\u3002com', null], // punto ideográfico
    ['ab', null],
    ['a'.repeat(41), null],
    ['a--b', null],
    ['-acme', null],
    ['acme-', null],
    ['www', null],
    ['WWW', null],
    ['https://www.ohadaerp.com/', null],
    ['https://www.acme.ohadaerp.com/', null],
    ['localhost', null],
    ['ohadaerp', null],
    ['', null],
    ['   ', null],
    ['acme%2eevil', null],
    // Válidas: el destino es siempre <sub>.<base> con el esquema y el puerto actuales.
    ['abc', 'https://abc.ohadaerp.com/'],
    ['a'.repeat(40), `https://${'a'.repeat(40)}.ohadaerp.com/`],
    ['a-b', 'https://a-b.ohadaerp.com/'],
    ['  ACME  ', 'https://acme.ohadaerp.com/'],
    ['ACME.OHADAERP.COM', 'https://acme.ohadaerp.com/'],
    ['HTTPS://ACME.OHADAERP.COM/LOGIN', 'https://acme.ohadaerp.com/'],
    ['http://acme.ohadaerp.com:8000/x?y#z', 'https://acme.ohadaerp.com/'],
    ['acme.ohadaerp.com:', 'https://acme.ohadaerp.com/'],
    ['\u00A0acme\u00A0', 'https://acme.ohadaerp.com/'], // NBSP: trim() lo quita
  ])('%j → %j', (input, expected) => {
    expect(destinationFor(input, BASE, { protocol: 'https:', port: '' })).toBe(expected);
  });

  it.each([2, 3, 40, 41])('longitud %i: válida solo de 3 a 40', (length) => {
    const value = 'b'.repeat(length);
    expect(subdomainProblem(value) === null).toBe(length >= 3 && length <= 40);
  });

  // Corregido (antes DEFECTO BAJA, `it.fails`): otro esquema dejaba su nombre como
  // subdominio («file://acme» → file.ohadaerp.com). Ahora da error de formato.
  it.each(['file://acme', 'wss://acme', 'https://https://acme', 'javascript:1', 'tel:5173'])(
    '%j no lleva a la empresa cuyo nombre es el esquema (debe dar error)',
    (input) => {
      expect(destinationFor(input, BASE, { protocol: 'https:', port: '' })).toBeNull();
    },
  );
});

describe('«Tu empresa»: propiedades de la redirección (20 000 entradas aleatorias)', () => {
  it.each(['localhost', 'ohadaerp.com', 'erp.example.gq'])(
    'base %s: la redirección nunca sale de <sub>.<base> con el esquema y puerto actuales',
    (base) => {
      const next = rng(0xc0ffee ^ base.length);
      let redirected = 0;
      for (let i = 0; i < 20_000; i += 1) {
        const input = randomInput(next);
        const location = LOCATIONS[i % LOCATIONS.length] ?? LOCATIONS[0];
        const destination = destinationFor(input, base, location);
        if (destination === null) continue;
        redirected += 1;
        const url = new URL(destination);
        const subdomain = normalizeCompanyAddress(input, base);
        const context = `${JSON.stringify(input)} → ${destination}`;
        expect(url.protocol, context).toBe(location.protocol);
        expect(url.port, context).toBe(location.port);
        expect(url.hostname, context).toBe(`${subdomain}.${base}`);
        expect(url.username + url.password, context).toBe('');
        expect(url.pathname + url.search + url.hash, context).toBe('/');
        // El backend acepta el subdominio y resuelve esa misma empresa con ese host.
        expect(backendAccepts(subdomain), context).toBe(true);
        expect(backendSubdomainFromHostname(url.hostname, base), context).toBe(subdomain);
        // Y la interfaz, al llegar, reconoce la misma empresa.
        expect(tenantFromHostname(url.hostname, base), context).toBe(subdomain);
      }
      // El generador produce suficientes casos válidos como para que la propiedad diga algo.
      expect(redirected).toBeGreaterThan(200);
    },
  );

  it('subdomainProblem acepta exactamente lo que acepta el backend (20 000 cadenas)', () => {
    const next = rng(42);
    const alphabet = 'abcxyz0189-._ AZ\u212A\u0430\uFF45\u200B@:/\\';
    const sample = (length: number) =>
      Array.from({ length }, () => alphabet[Math.floor(next() * alphabet.length)]).join('');
    const values = [
      ...PY_RESERVED,
      ...Array.from({ length: 20_000 }, () => sample(Math.floor(next() * 44))),
    ];
    for (const value of values) {
      expect(subdomainProblem(value) === null, JSON.stringify(value)).toBe(backendAccepts(value));
    }
  });
});

describe('Detección del host (location.hostname, sin puerto)', () => {
  it.each([
    ['localhost', 'localhost', null],
    ['empresa-demo.localhost', 'localhost', 'empresa-demo'],
    ['EMPRESA-DEMO.LOCALHOST', 'localhost', 'empresa-demo'],
    ['a.b.localhost', 'localhost', null],
    ['abc.def.localhost', 'localhost', null],
    ['www.localhost', 'localhost', null],
    ['www.ohadaerp.com', 'ohadaerp.com', null],
    ['WWW.ohadaerp.com', 'ohadaerp.com', null],
    ['acme.localhost.', 'localhost', null], // punto final: el backend también lo rechaza
    ['acme.ohadaerp.com.', 'ohadaerp.com', null],
    ['acme.localhost:5173', 'localhost', null], // con puerto no es un hostname
    ['127.0.0.1', 'localhost', null],
    ['10.0.0.1', 'ohadaerp.com', null],
    ['[::1]', 'localhost', null],
    ['acme.127.0.0.1', '127.0.0.1', 'acme'], // base IP (no debería configurarse): coherente
    ['xn--80ak6aa92e.localhost', 'localhost', null], // homógrafo ya en punycode
    ['\u0430cme.localhost', 'localhost', null], // Unicode sin convertir
    ['acme.localhost.localhost', 'localhost', null],
    ['acme.ohadaerp.com.evil.com', 'ohadaerp.com', null],
    ['evil-ohadaerp.com', 'ohadaerp.com', null],
    ['.localhost', 'localhost', null],
    ['..localhost', 'localhost', null],
    ['', 'localhost', null],
    ['ab.localhost', 'localhost', null],
    [`${'a'.repeat(40)}.localhost`, 'localhost', 'a'.repeat(40)],
    [`${'a'.repeat(41)}.localhost`, 'localhost', null],
    ['a--b.localhost', 'localhost', null],
    ['demo.localhost', 'localhost', null], // reservado
    ['localhost.localhost', 'localhost', null], // reservado
  ])('%j con base %j → %j', (hostname, base, expected) => {
    expect(tenantFromHostname(hostname, base)).toBe(expected);
    expect(backendSubdomainFromHostname(hostname, base)).toBe(expected);
  });

  it('propiedad: igual que subdomain_from_host del backend (20 000 hosts aleatorios)', () => {
    const next = rng(7);
    const labels = [
      'acme',
      'www',
      'a',
      'ab',
      'a--b',
      'ACME',
      '\u0430cme',
      'xn--p1ai',
      '',
      'demo',
      '\u212A1',
    ];
    for (let i = 0; i < 20_000; i += 1) {
      const base = next() < 0.5 ? 'localhost' : 'ohadaerp.com';
      const pieces = Array.from(
        { length: 1 + Math.floor(next() * 3) },
        () => labels[Math.floor(next() * labels.length)] ?? '',
      );
      let host = [...pieces, ...(next() < 0.8 ? [base] : ['evil.com'])].join('.');
      if (next() < 0.1) host += '.';
      if (next() < 0.1) host = host.toUpperCase();
      expect(tenantFromHostname(host, base), host).toBe(backendSubdomainFromHostname(host, base));
    }
  });
});
