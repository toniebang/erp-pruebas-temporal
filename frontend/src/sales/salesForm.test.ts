/**
 * Formulario del borrador de venta (salesForm.ts): validación de forma, fechas mal
 * escritas que nunca pasan por vacías, importes enormes exactos (sin `number`) y los
 * cuerpos que se envían al crear y al editar (solo lo que cambia).
 */
import { describe, expect, it } from 'vitest';
import {
  parseSalesInvoiceDetail,
  salesInvoiceCreateBody,
  salesInvoiceEditBody,
} from '../api/salesInvoiceContract';
import i18n from '../i18n';
import { draftSale } from '../test/salesFixtures';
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
import type { InvoiceLineValues } from '../invoicing/invoiceLineForm';

const ES = 'es-GQ';
const FR = 'fr-GQ';

function ctx(locale = ES, decimals = 0, hasDefaultAccount = true) {
  return { t: i18n.getFixedT('es'), locale, decimals, hasDefaultAccount };
}

function line(overrides: Partial<InvoiceLineValues> = {}): InvoiceLineValues {
  return {
    ...emptySalesLine(),
    description: 'Consultoría',
    quantity: '1',
    unitPrice: '1000',
    ...overrides,
  };
}

function form(overrides: Partial<SalesFormValues> = {}): SalesFormValues {
  return {
    ...emptySalesForm(),
    customerId: '1',
    customerText: 'Construcciones Malabo SA',
    lines: [line()],
    ...overrides,
  };
}

const validate = (values: SalesFormValues, c = ctx()) =>
  validateSalesForm(values, c, { withNotes: true });

describe('formulario de venta: validación', () => {
  it('un formulario correcto no tiene errores', () => {
    expect(countSalesErrors(validate(form()))).toBe(0);
  });

  it('vacío: cliente, descripción y precio; la cantidad empieza en 1', () => {
    const errors = validate(emptySalesForm());
    expect(errors.header.customer).toBe('Elige el cliente.');
    expect(errors.lines[0]?.description).toBe('Escribe la descripción de la línea.');
    expect(errors.lines[0]?.unitPrice).toBe('Escribe el precio unitario (0 si no tiene).');
  });

  it('cliente escrito pero no elegido de la lista', () => {
    const errors = validate(form({ customerId: '', customerText: 'Constru' }));
    expect(errors.header.customer).toBe('Elige un cliente de la lista.');
  });

  it.each(['issueDate', 'dueDate', 'deliveryDate'] as const)(
    'una fecha mal escrita en %s es un error, nunca «sin fecha»',
    (field) => {
      for (const text of ['31/02/2026', '2026-02-31', 'mañana', '12/2026']) {
        const errors = validate(form({ [field]: text }));
        expect(errors.header[field]).toBe(
          'Fecha no válida: escríbela como DD/MM/AAAA o elígela en el calendario.',
        );
      }
    },
  );

  it('fechas vacías son válidas (las fija el servidor al emitir)', () => {
    const errors = validate(form({ issueDate: '', dueDate: '', deliveryDate: '' }));
    expect(countSalesErrors(errors)).toBe(0);
  });

  it('vencimiento anterior a la emisión (services: before_issue)', () => {
    const errors = validate(form({ issueDate: '2026-12-10', dueDate: '2026-12-09' }));
    expect(errors.header.dueDate).toBe(
      'El vencimiento no puede ser anterior a la fecha de emisión.',
    );
    expect(
      countSalesErrors(validate(form({ issueDate: '2026-12-10', dueDate: '2026-12-10' }))),
    ).toBe(0);
  });

  it('observaciones de más de 500 caracteres o con caracteres de control', () => {
    expect(validate(form({ notes: 'a'.repeat(501) })).header.notes).toBe(
      'Como máximo 500 caracteres.',
    );
    expect(validate(form({ notes: 'hola\u0007' })).header.notes).toBe(
      'Quita los caracteres invisibles o de control.',
    );
    // Sin permiso para ver las observaciones, no se validan ni se envían.
    expect(
      validateSalesForm(form({ notes: 'a'.repeat(501) }), ctx(), { withNotes: false }).header.notes,
    ).toBeUndefined();
  });

  it('líneas: cantidad cero, descuento > 100, decimales de más y cuenta sin elegir', () => {
    const errors = validate(
      form({
        lines: [
          line({ quantity: '0' }),
          line({ discountPercent: '101' }),
          line({ quantity: '1,12345' }),
          line({ accountText: '70' }),
        ],
      }),
    );
    expect(errors.lines[0]?.quantity).toBe('La cantidad debe ser mayor que cero.');
    expect(errors.lines[1]?.discountPercent).toBe('El descuento va de 0 a 100 %.');
    expect(errors.lines[2]?.quantity).toBe('Como máximo 4 decimales.');
    expect(errors.lines[3]?.account).toBe(
      'Elige una cuenta de la lista o deja el campo vacío para la cuenta por defecto.',
    );
  });

  it('sin cuenta por defecto, cada línea necesita su cuenta', () => {
    const errors = validate(form(), ctx(ES, 0, false));
    expect(errors.lines[0]?.account).toBe(
      'Elige la cuenta de ingresos (no hay cuenta por defecto configurada).',
    );
  });

  it('más de 200 líneas', () => {
    const lines = Array.from({ length: 201 }, () => line());
    expect(validate(form({ lines })).general).toContain('Como máximo 200 líneas por factura.');
  });

  it('«1.500» en francés y en español no se lee en silencio como 1,5 ni como 1500', () => {
    const fr = validate(form({ lines: [line({ unitPrice: '1.500' })] }), ctx(FR, 2));
    const es = validate(form({ lines: [line({ unitPrice: '1,500' })] }), ctx(ES, 2));
    for (const errors of [fr, es]) {
      expect(errors.lines[0]?.unitPrice).toMatch(/^No está claro si el punto o la coma separa/);
    }
  });
});

