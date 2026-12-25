/**
 * Pruebas de ataque de la lógica del formulario de venta (salesForm.ts e
 * invoicing/invoiceLineForm.ts): importes y cantidades enormes, negativos, con decimales
 * de más o escritos en el formato de otro idioma; 200 líneas y la 201; descuentos en sus
 * límites; fechas mal escritas en los campos opcionales; textos con caracteres de
 * control, invisibles, HTML o demasiado largos; edición que solo envía lo que cambia; y
 * propiedades: el total en vivo es la suma exacta de las líneas y lo enviado no depende
 * del idioma de la interfaz.
 */
import { describe, expect, it } from 'vitest';
import {
  parseSalesInvoiceDetail,
  salesInvoiceCreateBody,
  salesInvoiceEditBody,
} from '../api/salesInvoiceContract';
import { compareDecimals, sumDecimals } from '../format/decimalMath';
import i18n from '../i18n';
import { type InvoiceLineValues, liveLineAmount, MAX_AMOUNT } from '../invoicing/invoiceLineForm';
import { draftSale, line as rawLine } from '../test/salesFixtures';
import {
  countSalesErrors,
  emptySalesForm,
  emptySalesLine,
  formToSalesInput,
  liveSalesTotal,
  salesDetailToForm,
  type SalesFormValues,
  validateSalesForm,
} from './salesForm';

const ES = 'es-GQ';
const FR = 'fr-GQ';
const EN = 'en-GB';
const LOCALES = [ES, FR, EN];

const ctx = (locale = ES, decimals = 0, hasDefaultAccount = true) => ({
  t: i18n.getFixedT('es'),
  locale,
  decimals,
  hasDefaultAccount,
});

const line = (overrides: Partial<InvoiceLineValues> = {}): InvoiceLineValues => ({
  ...emptySalesLine(),
  description: 'Consultoría',
  quantity: '1',
  unitPrice: '1000',
  ...overrides,
});

const form = (overrides: Partial<SalesFormValues> = {}): SalesFormValues => ({
  ...emptySalesForm(),
  customerId: '1',
  customerText: 'Construcciones Malabo SA',
  lines: [line()],
  ...overrides,
});

const validate = (values: SalesFormValues, c = ctx()) =>
  validateSalesForm(values, c, { withNotes: true });

const lineErrors = (overrides: Partial<InvoiceLineValues>, c = ctx()) =>
  validate(form({ lines: [line(overrides)] }), c).lines[0] ?? {};

/** Generador pseudoaleatorio con semilla (reproducible). */
function rng(seed: number) {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 2 ** 32;
  };
}

function digits(random: () => number, count: number): string {
  let out = String(1 + Math.floor(random() * 9));
  for (let i = 1; i < count; i += 1) out += String(Math.floor(random() * 10));
  return out;
}

/** Parte decimal canónica: sin ceros finales (como la guarda el formulario). */
function fraction(random: () => number, count: number): string {
  return digits(random, count).split('').reverse().join('');
}

