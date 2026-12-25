import { expect } from 'vitest';
import i18n from '../i18n';

/** Textos en español (de es.json) y claves sin resolver que no deben verse en francés. */
export function assertFrench(where: string) {
  const es = i18n.getResourceBundle('es', 'translation') as Record<string, unknown>;
  const fr = i18n.getResourceBundle('fr', 'translation') as Record<string, unknown>;
  const spanish: string[] = [];
  const walk = (a: unknown, b: unknown) => {
    if (typeof a === 'string') {
      if (a !== b) {
        for (const piece of a.split(/\{\{[^}]+\}\}/)) {
          if (piece.trim().length >= 12) spanish.push(piece.trim());
        }
      }
      return;
    }
    if (a && typeof a === 'object') {
      for (const [key, value] of Object.entries(a)) {
        walk(value, (b as Record<string, unknown> | undefined)?.[key]);
      }
    }
  };
  walk(es, fr);
  // Un fragmento que el propio francés usa literalmente no es una fuga: p. ej. la nota de
  // la plantilla cita la marca «POR VERIFICAR» del proyecto («À VÉRIFIER (POR VERIFICAR)»).
  const frenchTexts: string[] = [];
  const collect = (value: unknown) => {
    if (typeof value === 'string') frenchTexts.push(value);
    else if (value && typeof value === 'object') Object.values(value).forEach(collect);
  };
  collect(fr);
  const frenchAll = frenchTexts.join('\n');
  const leakable = spanish.filter((piece) => !frenchAll.includes(piece));
  const texts: string[] = [document.body.textContent];
  for (const element of Array.from(
    document.querySelectorAll('[aria-label],[title],[placeholder]'),
  )) {
    for (const attr of ['aria-label', 'title', 'placeholder']) {
      const value = element.getAttribute(attr);
      if (value) texts.push(value);
    }
  }
  const all = texts.join('\n');
  // Derivar las familias de los catálogos para incluir módulos nuevos automáticamente.
  const roots = Object.keys({ ...es, ...fr }).filter((key) => /^\w+$/.test(key));
  const keyPattern = new RegExp(String.raw`\b(?:${roots.join('|')})\.[a-zA-Z_]\w*(?:\.\w+)*`);
  expect(all.match(keyPattern)?.[0] ?? null, `clave sin traducir en ${where}`).toBeNull();
  const leaked = leakable.filter((piece) => all.includes(piece));
  expect(leaked, `texto en español en ${where}`).toEqual([]);
}
