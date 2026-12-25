import { describe, expect, it } from 'vitest';
import en from './locales/en.json';
import es from './locales/es.json';
import fr from './locales/fr.json';

function leafKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix];
  return Object.entries(value).flatMap(([key, child]) =>
    leafKeys(child, prefix ? `${prefix}.${key}` : key),
  );
}

function leaves(value: unknown, prefix = ''): [string, unknown][] {
  if (typeof value !== 'object' || value === null) return [[prefix, value]];
  return Object.entries(value).flatMap(([key, child]) =>
    leaves(child, prefix ? `${prefix}.${key}` : key),
  );
}

const placeholders = (text: string) => [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]).sort();

describe('traducciones', () => {
  it('español, francés e inglés tienen exactamente las mismas claves', () => {
    expect(leafKeys(en).sort()).toEqual(leafKeys(es).sort());
    expect(leafKeys(fr).sort()).toEqual(leafKeys(es).sort());
  });

  it('ningún texto está vacío', () => {
    for (const [key, value] of [...leaves(es), ...leaves(fr), ...leaves(en)]) {
      expect(typeof value === 'string' && value.trim() !== '', key).toBe(true);
    }
  });

  it('los marcadores {{…}} coinciden entre idiomas', () => {
    const enMap = new Map(leaves(en));
    const frMap = new Map(leaves(fr));
    for (const [key, value] of leaves(es)) {
      expect(placeholders(String(enMap.get(key))), key).toEqual(placeholders(String(value)));
      expect(placeholders(String(frMap.get(key))), key).toEqual(placeholders(String(value)));
    }
  });
});
