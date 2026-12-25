/**
 * Contrato de facturas de compra frente al backend: parseo estricto, cuerpos de
 * escritura, colocación de errores y paridad de constantes y reglas con Python.
 */
import { describe, expect, it } from 'vitest';
import modelsPyRaw from '../../../backend/apps/invoicing/purchase_models.py?raw';
import servicesPyRaw from '../../../backend/apps/invoicing/purchase_services.py?raw';
import serializersPyRaw from '../../../backend/apps/invoicing/purchase_serializers.py?raw';
import viewsPyRaw from '../../../backend/apps/invoicing/purchase_views.py?raw';
import { fullSettings } from '../test/fakePurchases';
import { draftInvoice, registeredInvoice } from '../test/purchaseFixtures';
import { ContractError } from './contract';
import {
  DEFAULT_EXPENSE_PREFIXES,
  EXCLUDED_EXPENSE_PREFIXES,
  expenseAccountAllowed,
  MAX_PURCHASE_INVOICE_LINES,
  missingPurchasingSettings,
  parsePurchaseErrors,
  parsePurchaseInvoiceDetail,
  parsePurchaseInvoiceSummary,
  parsePurchaseInvoiceWrite,
  parsePurchasingSettings,
  parseReceivedInvoicesBook,
  PURCHASE_DETAIL_HEADER_PREFIXES,
  PURCHASE_DETAIL_LINE_PREFIXES,
  PURCHASE_NOTES_MAX_LENGTH,
  purchaseInvoiceCreateBody,
  purchaseInvoiceEditBody,
  purchaseInvoiceListParams,
  type PurchaseInvoiceInput,
  SUPPLIER_NUMBER_MAX_LENGTH,
} from './purchaseInvoiceContract';

const lf = (text: string) => text.replace(/\r\n/g, '\n');
const modelsPy = lf(modelsPyRaw);
const servicesPy = lf(servicesPyRaw);
const serializersPy = lf(serializersPyRaw);
const viewsPy = lf(viewsPyRaw);

function input(overrides: Partial<PurchaseInvoiceInput> = {}): PurchaseInvoiceInput {
  return {
    supplierId: '2',
    supplierInvoiceNumber: 'DB-2026-77',
    supplierInvoiceDate: '2026-12-05',
    registrationDate: '',
    dueDate: '',
    supplierTotal: '150000',
    notes: 'Pedido urgente',
    lines: [
      {
        description: 'Mercadería 1',
        quantity: '1',
        unitPrice: '100000',
        discountPercent: '',
        accountId: '21',
      },
      {
        description: 'Mercadería 2',
        quantity: '1',
        unitPrice: '50000',
        discountPercent: '',
        accountId: '24',
      },
    ],
    ...overrides,
  };
}

describe('parseo de facturas de compra', () => {
  it('lee un borrador y una registrada', () => {
    const draft = parsePurchaseInvoiceDetail(draftInvoice());
    expect(draft).toMatchObject({
      id: '501',
      status: 'draft',
      number: null,
      total: '150000',
      supplierTotal: '150000',
      notes: 'Pedido urgente',
    });
    expect(draft.lines[1]).toMatchObject({ accountCode: '628', amount: '50000' });
    const registered = parsePurchaseInvoiceDetail(registeredInvoice());
    expect(registered).toMatchObject({
      number: 'FC-2026-000001',
      journalEntryId: '77',
      journalEntryNumber: 'CO-2026-000001',
    });
  });

  it('el lector: sin observaciones, dirección ni emails (null)', () => {
    const hidden = ['notes', 'supplier_address', 'created_by_email', 'registered_by_email'];
    const raw = Object.fromEntries(
      Object.entries(draftInvoice()).filter(([key]) => !hidden.includes(key)),
    );
    const invoice = parsePurchaseInvoiceDetail(raw);
    expect(invoice.notes).toBeNull();
    expect(invoice.supplierAddress).toBeNull();
    expect(invoice.createdByEmail).toBeNull();
  });

  it('rechaza estados incoherentes, ids de texto, importes en número y líneas mal numeradas', () => {
    expect(() =>
      parsePurchaseInvoiceSummary({ ...draftInvoice(), number: 'FC-2026-000009' }),
    ).toThrow(ContractError);
    expect(() =>
      parsePurchaseInvoiceSummary({ ...registeredInvoice(), journal_entry: null }),
    ).toThrow(ContractError);
    expect(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), id: '501' })).toThrow(
      ContractError,
    );
    expect(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), total: 150000 })).toThrow(
      ContractError,
    );
    expect(() => parsePurchaseInvoiceSummary({ ...draftInvoice(), status: 'void' })).toThrow(
      ContractError,
    );
    const lines = draftInvoice().lines;
    expect(() =>
      parsePurchaseInvoiceDetail({ ...draftInvoice(), lines: [lines[1], lines[0]] }),
    ).toThrow(ContractError);
  });

  it('avisos: lista de textos; otra cosa es un error de contrato', () => {
    expect(parsePurchaseInvoiceWrite({ ...draftInvoice(), warnings: ['a'] }).warnings).toEqual([
      'a',
    ]);
    expect(() => parsePurchaseInvoiceWrite({ ...draftInvoice(), warnings: [1] })).toThrow(
      ContractError,
    );
  });

  it('configuración de compras: falta el diario o la cuenta de proveedores', () => {
    expect(missingPurchasingSettings(parsePurchasingSettings(fullSettings()))).toBe(false);
    expect(
      missingPurchasingSettings(
        parsePurchasingSettings({ ...fullSettings(), purchase_journal_code: null }),
      ),
    ).toBe(true);
  });

  it('libro: el cuadre debe ser coherente con la diferencia', () => {
    const book = {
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
        book_total: '0',
        invoice_entries_credit: '0',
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
      },
      results: [],
    };
    expect(parseReceivedInvoicesBook(book).ledgerCheck.balanced).toBe(true);
    expect(() =>
      parseReceivedInvoicesBook({
        ...book,
        ledger_check: { ...book.ledger_check, difference: '-5000' },
      }),
    ).toThrow(ContractError);
  });
});

