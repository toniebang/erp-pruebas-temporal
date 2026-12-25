import { describe, expect, it } from 'vitest';
import countriesPy from '../../../backend/apps/parties/countries.py?raw';
import { COUNTRY_CODES, countryName, countryOptions, DEFAULT_COUNTRY } from './countries';

describe('países de los terceros', () => {
  it('son exactamente los de backend/apps/parties/countries.py', () => {
    const block = countriesPy.slice(countriesPy.indexOf('frozenset('));
    const codes = (/"""([\s\S]*?)"""/.exec(block)?.[1] ?? '').trim().split(/\s+/);
    expect(codes).toHaveLength(249);
    expect([...COUNTRY_CODES].sort()).toEqual([...codes].sort());
  });

  it('GQ por defecto, con su nombre en cada idioma', () => {
    expect(DEFAULT_COUNTRY).toBe('GQ');
    expect(countryName('GQ', 'es-GQ')).toBe('Guinea Ecuatorial');
    expect(countryName('GQ', 'fr-GQ')).toBe('Guinée équatoriale');
  });

  it('las opciones van ordenadas por nombre y llevan el código', () => {
    const options = countryOptions('es-GQ');
    expect(options).toHaveLength(249);
    expect(options.find((o) => o.value === 'CM')?.label).toBe('Camerún (CM)');
    const labels = options.map((o) => o.label);
    expect(labels).toEqual([...labels].sort(new Intl.Collator('es-GQ').compare));
  });
});
