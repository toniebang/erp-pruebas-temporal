/**
 * Contrato de las facturas de venta: lee la lista y el detalle del backend tal cual,
 * rechaza respuestas malformadas o incoherentes, conserva los importes enormes sin
 * pérdida y lee las cabeceras de datos que faltan del PDF. Escritura (F6, parte 2):
 * avisos con sus códigos, configuración de facturación, errores por campo y por línea,
 * y que los nombres y límites siguen en Python.
 */
import { describe, expect, it } from 'vitest';
import serializersPy from '../../../backend/apps/invoicing/serializers.py?raw';
import servicesPy from '../../../backend/apps/invoicing/services.py?raw';
import printingPy from '../../../backend/apps/invoicing/printing.py?raw';
import viewsPy from '../../../backend/apps/invoicing/views.py?raw';
import modelsPy from '../../../backend/apps/invoicing/models.py?raw';
import { draftSale, issuedSale, lateSale, line } from '../test/salesFixtures';
import { ContractError } from './contract';
import { fullInvoicingSettings } from '../test/fakeSales';
import {
  CUSTOMER_PRINT_FIELDS,
  ISSUER_PRINT_FIELDS,
  MAX_SALES_INVOICE_LINES,
  missingDataCodes,
  missingIssueSettings,
  parseInvoicingSettings,
  parseSalesErrors,
  parseSalesInvoiceDetail,
  parseSalesInvoiceSummary,
  parseSalesInvoiceWrite,
  revenueAccountAllowed,
  SALES_DETAIL_HEADER_PREFIXES,
  SALES_DETAIL_LINE_PREFIXES,
  SALES_LINE_DESCRIPTION_MAX_LENGTH,
  SALES_NOTES_MAX_LENGTH,
  SALES_WARNING_CODES,
  salesInvoiceListParams,
} from './salesInvoiceContract';

const flat = (text: string) => text.replace(/\s+/g, ' ');
const firstLine = () => line(1, '1837500');
const lateNotice = () => ({
  code: 'late_invoice',
  message: 'Tarde.',
  days: 20,
  max_days: 15,
});

describe('contrato de facturas de venta: lectura', () => {
  it('lee el detalle de una emitida con su asiento, entrega e idioma', () => {
    const invoice = parseSalesInvoiceDetail(issuedSale());
    expect(invoice).toMatchObject({
      id: '500',
      status: 'issued',
      number: 'FV-2026-000001',
      issueDate: '2026-11-20',
      dueDate: '2026-12-20',
      deliveryDate: '2026-11-20',
      deliveryNotice: null,
      customerId: '1',
      customerDataIsSnapshot: true,
      currency: 'XAF',
      total: '1837500',
      journalEntryId: '77',
      journalEntryNumber: 'VE-2026-000001',
      language: 'es',
      notes: 'Cliente preferente',
    });
    expect(invoice.lines).toHaveLength(1);
  });

  it('lee un borrador sin fecha con el aviso de entrega que falta', () => {
    const invoice = parseSalesInvoiceDetail(draftSale());
    expect(invoice.number).toBeNull();
    expect(invoice.issueDate).toBeNull();
    expect(invoice.deliveryNotice).toEqual({
      code: 'delivery_date_missing',
      message: 'Falta la fecha de entrega (servidor).',
      days: null,
      maxDays: 15,
    });
  });

  it('lee el aviso de factura tardía con los días', () => {
    expect(parseSalesInvoiceDetail(lateSale()).deliveryNotice).toMatchObject({
      code: 'late_invoice',
      days: 20,
      maxDays: 15,
    });
  });

  it('el lector no recibe datos internos: quedan a null', () => {
    const raw: Record<string, unknown> = { ...draftSale() };
    for (const key of ['customer_address', 'notes', 'created_by_email', 'issued_by_email']) {
      Reflect.deleteProperty(raw, key);
    }
    const invoice = parseSalesInvoiceDetail(raw);
    expect(invoice.customerAddress).toBeNull();
    expect(invoice.notes).toBeNull();
    expect(invoice.createdByEmail).toBeNull();
  });

  it('un código de aviso desconocido se conserva con el texto del servidor', () => {
    const invoice = parseSalesInvoiceDetail(
      issuedSale({
        delivery_notice: { code: 'nuevo_aviso', message: 'Otro aviso.', days: null, max_days: 15 },
      }),
    );
    expect(invoice.deliveryNotice).toMatchObject({ code: null, message: 'Otro aviso.' });
  });

  it('importes enormes sin pérdida (más allá de Number.MAX_SAFE_INTEGER)', () => {
    const huge = '123456789012345678901234';
    const invoice = parseSalesInvoiceDetail(
      issuedSale({ total: huge, lines: [{ ...firstLine(), amount: huge }] }),
    );
    expect(invoice.total).toBe(huge);
    expect(invoice.lines[0]?.amount).toBe(huge);
    expect(parseSalesInvoiceSummary(issuedSale({ total: '99999999999999999999.99' })).total).toBe(
      '99999999999999999999.99',
    );
  });
});

