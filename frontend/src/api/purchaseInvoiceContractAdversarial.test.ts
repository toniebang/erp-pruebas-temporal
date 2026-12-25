/**
 * Contrato de facturas de compra frente a respuestas mal formadas o maliciosas: lo que
 * el backend nunca envía (importes en número o negativos, ids no positivos, estados
 * desconocidos, avisos que no son texto, cuadres incoherentes) debe ser un
 * `ContractError`, no datos que se muestran.
 *
 * Las pruebas `it.fails` documentan defectos reales (ver el comentario de cada una).
 */
import { describe, expect, it } from 'vitest';
import { draftInvoice, registeredInvoice } from '../test/purchaseFixtures';
import { ContractError } from './contract';
import {
  canonicalDecimal,
  parsePurchaseErrors,
  parsePurchaseInvoiceDetail,
  parsePurchaseInvoiceSummary,
  parsePurchaseInvoiceWrite,
  parsePurchasingSettings,
  parseReceivedInvoicesBook,
} from './purchaseInvoiceContract';
import { fullSettings } from '../test/fakePurchases';

const rejects = (fn: () => unknown) => expect(fn).toThrow(ContractError);

function book(overrides: Record<string, unknown> = {}, check: Record<string, unknown> = {}) {
  return {
    notice: 'x',
    date_from: '2026-01-01',
    date_to: '2026-12-11',
    currency: 'XAF',
    last_posting_number: 3,
    last_registration_number: 3,
    generated_at: '2026-12-11T10:00:00Z',
    count: 0,
    page: 1,
    page_size: 100,
    num_pages: 1,
    totals: { count: 0, base: '0', total: '0' },
    out_of_date_order: { count: 0, notice: null },
    ledger_check: {
      book_total: '150000',
      invoice_entries_credit: '150000',
      difference: '0',
      balanced: true,
      journal_code: 'CO',
      manual_movements: {
        journal_codes: [],
        count: 0,
        debit_total: '0',
        credit_total: '0',
        net: '0',
        truncated: false,
        results: [],
      },
      ...check,
    },
    results: [],
    ...overrides,
  };
}

describe('contrato de compras: tipos y formatos inválidos se rechazan', () => {
  it('importes como number (también en las líneas) son error de contrato', () => {
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), supplier_total: 150000 }));
    const lines = draftInvoice().lines.map((l, i) => (i === 0 ? { ...l, amount: 100000 } : l));
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), lines }));
    const q = draftInvoice().lines.map((l) => ({ ...l, quantity: 1 }));
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), lines: q }));
  });

  it('importes en notación científica, con coma, con espacios, NaN o Infinity: error', () => {
    for (const bad of ['1e5', '1,5', ' 150000', '150000 ', 'NaN', 'Infinity', '', '+5', '.5']) {
      rejects(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), total: bad }));
    }
  });

  it('ids: 0, negativos, decimales, texto, booleanos y enteros no seguros se rechazan', () => {
    for (const bad of [0, -1, 1.5, '501', true, null, 2 ** 53, Number.NaN]) {
      rejects(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), id: bad }));
      rejects(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), supplier: bad }));
    }
    const lines = draftInvoice().lines.map((l) => ({ ...l, account: -21 }));
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), lines }));
  });

  it('estados desconocidos o con otra grafía: error', () => {
    for (const bad of ['DRAFT', 'Registered', 'cancelled', '', null, 1]) {
      rejects(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), status: bad }));
    }
  });

  it('registrada sin número, con número mal formado o con asiento sin su número: error', () => {
    rejects(() => parsePurchaseInvoiceSummary({ ...registeredInvoice(), number: null }));
    rejects(() => parsePurchaseInvoiceSummary({ ...registeredInvoice(), number: 'FC-26-1' }));
    rejects(() =>
      parsePurchaseInvoiceSummary({ ...registeredInvoice(), journal_entry_number: null }),
    );
    rejects(() => parsePurchaseInvoiceSummary({ ...registeredInvoice(), registration_date: null }));
    rejects(() =>
      parsePurchaseInvoiceSummary({ ...registeredInvoice(), supplier_data_is_snapshot: false }),
    );
  });

  it('fechas con hora o en otro formato: error', () => {
    for (const bad of ['2026-12-05T00:00:00Z', '05/12/2026', '2026-1-5', '']) {
      rejects(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), supplier_invoice_date: bad }));
    }
  });

  // DEFECTO (BAJA): requireDate (contract.ts:247) solo comprueba la forma AAAA-MM-DD con
  // ISO_DATE; acepta días y meses que no existen. Afecta a todos los contratos.
  it('fechas imposibles (30 de febrero, mes 13): error', () => {
    for (const bad of ['2026-02-30', '2026-13-01', '2026-00-10']) {
      rejects(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), supplier_invoice_date: bad }));
    }
  });

  it('avisos: número, objeto, null dentro de la lista o lista que no es lista: error', () => {
    for (const bad of [[1], [{ text: 'x' }], [null], 'aviso', { 0: 'a' }]) {
      rejects(() => parsePurchaseInvoiceWrite({ ...draftInvoice(), warnings: bad }));
    }
  });

  it('líneas: no lista, numeración que empieza en 0 o con huecos: error', () => {
    const [a, b] = draftInvoice().lines;
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), lines: {} }));
    rejects(() =>
      parsePurchaseInvoiceDetail({
        ...draftInvoice(),
        lines: [
          { ...a, line_no: 0 },
          { ...b, line_no: 1 },
        ],
      }),
    );
    rejects(() =>
      parsePurchaseInvoiceDetail({ ...draftInvoice(), lines: [a, { ...b, line_no: 3 }] }),
    );
  });

  it('configuración: prefijos de gasto que no empiezan por 6 o no son texto: error', () => {
    for (const bad of [['7'], [6], ['6'], ['60a']]) {
      rejects(() => parsePurchasingSettings({ ...fullSettings(), extra_expense_prefixes: bad }));
    }
  });
});