describe('cuerpos de escritura', () => {
  it('lista: solo los parámetros que conoce el backend', () => {
    expect(
      purchaseInvoiceListParams({
        status: 'all',
        supplierId: '',
        dateFrom: '',
        dateTo: '',
        page: 1,
      }).toString(),
    ).toBe('page=1');
    expect(
      purchaseInvoiceListParams({
        status: 'registered',
        supplierId: '2',
        dateFrom: '2026-01-01',
        dateTo: '2026-12-31',
        page: 2,
      }).toString(),
    ).toBe('status=registered&supplier=2&date_from=2026-01-01&date_to=2026-12-31&page=2');
    for (const key of ['status', 'supplier', 'date_from', 'date_to', 'page']) {
      expect(serializersPy).toContain(`    ${key} = `);
    }
  });

  it('crear: ids como enteros, importes como texto y sin fechas vacías', () => {
    expect(purchaseInvoiceCreateBody(input({ notes: '' }))).toEqual({
      supplier: 2,
      supplier_invoice_number: 'DB-2026-77',
      supplier_invoice_date: '2026-12-05',
      supplier_total: '150000',
      lines: [
        { description: 'Mercadería 1', quantity: '1', unit_price: '100000', account: 21 },
        { description: 'Mercadería 2', quantity: '1', unit_price: '50000', account: 24 },
      ],
    });
    const body = purchaseInvoiceCreateBody(
      input({
        lines: [
          {
            description: 'x',
            quantity: '1.5',
            unitPrice: '10',
            discountPercent: '5',
            accountId: null,
          },
        ],
      }),
    );
    expect(body['lines']).toEqual([
      { description: 'x', quantity: '1.5', unit_price: '10', discount_percent: '5' },
    ]);
  });

  it('editar: solo lo que cambia; las líneas enteras si cambia alguna', () => {
    const current = parsePurchaseInvoiceDetail(draftInvoice());
    expect(purchaseInvoiceEditBody(current, input())).toEqual({});
    expect(purchaseInvoiceEditBody(current, input({ dueDate: '2026-12-31' }))).toEqual({
      due_date: '2026-12-31',
    });
    const changed = input();
    changed.lines[0] = { ...defined(changed.lines[0]), quantity: '2' };
    expect(Object.keys(purchaseInvoiceEditBody(current, changed))).toEqual(['lines']);
    // Sin observaciones (lector): nunca se envían.
    expect(purchaseInvoiceEditBody(current, input({ notes: null }))).toEqual({});
  });
});

function defined<T>(value: T | undefined): T {
  if (value === undefined) throw new Error('falta');
  return value;
}

