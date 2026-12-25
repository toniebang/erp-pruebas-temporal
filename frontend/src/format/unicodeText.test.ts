import { describe, expect, it } from 'vitest';
import { searchTerm } from '../parties/partySearch';
import {
  charCount,
  hasControlChars,
  htmlMaxLength,
  sliceChars,
  stripControlChars,
} from './unicodeText';

describe('longitudes como Python (puntos de código)', () => {
  it('un emoji o una letra fuera del plano básico cuentan 1', () => {
    expect(charCount('😀'.repeat(150))).toBe(150);
    expect('😀'.repeat(150).length).toBe(300);
    expect(charCount('𝔸bc')).toBe(3);
    expect(charCount('')).toBe(0);
  });

  it('cortar no parte un emoji por la mitad', () => {
    expect(sliceChars('a😀b', 2)).toBe('a😀');
    expect(sliceChars('abc', 5)).toBe('abc');
  });

  it('el maxlength HTML nunca impide lo que el backend acepta', () => {
    // 200 caracteres de 2 unidades UTF-16 cada uno caben.
    expect(htmlMaxLength(200)).toBeGreaterThanOrEqual('😀'.repeat(200).length);
  });
});

describe('caracteres que rechaza no_control_chars (apps/core/text.py)', () => {
  const rejected = [
    '\t',
    '\n',
    '\u0000',
    '\u007f',
    '\u0085',
    '\u00ad', // guion blando (Cf)
    '\u200b', // espacio de ancho cero (Cf)
    '\u200e', // marca de izquierda a derecha (Cf)
    '\u202e', // invierte la dirección (Cf)
    '\u2028', // separador de línea (Zl)
    '\u2029', // separador de párrafo (Zp)
    '\ufeff', // BOM (Cf)
    '\ud800', // sustituto suelto (Cs)
    '\u034f', // rellenos invisibles
    '\u3164',
    '\u2800',
    '\ufe0f',
    '\u{e0100}',
    '\u{1d159}',
  ];
  it.each(rejected.map((c) => [c.codePointAt(0)?.toString(16) ?? '', c]))(
    'U+%s se detecta y se quita',
    (_, char) => {
      expect(hasControlChars(`a${char}b`)).toBe(true);
      expect(hasControlChars(stripControlChars(`a${char}b`))).toBe(false);
    },
  );

  it('se admiten letras, espacios (también el de no separación) y emojis simples', () => {
    for (const ok of ['Ñandú SA', 'a\u00a0b', 'Café 😀', "O'Brien & Co", '%_']) {
      expect(hasControlChars(ok)).toBe(false);
      expect(stripControlChars(ok)).toBe(ok);
    }
  });

  it('tabulador y saltos de línea separan palabras: pasan a ser un espacio', () => {
    expect(stripControlChars('Bata\tSL')).toBe('Bata SL');
    expect(stripControlChars('Bata\u2028SL')).toBe('Bata SL');
  });
});

describe('texto de búsqueda que se envía', () => {
  it('sin invisibles, sin espacios sobrantes y con 100 caracteres como mucho', () => {
    expect(searchTerm('  Bata\u200b ')).toBe('Bata');
    expect(searchTerm('\u200b\u00ad')).toBe('');
    expect(charCount(searchTerm('😀'.repeat(150)))).toBe(100);
    expect(searchTerm('a'.repeat(150))).toBe('a'.repeat(100));
  });
});