describe('contrato de compras: importes imposibles para una factura de compra', () => {
  // DEFECTO (MEDIA): requireDecimal (contract.ts:729) admite el signo «-» y el contrato
  // de compras no exige importes no negativos. El backend nunca envía un total, una
  // base, una cantidad o un importe de línea negativos (purchase_services.py rechaza
  // cantidad ≤ 0, precio < 0 y descuento < 0); una respuesta así se muestra como válida.
  it('total, base o importe de línea negativos se rechazan', () => {
    rejects(() =>
      parsePurchaseInvoiceSummary({ ...draftInvoice(), total: '-150000', supplier_total: '-1' }),
    );
    const lines = draftInvoice().lines.map((l) => ({ ...l, amount: '-1', quantity: '-1' }));
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), lines }));
  });

  // DEFECTO (BAJA): el detalle no comprueba que `total` sea la suma de los importes de
  // las líneas (el backend lo garantiza: total = Σ amount). Con una respuesta
  // incoherente, el diálogo de registro muestra un asiento descuadrado (ver
  // PurchaseInvoicesAdversarial.test.tsx).
  it('detalle con total distinto de la suma de las líneas: error', () => {
    rejects(() =>
      parsePurchaseInvoiceDetail({ ...draftInvoice(), total: '150001', supplier_total: '150001' }),
    );
  });

  // DEFECTO (BAJA): descuento de línea por encima de 100 % aceptado.
  it('descuento de línea por encima de 100 %: error', () => {
    const lines = draftInvoice().lines.map((l) => ({ ...l, discount_percent: '150' }));
    rejects(() => parsePurchaseInvoiceDetail({ ...draftInvoice(), lines }));
  });
});