describe('ataque al formulario de venta: importes y cantidades', () => {
  it('cantidad y precio negativos (también con el signo menos tipográfico) son error', () => {
    for (const text of ['-1', '−1', '-0,5', '- 3']) {
      expect(lineErrors({ quantity: text }).quantity).toBe(
        'Escribe solo cifras y, si hace falta, una coma decimal.',
      );
      expect(lineErrors({ unitPrice: text }).unitPrice).toBe(
        'Escribe solo cifras y, si hace falta, una coma decimal.',
      );
    }
  });

  it('cantidad cero en todas sus formas es error; precio cero es válido', () => {
    for (const text of ['0', '0,0000', '0.0', '000']) {
      expect(lineErrors({ quantity: text }).quantity).toBe('La cantidad debe ser mayor que cero.');
    }
    expect(lineErrors({ unitPrice: '0' })).toEqual({});
  });

  it('cantidad mínima 0,0001 vale; 0,00001 tiene decimales de más', () => {
    expect(lineErrors({ quantity: '0,0001' })).toEqual({});
    expect(lineErrors({ quantity: '0,00001' }).quantity).toBe('Como máximo 4 decimales.');
    expect(lineErrors({ unitPrice: '1,00001' }).unitPrice).toBe('Como máximo 4 decimales.');
  });

  it('ceros a la derecha no cuentan como decimales («1,50000» = 1,5)', () => {
    expect(lineErrors({ quantity: '1,50000' })).toEqual({});
  });

  it('cantidad con 15 cifras enteras y precio con 17: «demasiado grande»', () => {
    expect(lineErrors({ quantity: '1'.repeat(15) }).quantity).toBe(
      'El número es demasiado grande.',
    );
    expect(lineErrors({ unitPrice: '1'.repeat(17) }).unitPrice).toBe(
      'El número es demasiado grande.',
    );
    // 14 y 16 cifras: el límite exacto se admite (si la línea no pasa del máximo).
    expect(lineErrors({ quantity: '1'.repeat(14), unitPrice: '1' })).toEqual({});
    expect(lineErrors({ unitPrice: '1'.repeat(16) })).toEqual({});
  });

  it('19 cifras: demasiado grande, nunca se trunca ni pasa a notación científica', () => {
    expect(lineErrors({ unitPrice: '1234567890123456789' }).unitPrice).toBe(
      'El número es demasiado grande.',
    );
    expect(lineErrors({ unitPrice: '1e18' }).unitPrice).toBe(
      'Escribe solo cifras y, si hace falta, una coma decimal.',
    );
  });

  it('importe de línea justo en el máximo vale; una unidad más no', () => {
    // EUR: 999.999.999.999.999.999,99 exacto (2 decimales).
    const at = lineErrors({ quantity: '1', unitPrice: '9999999999999999,99' }, ctx(ES, 2));
    expect(at).toEqual({});
    const over = validate(
      form({
        lines: [line({ quantity: '101', unitPrice: '9999999999999999,9999' })],
      }),
      ctx(ES, 2),
    );
    expect(over.lines[0]?.line).toBe('El importe de la línea supera el máximo admitido.');
  });

  it('suma de líneas en el máximo vale; un céntimo más bloquea por el total', () => {
    // 2 × 499.999.999.999.999.999,99 = 999.999.999.999.999.999,98: por debajo del máximo.
    const halfLine = () => line({ unitPrice: '4999999999999999,9999', quantity: '100' });
    const values = form({ lines: [halfLine(), halfLine()] });
    expect(liveSalesTotal(values, ES, 2).total).toBe('999999999999999999.98');
    expect(compareDecimals(liveSalesTotal(values, ES, 2).total, MAX_AMOUNT)).toBeLessThan(0);
    expect(validate(values, ctx(ES, 2)).general).toEqual([]);
    const over = validate(
      form({
        lines: [
          line({ quantity: '100', unitPrice: '5000000000000000' }),
          line({ quantity: '100', unitPrice: '5000000000000000' }),
        ],
      }),
      ctx(ES, 2),
    );
    expect(over.general).toContain('El total de la factura supera el máximo admitido.');
  });

  it('texto, letras, varios separadores o espacios raros: error de formato, no se envía', () => {
    for (const text of ['abc', '1,2,3', '1..5', '12a', '½', '١٢٣', '0x10', 'Infinity', 'NaN']) {
      expect(lineErrors({ unitPrice: text }).unitPrice).toBeDefined();
    }
  });

  it('cada idioma lee su formato; el ambiguo se rechaza en todos', () => {
    // Español: miles con punto; francés: espacio (también el fino); inglés: coma.
    expect(liveSalesTotal(form({ lines: [line({ unitPrice: '1.500.000' })] }), ES, 0).total).toBe(
      '1500000',
    );
    expect(liveSalesTotal(form({ lines: [line({ unitPrice: '1 500 000' })] }), FR, 0).total).toBe(
      '1500000',
    );
    expect(liveSalesTotal(form({ lines: [line({ unitPrice: '1,500,000' })] }), EN, 0).total).toBe(
      '1500000',
    );
    for (const locale of LOCALES) {
      for (const text of ['1.000', '1,000', '0.500', '0,500']) {
        expect(lineErrors({ unitPrice: text }, ctx(locale, 2)).unitPrice).toBe(
          'No está claro si el punto o la coma separa miles o decimales: escribe el número sin separadores de miles (por ejemplo 1500 o 1500,5).',
        );
      }
    }
  });

  it('formato de otro idioma («1,500,000» en español): no se envía como otro número', () => {
    const errors = lineErrors({ unitPrice: '1,500,000' }, ctx(ES, 0));
    expect(errors.unitPrice).toBeDefined();
    expect(liveLineAmount(line({ unitPrice: '1,500,000' }), ES, 0)).toBeNull();
  });
});