describe('contrato de facturas de venta: rechaza respuestas malformadas', () => {
  const bad: [string, () => unknown][] = [
    ['no es un objeto', () => null],
    ['estado desconocido', () => issuedSale({ status: 'paid' as 'issued' })],
    ['emitida sin número', () => issuedSale({ number: null })],
    ['borrador con número', () => draftSale({ number: 'FV-2026-000009' })],
    ['número sin forma FV', () => issuedSale({ number: 'FC-2026-000001' })],
    ['emitida sin asiento', () => issuedSale({ journal_entry: null, journal_entry_number: null })],
    ['asiento sin número', () => issuedSale({ journal_entry_number: null })],
    ['emitida sin fecha', () => issuedSale({ issue_date: null })],
    ['copia fija incoherente', () => issuedSale({ customer_data_is_snapshot: false })],
    ['total como número JSON', () => issuedSale({ total: 1837500 as unknown as string })],
    [
      'total negativo',
      () => issuedSale({ total: '-5', lines: [{ ...firstLine(), amount: '-5' }] }),
    ],
    ['total distinto de las líneas', () => issuedSale({ total: '1837501' })],
    ['líneas mal numeradas', () => draftSale({ lines: [{ ...firstLine(), line_no: 2 }] })],
    [
      'descuento superior al 100 %',
      () => issuedSale({ lines: [{ ...firstLine(), discount_percent: '101' }] }),
    ],
    ['idioma desconocido', () => issuedSale({ language: 'de' })],
    ['fecha no ISO', () => issuedSale({ issue_date: '20/11/2026' })],
    ['moneda no ISO', () => issuedSale({ currency: 'xaf' })],
    ['id no positivo', () => issuedSale({ id: 0 })],
    ['sin fecha de entrega ni aviso', () => draftSale({ delivery_notice: null })],
    [
      'aviso de entrega que falta con fecha de entrega',
      () =>
        issuedSale({
          delivery_notice: {
            code: 'delivery_date_missing',
            message: 'x',
            days: null,
            max_days: 15,
          },
        }),
    ],
    [
      'factura tardía dentro del plazo',
      () => ({ ...lateSale(), delivery_notice: { ...lateNotice(), days: 15 } }),
    ],
    [
      'factura tardía sin días',
      () => ({ ...lateSale(), delivery_notice: { ...lateNotice(), days: null } }),
    ],
    ['líneas que no son lista', () => ({ ...issuedSale(), lines: 'nada' })],
  ];
  for (const [name, raw] of bad) {
    it(name, () => {
      expect(() => parseSalesInvoiceDetail(raw())).toThrow(ContractError);
    });
  }

  it('la lista también rechaza un estado o un número malformados', () => {
    expect(() => parseSalesInvoiceSummary(issuedSale({ number: 'FV-26-1' }))).toThrow(
      ContractError,
    );
    expect(() => parseSalesInvoiceSummary({ ...issuedSale(), status: 1 })).toThrow(ContractError);
  });
});

describe('contrato de facturas de venta: parámetros y PDF', () => {
  it('solo envía los filtros que el backend admite', () => {
    expect(
      salesInvoiceListParams({
        status: 'all',
        customerId: '',
        dateFrom: '',
        dateTo: '',
        page: 1,
      }).toString(),
    ).toBe('page=1');
    expect(
      Object.fromEntries(
        salesInvoiceListParams({
          status: 'issued',
          customerId: '1',
          dateFrom: '2026-01-01',
          dateTo: '2026-12-31',
          page: 3,
        }),
      ),
    ).toEqual({
      status: 'issued',
      customer: '1',
      date_from: '2026-01-01',
      date_to: '2026-12-31',
      page: '3',
    });
  });

  it('lee los códigos de datos que faltan; los desconocidos se marcan aparte', () => {
    expect(missingDataCodes(null, CUSTOMER_PRINT_FIELDS)).toEqual({ codes: [], unknown: false });
    expect(missingDataCodes('tax_id,address', CUSTOMER_PRINT_FIELDS)).toEqual({
      codes: ['tax_id', 'address'],
      unknown: false,
    });
    expect(missingDataCodes(' address , tax_id,address,,raro', CUSTOMER_PRINT_FIELDS)).toEqual({
      codes: ['address', 'tax_id'],
      unknown: true,
    });
    expect(missingDataCodes('legal_name,share_capital', ISSUER_PRINT_FIELDS).codes).toEqual([
      'legal_name',
      'share_capital',
    ]);
  });
});