describe('formulario de venta: importes exactos', () => {
  it('suma sin float: 0,1 + 0,2 en EUR da 0,30 exacto', () => {
    const values = form({
      lines: [line({ unitPrice: '0.1' }), line({ unitPrice: '0.2' })],
    });
    expect(liveSalesTotal(values, ES, 2)).toEqual({ total: '0.30', complete: true });
  });

  it('importes enormes exactos (más allá de 2^53) y redondeo único a la moneda', () => {
    const values = form({
      lines: [
        line({ quantity: '3', unitPrice: '333333333333.3333' }),
        line({ quantity: '1', unitPrice: '9007199254740993' }),
      ],
    });
    // 999.999.999.999,9999 → 1.000.000.000.000 XAF; 2^53 + 1 se conserva.
    expect(liveSalesTotal(values, ES, 0)).toEqual({
      total: '9008199254740993',
      complete: true,
    });
    expect(countSalesErrors(validate(values))).toBe(0);
  });

  it('el descuento se aplica una vez y redondea la mitad hacia arriba', () => {
    const values = form({
      lines: [line({ quantity: '1', unitPrice: '1001', discountPercent: '50' })],
    });
    expect(liveSalesTotal(values, ES, 0).total).toBe('501');
  });

  it('una línea por encima del máximo o un total por encima del máximo bloquean', () => {
    const huge = line({ quantity: '99999999999999', unitPrice: '9999999999999999' });
    expect(validate(form({ lines: [huge] })).lines[0]?.line).toBe(
      'El importe de la línea supera el máximo admitido.',
    );
    const big = line({ quantity: '1', unitPrice: '600000000000000000' });
    expect(validate(form({ lines: [big, big] })).general).toContain(
      'El total de la factura supera el máximo admitido.',
    );
  });

  it('línea incompleta: el total solo suma lo que se puede calcular', () => {
    const values = form({ lines: [line({ unitPrice: '500' }), line({ unitPrice: '' })] });
    expect(liveSalesTotal(values, ES, 0)).toEqual({ total: '500', complete: false });
  });
});

describe('formulario de venta: lo que se envía', () => {
  it('alta: cliente como entero, cantidades como texto, sin fechas ni notas vacías', () => {
    const values = form({
      deliveryDate: '2026-12-15',
      language: 'fr',
      lines: [
        line({ quantity: '2,5', unitPrice: '1000', discountPercent: '10' }),
        line({ accountId: '39', accountText: '701 Ventas de mercancías' }),
      ],
    });
    const body = salesInvoiceCreateBody(formToSalesInput(values, ES, true));
    expect(body).toEqual({
      customer: 1,
      delivery_date: '2026-12-15',
      language: 'fr',
      lines: [
        { description: 'Consultoría', quantity: '2.5', unit_price: '1000', discount_percent: '10' },
        { description: 'Consultoría', quantity: '1', unit_price: '1000', account: 39 },
      ],
    });
  });

  it('sin permiso de observaciones no se envían', () => {
    const body = salesInvoiceCreateBody(formToSalesInput(form({ notes: 'x' }), ES, false));
    expect(body).not.toHaveProperty('notes');
  });

  it('edición: sin cambios, cuerpo vacío; con cambios, solo lo cambiado', () => {
    const current = parseSalesInvoiceDetail(draftSale());
    const values = salesDetailToForm(current);
    expect(salesInvoiceEditBody(current, formToSalesInput(values, ES, true))).toEqual({});
    const changed = { ...values, deliveryDate: '2026-12-16', notes: 'Otra nota' };
    expect(salesInvoiceEditBody(current, formToSalesInput(changed, ES, true))).toEqual({
      delivery_date: '2026-12-16',
      notes: 'Otra nota',
    });
  });

  it('edición: una fecha vaciada va como null', () => {
    const current = parseSalesInvoiceDetail(draftSale({ due_date: '2026-12-31' }));
    const values = { ...salesDetailToForm(current), dueDate: '' };
    expect(salesInvoiceEditBody(current, formToSalesInput(values, ES, true))).toEqual({
      due_date: null,
    });
  });

  it('edición: cambiar una línea envía todas las líneas', () => {
    const current = parseSalesInvoiceDetail(draftSale());
    const values = salesDetailToForm(current);
    const lines = values.lines.map((item, index) =>
      index === 0 ? { ...item, unitPrice: '120000' } : item,
    );
    const body = salesInvoiceEditBody(current, formToSalesInput({ ...values, lines }, ES, true));
    expect(Object.keys(body)).toEqual(['lines']);
    expect(body['lines']).toHaveLength(2);
  });
});