describe('ataque al formulario de venta: descuentos en los límites', () => {
  it.each([
    ['0', '1000'],
    ['0,01', '1000'],
    ['50', '500'],
    ['99,99', '0'],
    ['100', '0'],
    ['100,00', '0'],
  ])('descuento %s %% es válido (importe %s XAF)', (discount, amount) => {
    const values = form({ lines: [line({ discountPercent: discount })] });
    expect(countSalesErrors(validate(values))).toBe(0);
    expect(liveSalesTotal(values, ES, 0).total).toBe(amount);
  });

  it.each(['100,01', '101', '1000', '-1', '-0', '50,001', 'abc'])(
    'descuento %s es error y la línea no suma',
    (discount) => {
      expect(lineErrors({ discountPercent: discount }).discountPercent).toBeDefined();
      expect(liveLineAmount(line({ discountPercent: discount }), ES, 0)).toBeNull();
    },
  );

  it('un descuento vacío o del 0 % no se envía (el backend toma 0); uno real sí', () => {
    for (const discount of ['', '0', '0,00']) {
      const body = salesInvoiceCreateBody(
        formToSalesInput(form({ lines: [line({ discountPercent: discount })] }), ES, true),
      );
      expect((body['lines'] as Record<string, unknown>[])[0]).not.toHaveProperty(
        'discount_percent',
      );
    }
    const body = salesInvoiceCreateBody(
      formToSalesInput(form({ lines: [line({ discountPercent: '0,01' })] }), ES, true),
    );
    expect((body['lines'] as Record<string, unknown>[])[0]).toHaveProperty(
      'discount_percent',
      '0.01',
    );
  });
});

describe('ataque al formulario de venta: 200 líneas', () => {
  it('200 líneas exactas son válidas; la 201 no', () => {
    const ok = Array.from({ length: 200 }, () => line());
    expect(validate(form({ lines: ok })).general).toEqual([]);
    const over = [...ok, line()];
    expect(validate(form({ lines: over })).general).toEqual([
      'Como máximo 200 líneas por factura.',
    ]);
  });

  it('200 líneas enormes: el total es exacto y el máximo se comprueba sobre la suma', () => {
    const lines = Array.from({ length: 200 }, () => line({ unitPrice: '9999999999999999' }));
    expect(liveSalesTotal(form({ lines }), ES, 0).total).toBe('1999999999999999800');
    expect(validate(form({ lines })).general).toContain(
      'El total de la factura supera el máximo admitido.',
    );
  });
});

describe('ataque al formulario de venta: fechas', () => {
  const bad = [
    '2026-13-01',
    '2026-00-10',
    '2026-02-29',
    '2026-04-31',
    '0000-01-01',
    '26-12-17',
    '2026-12-17T00:00',
    ' 2026-12-17',
    '2026/12/17',
    '17/12/2026',
    '20261217',
    'null',
    'undefined',
  ];

  it.each(['issueDate', 'dueDate', 'deliveryDate'] as const)(
    'en %s, todo lo que no es una fecha real es error (nunca «sin fecha»)',
    (field) => {
      for (const text of bad) {
        expect(validate(form({ [field]: text })).header[field]).toBe(
          'Fecha no válida: escríbela como DD/MM/AAAA o elígela en el calendario.',
        );
      }
    },
  );

  it('29 de febrero de un año bisiesto es válido', () => {
    expect(countSalesErrors(validate(form({ deliveryDate: '2028-02-29' })))).toBe(0);
  });

  it('si la emisión está mal escrita no se compara el vencimiento (un solo error)', () => {
    const errors = validate(form({ issueDate: '2026-02-31', dueDate: '2026-01-01' }));
    expect(errors.header.issueDate).toBeDefined();
    expect(errors.header.dueDate).toBeUndefined();
  });

  it('vencimiento sin emisión: no se compara (lo decide el servidor al emitir)', () => {
    expect(countSalesErrors(validate(form({ dueDate: '2000-01-01' })))).toBe(0);
  });
});