describe('errores del servidor', () => {
  it('conserva el aviso de duplicado al reabrir y evita repetir el descuadre de la ficha', () => {
    const result = parsePurchaseInvoiceDetail({
      ...draftInvoice({ supplier_total: '160000' }),
      warnings: ['Número repetido', 'Totales distintos'],
      warning_codes: ['duplicate_draft', 'supplier_total_mismatch'],
    });
    expect(result.draftWarnings).toEqual(['Número repetido']);
  });

  it('utiliza el campo estructurado aunque cambie la redacción del servidor', () => {
    const errors = parsePurchaseErrors({
      detail: 'Account unavailable',
      code: 'inactive_account',
      field: 'lines.2.account',
    });
    expect(errors.lines[2]?.account).toBe('Account unavailable');
    expect(errors.general).toEqual([]);
    expect(
      parsePurchaseErrors({
        detail: 'Already used',
        code: 'duplicate_supplier_number',
        field: 'supplier_invoice_number',
      }).header.supplierInvoiceNumber,
    ).toBe('Already used');
  });

  it('respeta las exclusiones del servidor incluso si se incluyen prefijos más amplios', () => {
    const { rule } = parsePurchasingSettings({
      ...fullSettings(),
      expense_rule_data: {
        allowed_prefixes: ['60', '64'],
        excluded_prefixes: ['603'],
        excluded_patterns: ['60x9'],
      },
    });
    expect(expenseAccountAllowed('641', [], rule)).toBe(true);
    expect(expenseAccountAllowed('622', [], rule)).toBe(false);
    expect(expenseAccountAllowed('6031', [], rule)).toBe(false);
    expect(expenseAccountAllowed('60591', [], rule)).toBe(false);
  });

  it('coloca cada mensaje en su campo o su línea', () => {
    const errors = parsePurchaseErrors({
      detail: [
        'El proveedor ya tiene registrada una factura con el número «X»: no se registra dos veces.',
        'La fecha de registro (2026-01-01) no puede ser anterior a la de la factura del proveedor (2026-02-01).',
        'Línea 2: la cuenta (681) no está admitida en las facturas de compra.',
        'Algo general.',
      ],
      supplier: ['El proveedor no existe.'],
      lines: { '0': { quantity: ['Cantidad no válida.'] } },
    });
    expect(errors.header.supplierInvoiceNumber).toMatch(/^El proveedor ya tiene registrada/);
    expect(errors.header.registrationDate).toMatch(/^La fecha de registro/);
    expect(errors.header.supplier).toBe('El proveedor no existe.');
    expect(errors.lines[1]?.account).toMatch(/^la cuenta \(681\)/);
    expect(errors.lines[0]?.quantity).toBe('Cantidad no válida.');
    expect(errors.general).toEqual(['Algo general.']);
  });

  it('cada prefijo sigue escrito así en purchase_services.py', () => {
    for (const [prefix] of PURCHASE_DETAIL_HEADER_PREFIXES) {
      expect(servicesPy, prefix).toContain(prefix);
    }
    for (const [prefix] of PURCHASE_DETAIL_LINE_PREFIXES) {
      expect(servicesPy, prefix).toContain(`Línea {n}: ${prefix}`);
    }
  });
});

describe('paridad con purchase_models.py y las vistas', () => {
  const tuple = (name: string) => {
    const match = new RegExp(`^${name} = \\(([^)]*)\\)`, 'm').exec(modelsPy);
    return (match?.[1] ?? '')
      .split(',')
      .map((item) => item.trim().replace(/"/g, ''))
      .filter(Boolean);
  };

  it('prefijos de gasto, exclusiones y límites', () => {
    expect(tuple('DEFAULT_EXPENSE_PREFIXES')).toEqual([...DEFAULT_EXPENSE_PREFIXES]);
    expect(tuple('EXCLUDED_EXPENSE_PREFIXES')).toEqual([...EXCLUDED_EXPENSE_PREFIXES]);
    expect(modelsPy).toContain('EXCLUDED_EXPENSE_REGEX = re.compile(r"60[0-9]9")');
    expect(modelsPy).toContain(
      `MAX_PURCHASE_INVOICE_LINES = ${String(MAX_PURCHASE_INVOICE_LINES)}`,
    );
    expect(modelsPy).toContain(
      `SUPPLIER_NUMBER_MAX_LENGTH = ${String(SUPPLIER_NUMBER_MAX_LENGTH)}`,
    );
    expect(modelsPy).toContain(
      `notes = models.CharField(_("observaciones"), max_length=${String(PURCHASE_NOTES_MAX_LENGTH)}`,
    );
  });

  it('regla de cuentas de gasto (expense_account_allowed)', () => {
    expect(expenseAccountAllowed('601', [])).toBe(true);
    expect(expenseAccountAllowed('6281', [])).toBe(true);
    expect(expenseAccountAllowed('603', [])).toBe(false);
    expect(expenseAccountAllowed('6019', [])).toBe(false);
    expect(expenseAccountAllowed('609', [])).toBe(false);
    expect(expenseAccountAllowed('619', [])).toBe(false);
    expect(expenseAccountAllowed('618', [])).toBe(true);
    expect(expenseAccountAllowed('64', [])).toBe(false);
    expect(expenseAccountAllowed('641', ['64'])).toBe(true);
    expect(expenseAccountAllowed('681', ['68'])).toBe(false);
  });

  it('crear y registrar admiten Idempotency-Key; registrar avisa siempre del IVA', () => {
    expect(viewsPy).toContain('Crear y registrar admiten ``Idempotency-Key``');
    expect(servicesPy).toContain(
      'warnings = [PurchaseWarning("vat_not_registered", VAT_NOT_REGISTERED_WARNING)]',
    );
  });
});
