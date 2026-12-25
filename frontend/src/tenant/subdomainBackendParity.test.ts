/**
 * Las reglas de subdominio de la interfaz (subdomain.ts) son una copia de
 * backend/apps/core/subdomains.py: formato, longitud y nombres reservados. Esta prueba lee
 * el archivo Python: si el backend cambia una regla, falla aquí en lugar de aceptar en
 * «Tu empresa» una dirección que el backend rechaza (o al revés).
 */
import { describe, expect, it } from 'vitest';
import subdomainsPy from '../../../backend/apps/core/subdomains.py?raw';
import { RESERVED_SUBDOMAINS, SUBDOMAIN_MAX_LENGTH, SUBDOMAIN_PATTERN } from './subdomain';

function pythonString(name: string): string {
  const match = new RegExp(`^${name} = r?"([^"]*)"`, 'm').exec(subdomainsPy);
  if (!match?.[1]) throw new Error(`No se encuentra ${name} en subdomains.py`);
  return match[1];
}

function pythonReserved(): string[] {
  const start = subdomainsPy.indexOf('RESERVED_SUBDOMAINS: tuple[str, ...] = tuple(');
  const end = subdomainsPy.indexOf(')  # fmt: skip', start);
  if (start < 0 || end < 0) throw new Error('No se encuentra RESERVED_SUBDOMAINS');
  const block = subdomainsPy
    .slice(start, end)
    .split(/\r?\n/)
    .map((line) => line.replace(/#.*$/, ''))
    .join('\n');
  return [...block.matchAll(/"([^"]+)"/g)].map((m) => m[1] ?? '');
}

describe('subdominios de la interfaz = reglas del backend', () => {
  it('el formato es SUBDOMAIN_CORE, anclado', () => {
    expect(SUBDOMAIN_PATTERN.source).toBe(`^${pythonString('SUBDOMAIN_CORE')}$`);
    expect(subdomainsPy).toContain('or "--" in value');
  });

  it('la longitud máxima es SUBDOMAIN_MAX_LENGTH', () => {
    const match = /^SUBDOMAIN_MAX_LENGTH = (\d+)$/m.exec(subdomainsPy);
    expect(Number(match?.[1])).toBe(SUBDOMAIN_MAX_LENGTH);
  });

  it('los nombres reservados son exactamente los del backend', () => {
    const backend = pythonReserved();
    expect(backend.length).toBeGreaterThan(50);
    expect([...RESERVED_SUBDOMAINS].sort()).toEqual([...new Set(backend)].sort());
  });
});