describe('ataque al formulario de venta: textos', () => {
  const CONTROL = 'Quita los caracteres invisibles o de control.';

  it.each([
    ['NUL', 'a\u0000b'],
    ['tabulador', 'a\tb'],
    ['salto de línea', 'a\nb'],
    ['espacio de anchura cero', 'a​b'],
    ['marca bidi RLO', '‮factura'],
    ['aislamiento bidi', 'a⁦b⁩'],
    ['separador de línea', 'a b'],
    ['BOM en medio', 'a﻿b'],
    ['relleno Hangul', 'aㅤb'],
    ['selector de variante', 'a️b'],
  ])('descripción con %s: error de control', (_name, text) => {
    expect(lineErrors({ description: text }).description).toBe(CONTROL);
    expect(validate(form({ notes: text })).header.notes).toBe(CONTROL);
  });

  it('descripción solo de espacios: obligatoria', () => {
    expect(lineErrors({ description: '   ' }).description).toBe(
      'Escribe la descripción de la línea.',
    );
  });

  it('HTML y comillas se admiten como texto y se envían tal cual (sin escapar ni quitar)', () => {
    const html = '<img src=x onerror=alert(1)> "Obra" & <b>Malabo</b>';
    const values = form({ notes: html, lines: [line({ description: html })] });
    expect(countSalesErrors(validate(values))).toBe(0);
    const body = salesInvoiceCreateBody(formToSalesInput(values, ES, true));
    expect(body['notes']).toBe(html);
    expect((body['lines'] as { description: string }[])[0]?.description).toBe(html);
  });

  it('descripción de 255 caracteres vale; 256 no; los emojis cuentan como uno (Python)', () => {
    expect(lineErrors({ description: 'a'.repeat(255) })).toEqual({});
    expect(lineErrors({ description: 'a'.repeat(256) }).description).toBe(
      'Como máximo 255 caracteres.',
    );
    // 255 emojis = 510 unidades UTF-16, pero 255 caracteres para el backend.
    expect(lineErrors({ description: '😀'.repeat(255) })).toEqual({});
    expect(lineErrors({ description: '😀'.repeat(256) }).description).toBe(
      'Como máximo 255 caracteres.',
    );
  });

  it('observaciones de 500 caracteres valen; 501 no', () => {
    expect(validate(form({ notes: 'n'.repeat(500) })).header.notes).toBeUndefined();
    expect(validate(form({ notes: '😀'.repeat(500) })).header.notes).toBeUndefined();
    expect(validate(form({ notes: 'n'.repeat(501) })).header.notes).toBe(
      'Como máximo 500 caracteres.',
    );
  });

  it('se envían recortadas: descripción y observaciones sin espacios de los extremos', () => {
    const values = form({ notes: '  nota  ', lines: [line({ description: '  Obra  ' })] });
    const body = salesInvoiceCreateBody(formToSalesInput(values, ES, true));
    expect(body['notes']).toBe('nota');
    expect((body['lines'] as { description: string }[])[0]?.description).toBe('Obra');
  });

  it('observaciones de 500 caracteres más espacios finales: el backend las recorta y las admite', () => {
    // DRF CharField recorta antes de comprobar la longitud; el navegador no debe
    // rechazar lo que el servidor admite.
    expect(validate(form({ notes: `${'n'.repeat(500)}  ` })).header.notes).toBeUndefined();
  });

  it('observaciones solo de espacios: no se envían al crear', () => {
    const body = salesInvoiceCreateBody(formToSalesInput(form({ notes: '   ' }), ES, true));
    expect(body).not.toHaveProperty('notes');
  });
});