describe('contrato de facturas de venta = backend', () => {
  it('filtros, idiomas, códigos de aviso, cabeceras y campos de impresión siguen en Python', () => {
    const serializers = flat(serializersPy);
    for (const name of ['status', 'customer', 'date_from', 'date_to', 'page']) {
      expect(serializers).toMatch(new RegExp(`class InvoiceFilterSerializer[^]*?\\b${name} =`));
    }
    // El PDF no admite elegir idioma: solo `inline` (el idioma va guardado en la factura).
    expect(serializers).toMatch(
      /class InvoicePdfParamsSerializer\(StrictQueryParamsMixin, serializers\.Serializer\): """[^"]*""" inline = serializers\.ChoiceField\( choices=\["0", "1"\], required=False, error_messages=\{"invalid_choice": "inline admite 0 o 1\."\}, \) def validate_inline/,
    );
    expect(serializers).toContain(
      '{"customer_address", "notes", "created_by_email", "issued_by_email"}',
    );
    expect(flat(modelsPy)).toContain(
      'ES = "es", "Español" FR = "fr", "Français" EN = "en", "English"',
    );
    expect(servicesPy).toContain('LATE_INVOICE_CODE = "late_invoice"');
    expect(servicesPy).toContain('DELIVERY_DATE_MISSING_CODE = "delivery_date_missing"');
    expect(viewsPy).toContain('CUSTOMER_DATA_MISSING_HEADER = "X-Customer-Data-Missing"');
    expect(viewsPy).toContain('ISSUER_DATA_MISSING_HEADER = "X-Issuer-Data-Missing"');
    expect(flat(printingPy)).toContain(
      `CUSTOMER_PRINT_FIELDS = (${CUSTOMER_PRINT_FIELDS.map((f) => `"${f}"`).join(', ')})`,
    );
    expect(flat(printingPy)).toContain(
      `ISSUER_PRINT_FIELDS = ( ${ISSUER_PRINT_FIELDS.map((f) => `"${f}",`).join(' ')} )`,
    );
  });
});

describe('contrato de facturas de venta: escritura', () => {
  it('avisos emparejados por posición con sus códigos', () => {
    const result = parseSalesInvoiceWrite({
      ...issuedSale(),
      warnings: ['IVA.', 'Entrega.'],
      warning_codes: ['vat_not_included', 'delivery_date_missing'],
    });
    expect(result.invoice.number).toBe('FV-2026-000001');
    expect(result.warnings).toEqual([
      { code: 'vat_not_included', message: 'IVA.' },
      { code: 'delivery_date_missing', message: 'Entrega.' },
    ]);
  });

  it('un código desconocido o listas de distinta longitud conservan el texto sin código', () => {
    expect(
      parseSalesInvoiceWrite({ ...draftSale(), warnings: ['Nuevo.'], warning_codes: ['otro'] })
        .warnings,
    ).toEqual([{ code: null, message: 'Nuevo.' }]);
    expect(
      parseSalesInvoiceWrite({ ...draftSale(), warnings: ['A.', 'B.'], warning_codes: ['x'] })
        .warnings,
    ).toEqual([
      { code: null, message: 'A.' },
      { code: null, message: 'B.' },
    ]);
    expect(parseSalesInvoiceWrite(draftSale()).warnings).toEqual([]);
  });

  it('un aviso que no es texto se rechaza', () => {
    expect(() => parseSalesInvoiceWrite({ ...draftSale(), warnings: [1] })).toThrow(ContractError);
  });

  it('configuración de facturación: códigos de cuenta y prefijos validados', () => {
    const settings = parseInvoicingSettings(fullInvoicingSettings());
    expect(settings).toMatchObject({
      salesJournalId: '5',
      salesJournalCode: 'VE',
      receivableAccountCode: '411',
      defaultRevenueAccountId: '40',
      defaultRevenueAccountCode: '706',
      extraRevenuePrefixes: [],
    });
    expect(missingIssueSettings(settings)).toBe(false);
    expect(
      missingIssueSettings(
        parseInvoicingSettings({ ...fullInvoicingSettings(), sales_journal: null }),
      ),
    ).toBe(true);
    expect(() =>
      parseInvoicingSettings({ ...fullInvoicingSettings(), receivable_account_code: '<b>' }),
    ).toThrow(ContractError);
    expect(() =>
      parseInvoicingSettings({ ...fullInvoicingSettings(), extra_revenue_prefixes: ['60'] }),
    ).toThrow(ContractError);
    // El lector no recibe `updated_by_email`.
    const viewer: Partial<ReturnType<typeof fullInvoicingSettings>> = fullInvoicingSettings();
    delete viewer.updated_by_email;
    expect(parseInvoicingSettings(viewer).salesJournalCode).toBe('VE');
  });

  it('cuentas de ingresos: 70 salvo 709 y 70x9, más los prefijos adicionales', () => {
    expect(revenueAccountAllowed('706', [])).toBe(true);
    expect(revenueAccountAllowed('7011', [])).toBe(true);
    expect(revenueAccountAllowed('709', [])).toBe(false);
    expect(revenueAccountAllowed('7091', [])).toBe(false);
    expect(revenueAccountAllowed('7019', [])).toBe(false);
    expect(revenueAccountAllowed('70691', ['70'])).toBe(false);
    expect(revenueAccountAllowed('758', [])).toBe(false);
    expect(revenueAccountAllowed('758', ['75'])).toBe(true);
    expect(revenueAccountAllowed('411', ['75'])).toBe(false);
  });

  it('errores: `field` lleva el mensaje a su campo o a su línea', () => {
    expect(
      parseSalesErrors({ detail: 'Vence antes.', code: 'before_issue', field: 'due_date' }).header
        .dueDate,
    ).toBe('Vence antes.');
    expect(
      parseSalesErrors({ detail: 'Línea 2: mal.', code: 'negative', field: 'lines.1.unit_price' })
        .lines[1]?.unitPrice,
    ).toBe('Línea 2: mal.');
    expect(parseSalesErrors({ customer: ['Este campo es obligatorio.'] }).header.customer).toBe(
      'Este campo es obligatorio.',
    );
    expect(
      parseSalesErrors({ lines: { 0: { account: ['La cuenta no existe.'] } } }).lines[0]?.account,
    ).toBe('La cuenta no existe.');
    // Sin campo conocido: mensaje general.
    expect(parseSalesErrors({ detail: 'Otro problema.', code: 'x' }).general).toContain(
      'Otro problema.',
    );
  });
});

