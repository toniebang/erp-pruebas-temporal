import { describe, expect, it } from 'vitest';
import { displayAmount, parseAmountInput, readAmount, toStoredAmount } from './amountInput';

const es = (text: string, decimals = 0) => parseAmountInput(text, 'es-GQ', decimals);
const fr = (text: string, decimals = 0) => parseAmountInput(text, 'fr-GQ', decimals);

describe('importe escrito por el usuario', () => {
  it('respeta los miles ingleses sin reinterpretar importes ambiguos al cambiar de idioma', () => {
    expect(toStoredAmount('1,500', 'en-GB', 0)).toBe('1500');
    expect(toStoredAmount('1,234,567.50', 'en-GB', 2)).toBe('1234567.5');
    expect(displayAmount('1234567.5', 'en-GB', 2, 'EUR')).toBe('1,234,567.50');
    expect(parseAmountInput('1,500', 'en-GB', 2)).toEqual({ kind: 'ambiguous' });
    expect(readAmount(toStoredAmount('1,500', 'es-GQ', 0), 'en-GB', 0)).toEqual({
      kind: 'ambiguous',
    });
  });

  it('vacío, enteros y separadores de miles del idioma', () => {
    expect(es('')).toEqual({ kind: 'empty' });
    expect(es('   ')).toEqual({ kind: 'empty' });
    expect(es('1837500')).toEqual({ kind: 'ok', value: '1837500' });
    expect(es('1.837.500')).toEqual({ kind: 'ok', value: '1837500' });
    expect(es('1 837 500')).toEqual({ kind: 'ok', value: '1837500' });
    // Espacio fino irrompible (U+202F), el separador de miles del francés.
    expect(fr('1 837 500')).toEqual({ kind: 'ok', value: '1837500' });
    expect(fr('1 000')).toEqual({ kind: 'ok', value: '1000' });
    expect(es('007')).toEqual({ kind: 'ok', value: '7' });
  });

  it('decimales: coma o punto, ceros finales sin contar y máximo de la moneda', () => {
    expect(es('10,50', 2)).toEqual({ kind: 'ok', value: '10.5' });
    expect(fr('10.5', 2)).toEqual({ kind: 'ok', value: '10.5' });
    expect(es('1.234,56', 2)).toEqual({ kind: 'ok', value: '1234.56' });
    expect(es('1000,00')).toEqual({ kind: 'ok', value: '1000' });
    // XAF no tiene decimales.
    expect(es('999,5')).toEqual({ kind: 'decimals' });
    // Una coma seguida de tres cifras puede ser de miles: ambiguo, nunca 1,234.
    expect(es('1,234', 2)).toEqual({ kind: 'ambiguous' });
  });

  it('formato no válido y demasiadas cifras', () => {
    // Un negativo legible tiene su propio motivo: solo los genera el storno (0021).
    expect(es('-100')).toEqual({ kind: 'negative' });
    expect(es('−1.500')).toEqual({ kind: 'negative' });
    expect(es(' - 100 ')).toEqual({ kind: 'negative' });
    expect(es('-')).toEqual({ kind: 'format' });
    expect(es('--100')).toEqual({ kind: 'format' });
    expect(es('-1a')).toEqual({ kind: 'format' });
    expect(es('-999,5')).toEqual({ kind: 'decimals' });
    expect(es('1e3')).toEqual({ kind: 'format' });
    expect(es('12a')).toEqual({ kind: 'format' });
    expect(es('1,2,3')).toEqual({ kind: 'format' });
    expect(es('1234567890123456789')).toEqual({ kind: 'tooLarge' });
    expect(es('123456789012345678')).toEqual({ kind: 'ok', value: '123456789012345678' });
  });

  it('ambiguos: nunca se leen en silencio como mil ni como uno', () => {
    // Moneda con decimales (EUR).
    expect(es('1,000', 2)).toEqual({ kind: 'ambiguous' });
    expect(es('0.500', 2)).toEqual({ kind: 'ambiguous' });
    expect(fr('1.000', 2)).toEqual({ kind: 'ambiguous' });
    // En español con EUR, un único grupo de miles con punto: «1.500» podría ser 1,5.
    expect(es('1.500', 2)).toEqual({ kind: 'ambiguous' });
    expect(es('1.50', 2)).toEqual({ kind: 'ok', value: '1.5' });
    // Sin duda: varios grupos o con coma decimal; y en XAF no hay decimales posibles.
    expect(es('1.500.000', 2)).toEqual({ kind: 'ok', value: '1500000' });
    expect(es('1.500,00', 2)).toEqual({ kind: 'ok', value: '1500' });
    expect(es('1.500')).toEqual({ kind: 'ok', value: '1500' });
  });
});

describe('valor guardado y cambio de idioma', () => {
  it('ida y vuelta con decimales en EUR: lo mostrado se vuelve a leer igual en los tres idiomas', () => {
    for (const typed of ['1500', '1.500,5', '1.500,50', '0,05', '1234567,89']) {
      const stored = toStoredAmount(typed, 'es-GQ', 2);
      for (const locale of ['es-GQ', 'fr-GQ', 'en-GB']) {
        const shown = displayAmount(stored, locale, 2, 'EUR');
        expect(parseAmountInput(shown, locale, 2), `${typed} → ${shown} (${locale})`).toEqual({
          kind: 'ok',
          value: stored,
        });
      }
    }
    expect(displayAmount('1500', 'es-GQ', 2, 'EUR')).toBe('1.500,00');
    expect(displayAmount('1500.5', 'fr-GQ', 2, 'EUR')).toBe('1 500,50');
  });

  it('un texto ambiguo guardado tal cual sigue siendo ambiguo al cambiar de idioma', () => {
    // Escrito en francés (XAF): «1.000» es ambiguo y se guarda tal cual.
    const fromFrench = toStoredAmount('1.000', 'fr-GQ', 0);
    expect(fromFrench).toBe('1.000');
    expect(readAmount(fromFrench, 'es-GQ', 0)).toEqual({ kind: 'ambiguous' });
    expect(readAmount(fromFrench, 'fr-GQ', 0)).toEqual({ kind: 'ambiguous' });
    // Escrito en español (EUR): «1.500» y «0.500» no pasan a ser válidos en francés.
    for (const typed of ['1.500', '0.500', '1,000']) {
      const stored = toStoredAmount(typed, 'es-GQ', 2);
      expect(stored).toBe(typed);
      expect(readAmount(stored, 'fr-GQ', 2), typed).toEqual({ kind: 'ambiguous' });
      expect(readAmount(stored, 'es-GQ', 2), typed).toEqual({ kind: 'ambiguous' });
    }
    // Un texto guardado con tres cifras tras el punto no se lee como canónico.
    expect(readAmount('1.234', 'es-GQ', 2)).toEqual({ kind: 'ambiguous' });
  });
});