describe('ataque al formulario de venta: edición que solo envía lo que cambia', () => {
  const current = parseSalesInvoiceDetail(
    draftSale({
      due_date: '2026-12-31',
      lines: [
        rawLine(1, '150000', {
          quantity: '1.5000',
          unit_price: '100000.0000',
          discount_percent: '0.00',
        }),
      ],
      total: '150000',
    }),
  );
  const base = salesDetailToForm(current);
  const body = (values: SalesFormValues, locale = ES) =>
    salesInvoiceEditBody(current, formToSalesInput(values, locale, true));

  it('el borrador cargado tal cual no cambia nada en ningún idioma', () => {
    for (const locale of LOCALES) expect(body(base, locale)).toEqual({});
  });

  it('reescribir la misma cantidad con otro formato («1,5000») no cuenta como cambio', () => {
    const lines = base.lines.map((l) => ({ ...l, quantity: '1,5000' }));
    expect(body({ ...base, lines })).toEqual({});
  });

  it('escribir 0 en el descuento de una línea sin descuento no cuenta como cambio', () => {
    const lines = base.lines.map((l) => ({ ...l, discountPercent: '0' }));
    expect(body({ ...base, lines })).toEqual({});
  });

  it('observaciones con espacios añadidos a los extremos: sin cambio', () => {
    expect(body({ ...base, notes: `  ${base.notes}  ` })).toEqual({});
  });

  it('solo el idioma: solo `language`', () => {
    expect(body({ ...base, language: 'en' })).toEqual({ language: 'en' });
  });

  it('cambiar el cliente: solo `customer` como entero', () => {
    expect(body({ ...base, customerId: '3', customerText: 'Otro' })).toEqual({ customer: 3 });
  });

  it('vaciar las observaciones envía «» (no se pierde el borrado)', () => {
    expect(body({ ...base, notes: '' })).toEqual({ notes: '' });
  });

  it('el lector de observaciones ausente (sin permiso) no envía `notes` nunca', () => {
    expect(
      salesInvoiceEditBody(current, formToSalesInput({ ...base, notes: 'x' }, ES, false)),
    ).toEqual({});
  });
});

describe('propiedades del formulario de venta', () => {
  it('el total en vivo es la suma exacta de los importes de cada línea (500 casos)', () => {
    const random = rng(20261217);
    for (let n = 0; n < 500; n += 1) {
      const decimals = random() < 0.5 ? 0 : 2;
      const lines = Array.from({ length: 1 + Math.floor(random() * 6) }, () =>
        line({
          quantity: `${digits(random, 1 + Math.floor(random() * 6))}.${fraction(random, 1 + Math.floor(random() * 3))}`,
          unitPrice: `${digits(random, 1 + Math.floor(random() * 10))}.${fraction(random, 1 + Math.floor(random() * 3))}`,
          discountPercent: String(Math.floor(random() * 101)),
        }),
      );
      const values = form({ lines });
      const amounts = lines.map((l) => liveLineAmount(l, ES, decimals));
      expect(amounts.every((a) => a !== null)).toBe(true);
      const total = liveSalesTotal(values, ES, decimals);
      expect(total.complete).toBe(true);
      expect(total.total).toBe(sumDecimals(amounts as string[]));
      // Ningún importe es negativo ni tiene más decimales que la moneda.
      for (const amount of amounts as string[]) {
        expect(compareDecimals(amount, '0')).toBeGreaterThanOrEqual(0);
        expect((amount.split('.')[1] ?? '').length).toBe(decimals);
      }
    }
  });

  it('lo que se envía no depende del idioma de la interfaz (valores canónicos)', () => {
    const random = rng(42);
    for (let n = 0; n < 300; n += 1) {
      const values = form({
        lines: [
          line({
            quantity: `${digits(random, 1 + Math.floor(random() * 5))}.${fraction(random, 2)}`,
            unitPrice: digits(random, 1 + Math.floor(random() * 12)),
            discountPercent: `${String(Math.floor(random() * 100))}.5`,
          }),
        ],
      });
      const bodies = LOCALES.map((locale) =>
        JSON.stringify(salesInvoiceCreateBody(formToSalesInput(values, locale, true))),
      );
      expect(new Set(bodies).size).toBe(1);
    }
  });

  it('el descuento nunca hace subir el importe y el 100 % lo deja en cero', () => {
    const random = rng(7);
    for (let n = 0; n < 300; n += 1) {
      const quantity = digits(random, 1 + Math.floor(random() * 5));
      const unitPrice = digits(random, 1 + Math.floor(random() * 8));
      const full = liveLineAmount(line({ quantity, unitPrice }), ES, 0) ?? '';
      const discount = `${String(Math.floor(random() * 100))}.${fraction(random, 2)}`;
      const discounted =
        liveLineAmount(line({ quantity, unitPrice, discountPercent: discount }), ES, 0) ?? '';
      expect(compareDecimals(discounted, full)).toBeLessThanOrEqual(0);
      expect(liveLineAmount(line({ quantity, unitPrice, discountPercent: '100' }), ES, 0)).toBe(
        '0',
      );
    }
  });
});