describe('contrato de escritura de ventas = backend', () => {
  it('campos de escritura, límites y códigos de aviso siguen en Python', () => {
    const serializers = flat(serializersPy);
    for (const name of [
      'customer',
      'issue_date',
      'due_date',
      'delivery_date',
      'notes',
      'language',
      'lines',
    ]) {
      expect(serializers).toMatch(new RegExp(`class InvoiceWriteSerializer[^]*?\\b${name} =`));
    }
    for (const name of ['description', 'quantity', 'unit_price', 'discount_percent', 'account']) {
      expect(serializers).toMatch(new RegExp(`class InvoiceLineInputSerializer[^]*?\\b${name} =`));
    }
    const models = flat(modelsPy);
    expect(models).toContain(`MAX_INVOICE_LINES = ${String(MAX_SALES_INVOICE_LINES)}`);
    expect(models).toContain(`NOTES_MAX_LENGTH = ${String(SALES_NOTES_MAX_LENGTH)}`);
    expect(models).toContain(
      `LINE_DESCRIPTION_MAX_LENGTH = ${String(SALES_LINE_DESCRIPTION_MAX_LENGTH)}`,
    );
    expect(models).toContain('QUANTITY_DIGITS, QUANTITY_DECIMALS = 18, 4');
    expect(models).toContain('PRICE_DIGITS, PRICE_DECIMALS = 20, 4');
    expect(models).toContain('DISCOUNT_DIGITS, DISCOUNT_DECIMALS = 5, 2');
    for (const code of SALES_WARNING_CODES) {
      expect(servicesPy).toContain(`= "${code}"`);
    }
    // La emisión: `expected_version` obligatoria (concurrencia optimista) e Idempotency-Key.
    expect(serializers).toMatch(
      /class InvoiceIssueSerializer[^]*?expected_version = expected_version_field\(required=True\)/,
    );
    expect(flat(viewsPy)).toContain(
      'data = InvoiceIssueSerializer(data=request.data) data.is_valid(raise_exception=True) result = services.issue_invoice(',
    );
  });

  it('los prefijos de los mensajes sin `field` existen en services.py', () => {
    for (const [prefix] of SALES_DETAIL_HEADER_PREFIXES) {
      expect(servicesPy).toContain(`"${prefix}`);
    }
    for (const [prefix] of SALES_DETAIL_LINE_PREFIXES) {
      expect(servicesPy).toMatch(new RegExp(`Línea \\{n\\}: ${prefix}`));
    }
  });
});