describe('contrato de compras: libro de recibidas', () => {
  it('balanced=true con diferencia distinta de cero, o false con diferencia cero: error', () => {
    rejects(() => parseReceivedInvoicesBook(book({}, { difference: '0.01' })));
    rejects(() => parseReceivedInvoicesBook(book({}, { difference: '0', balanced: false })));
    expect(parseReceivedInvoicesBook(book({}, { difference: '-0.00' })).ledgerCheck.balanced).toBe(
      true,
    );
  });

  it('descuadre coherente (diferencia ≠ 0, balanced false) se acepta tal cual', () => {
    const parsed = parseReceivedInvoicesBook(
      book(
        {},
        {
          book_total: '150000',
          invoice_entries_credit: '155000',
          difference: '-5000',
          balanced: false,
        },
      ),
    );
    expect(parsed.ledgerCheck).toMatchObject({ balanced: false, difference: '-5000' });
  });

  // DEFECTO (MEDIA): parseReceivedInvoicesBook (purchaseInvoiceContract.ts, «Cuadre
  // incoherente») solo compara `balanced` con `difference`, no que `difference` sea
  // book_total − invoice_entries_credit (purchase_reports.py:149). Una respuesta con
  // totales distintos pero difference «0» y balanced true se muestra como «El libro
  // cuadra con la contabilidad».
  it('diferencia que no es book_total − invoice_entries_credit: error', () => {
    rejects(() =>
      parseReceivedInvoicesBook(
        book({}, { book_total: '150000', invoice_entries_credit: '100000' }),
      ),
    );
  });

  it('contadores e importes del libro en número o texto equivocado: error', () => {
    rejects(() =>
      parseReceivedInvoicesBook(book({ totals: { count: '0', base: '0', total: '0' } })),
    );
    rejects(() => parseReceivedInvoicesBook(book({ totals: { count: 0, base: 0, total: '0' } })));
    rejects(() =>
      parseReceivedInvoicesBook(book({ out_of_date_order: { count: 1.5, notice: null } })),
    );
    rejects(() => parseReceivedInvoicesBook(book({}, { book_total: 150000 })));
  });

  it('fila del libro sin número FC o con out_of_date_order que no es booleano: error', () => {
    const row = {
      id: 500,
      number: 'FC-2026-000001',
      supplier_invoice_number: 'DB-2026-10',
      supplier_invoice_date: '2026-11-20',
      registration_date: '2026-11-20',
      due_date: '2026-12-20',
      supplier: 2,
      supplier_name: 'Distribuciones Bata SL',
      supplier_tax_id: 'GQ654321',
      base: '150000',
      total: '150000',
      supplier_total: '150000',
      journal_entry: 77,
      journal_entry_number: 'CO-2026-000001',
      out_of_date_order: false,
    };
    expect(parseReceivedInvoicesBook(book({ results: [row] })).rows).toHaveLength(1);
    rejects(() => parseReceivedInvoicesBook(book({ results: [{ ...row, number: null }] })));
    rejects(() =>
      parseReceivedInvoicesBook(book({ results: [{ ...row, out_of_date_order: 'true' }] })),
    );
    rejects(() => parseReceivedInvoicesBook(book({ results: [{ ...row, base: 150000 }] })));
  });
});

describe('contrato de compras: errores del servidor maliciosos', () => {
  it('índices de línea negativos, no enteros o de texto en «lines» se ignoran', () => {
    const errors = parsePurchaseErrors({
      lines: { '-1': { quantity: ['x'] }, '1.5': { quantity: ['y'] }, abc: { quantity: ['z'] } },
      __proto__: ['contaminado'],
    });
    expect(errors.lines).toEqual({});
    expect(Object.prototype).not.toHaveProperty('contaminado');
  });

  // DEFECTO (BAJA): placeDetail (purchaseInvoiceContract.ts, LINE_MESSAGE) convierte
  // «Línea 0: …» en el índice −1; generalMessages (PurchaseInvoiceFormPage.tsx:511) solo
  // muestra índices ≥ número de líneas, así que el mensaje no se ve en ningún sitio.
  it('«Línea 0: …» en detail no se coloca en un índice negativo (se perdería)', () => {
    const errors = parsePurchaseErrors({ detail: 'Línea 0: la cantidad no vale.' });
    expect(errors.lines[-1]).toBeUndefined();
  });

  it('mensajes que no son texto se ignoran (no se muestran como «[object Object]»)', () => {
    const errors = parsePurchaseErrors({ supplier_total: [{ a: 1 }, 5, 'Mensaje'] });
    expect(errors.header.supplierTotal).toBe('Mensaje');
  });

  it('canonicalDecimal: ceros sobrantes fuera sin pasar por number', () => {
    expect(canonicalDecimal('000150000.0000')).toBe('150000');
    expect(canonicalDecimal('0.5000')).toBe('0.5');
    expect(canonicalDecimal('12345678901234567890.1200')).toBe('12345678901234567890.12');
  });
});
