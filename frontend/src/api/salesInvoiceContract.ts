/**
 * Contrato de las facturas de venta en solo lectura (función 6a; backend/apps/invoicing:
 * serializers.py, views.py). Único módulo que conoce sus nombres de campo.
 *
 * Formatos:
 *   InvoiceSerializer (lista, paginación de DRF de 50, orden: borradores sin fecha
 *     primero, luego fecha de emisión descendente): { id, version (entero >= 1, control
 *     de concurrencia optimista), status (draft|issued), number
 *     (FV-AAAA-NNNNNN o null en borrador), issue_date?, due_date?, customer,
 *     customer_name, customer_tax_id, customer_data_is_snapshot (true si emitida),
 *     currency, total (texto decimal con los decimales de la moneda), journal_entry?,
 *     journal_entry_number?, created_at, issued_at? }
 *   Detalle (InvoiceDetailSerializer): lo mismo + delivery_date?, delivery_notice
 *     ({ code, message, days, max_days } o null), language (es|fr|en), fiscal_year?,
 *     customer_city, customer_country, customer_kind, issuer_* (no se usan aquí), lines
 *     y, solo administrador y contador, notes, customer_address, created_by_email e
 *     issued_by_email (el lector no los recibe; InvoiceDetailPublicSerializer).
 *   GET invoices/?status=&customer=&date_from=&date_to=&page= (estrictos; las fechas
 *     filtran la fecha de emisión: los borradores sin fecha no entran). Sin búsqueda.
 *   GET invoices/{id}/pdf/ (solo ?inline=0|1): PDF en el idioma guardado en la factura;
 *     cabeceras X-Customer-Data-Missing y X-Issuer-Data-Missing (códigos separados por
 *     comas) si faltan datos para imprimir.
 *   POST invoices/ (crear borrador, Idempotency-Key opcional; `customer` obligatorio),
 *     POST invoices/{id}/edit/ ({ expected_version, ...solo los campos que cambian; al
 *     menos uno }), DELETE invoices/{id}/ (solo borradores, 204; { expected_version }
 *     obligatoria) y POST invoices/{id}/issue/ ({ expected_version },
 *     Idempotency-Key opcional; un reintento con la misma clave lleva el mismo cuerpo):
 *     administrador y contador. Versión distinta de la guardada: 409 `version_conflict`
 *     (documentVersion.ts). Crear, editar y emitir
 *     devuelven el detalle + `warnings` y `warning_codes`. Sin vista previa del asiento.
 *     Escritura (InvoiceWriteSerializer, entrada estricta): customer, issue_date,
 *     due_date, delivery_date (AAAA-MM-DD o null), notes, language (es|fr|en) y lines
 *     [{ description, quantity, unit_price, discount_percent?, account? }] con importes
 *     como TEXTO decimal.
 *   GET settings/ (todos los roles): diario de ventas, cuenta de clientes, cuenta de
 *     ingresos por defecto (id y código o null), extra_revenue_prefixes y revenue_rule.
 */
import { compareDecimals, sumDecimals } from '../format/decimalMath';
import { type DocumentErrors, parseDocumentErrors } from './documentErrors';
import {
  ContractError,
  isRecord,
  optionalString,
  requireArray,
  requireBoolean,
  requireInteger,
  requireString,
} from './contract';
import {
  currencyOf,
  ENTRY_NUMBER,
  instant,
  matching,
  nonNegativeDecimal,
  optionalDate,
  optionalInstant,
  optionalPositiveId,
  positiveId,
} from './documentFields';
import { documentVersion } from './documentVersion';

/** models.INVOICE_NUMBER_REGEX (= accounting INVOICE_REFERENCE_REGEX). */
const SALES_NUMBER = /^FV-\d{4}-\d{6,}$/;

export const SALES_STATUSES = ['draft', 'issued'] as const;
export type SalesStatus = (typeof SALES_STATUSES)[number];

function isSalesStatus(value: unknown): value is SalesStatus {
  return typeof value === 'string' && (SALES_STATUSES as readonly string[]).includes(value);
}

/**
 * models.InvoiceLanguage. Español por defecto; `fr` y `en` imprimen bilingüe con el
 * español primero (D-171).
 */
export const INVOICE_LANGUAGES = ['es', 'fr', 'en'] as const;
export type InvoiceLanguage = (typeof INVOICE_LANGUAGES)[number];

function isInvoiceLanguage(value: unknown): value is InvoiceLanguage {
  return typeof value === 'string' && (INVOICE_LANGUAGES as readonly string[]).includes(value);
}

/** services.LATE_INVOICE_CODE y services.DELIVERY_DATE_MISSING_CODE. */
export const DELIVERY_NOTICE_CODES = ['late_invoice', 'delivery_date_missing'] as const;
export type DeliveryNoticeCode = (typeof DELIVERY_NOTICE_CODES)[number];

/**
 * Aviso de la fecha de entrega (P30; plazo POR VERIFICAR, pregunta 8.1). No bloquea.
 * `code` es null si el servidor envía un código que esta versión no conoce: entonces se
 * muestra su `message`.
 */
export interface DeliveryNotice {
  code: DeliveryNoticeCode | null;
  message: string;
  /** Días entre la entrega y la factura (`late_invoice`); null en los demás. */
  days: number | null;
  maxDays: number;
}

// --------------------------------------------------------------------------- facturas

export interface SalesInvoiceSummary {
  id: string;
  /**
   * Versión del borrador (control de concurrencia optimista): sube con cada cambio. Las
   * acciones sobre el borrador la envían como `expected_version`.
   */
  version: number;
  status: SalesStatus;
  /** Número FV; null en borrador. */
  number: string | null;
  /** Null en un borrador sin fecha (se pone al emitir). */
  issueDate: string | null;
  dueDate: string | null;
  customerId: string;
  customerName: string;
  customerTaxId: string;
  /** Emitida: datos fijos del cliente al emitir; borrador: los de la ficha. */
  customerDataIsSnapshot: boolean;
  currency: string;
  /** Suma de las líneas (calculada por el servidor). */
  total: string;
  journalEntryId: string | null;
  journalEntryNumber: string | null;
  createdAt: string;
  issuedAt: string | null;
  recordedBy?: string | null;
}

export interface SalesInvoiceLine {
  lineNo: number;
  description: string;
  quantity: string;
  unitPrice: string;
  discountPercent: string;
  accountId: string;
  accountCode: string;
  accountName: string;
  amount: string;
}

export interface SalesInvoiceDetail extends SalesInvoiceSummary {
  deliveryDate: string | null;
  deliveryNotice: DeliveryNotice | null;
  /** Idioma del PDF, guardado en la factura (inmutable tras emitir). */
  language: InvoiceLanguage;
  fiscalYearId: string | null;
  customerCity: string;
  customerCountry: string;
  customerKind: string;
  /** null: el rol no los recibe (lector). */
  notes: string | null;
  customerAddress: string | null;
  createdByEmail: string | null;
  issuedByEmail: string | null;
  lines: SalesInvoiceLine[];
}

function parseSummaryFields(raw: Record<string, unknown>): SalesInvoiceSummary {
  const status = raw['status'];
  if (!isSalesStatus(status)) throw new ContractError('Estado de la factura desconocido');
  const number = matching(raw, 'number', SALES_NUMBER, 'no es un número FV');
  const journalEntryId = optionalPositiveId(raw, 'journal_entry');
  const journalEntryNumber = matching(
    raw,
    'journal_entry_number',
    ENTRY_NUMBER,
    'no es un número de asiento',
  );
  const issued = status === 'issued';
  // Emitida: número, fecha y asiento siempre; borrador: ni número ni asiento.
  if (issued !== (number !== null) || issued !== (journalEntryId !== null)) {
    throw new ContractError('Número o asiento incoherente con el estado');
  }
  if ((journalEntryId === null) !== (journalEntryNumber === null)) {
    throw new ContractError('Asiento sin su número');
  }
  const issueDate = optionalDate(raw, 'issue_date');
  if (issued && issueDate === null) throw new ContractError('Factura emitida sin fecha');
  const snapshot = requireBoolean(raw, 'customer_data_is_snapshot');
  if (snapshot !== issued) throw new ContractError('Copia fija incoherente con el estado');
  return {
    id: positiveId(raw, 'id'),
    version: documentVersion(raw),
    status,
    number,
    issueDate,
    dueDate: optionalDate(raw, 'due_date'),
    customerId: positiveId(raw, 'customer'),
    customerName: requireString(raw, 'customer_name'),
    customerTaxId: requireString(raw, 'customer_tax_id'),
    customerDataIsSnapshot: snapshot,
    currency: currencyOf(raw),
    total: nonNegativeDecimal(raw, 'total'),
    journalEntryId,
    journalEntryNumber,
    createdAt: instant(raw, 'created_at'),
    recordedBy: optionalString(raw, 'recorded_by'),
    issuedAt: optionalInstant(raw, 'issued_at'),
  };
}

export function parseSalesInvoiceSummary(raw: unknown): SalesInvoiceSummary {
  if (!isRecord(raw)) throw new ContractError('Factura de venta no válida');
  return parseSummaryFields(raw);
}

function parseLine(raw: unknown): SalesInvoiceLine {
  if (!isRecord(raw)) throw new ContractError('Línea de factura no válida');
  const discountPercent = nonNegativeDecimal(raw, 'discount_percent');
  if (compareDecimals(discountPercent, '100') > 0) {
    throw new ContractError('Descuento de línea superior al 100 %');
  }
  return {
    lineNo: requireInteger(raw, 'line_no'),
    description: requireString(raw, 'description'),
    quantity: nonNegativeDecimal(raw, 'quantity'),
    unitPrice: nonNegativeDecimal(raw, 'unit_price'),
    discountPercent,
    accountId: positiveId(raw, 'account'),
    accountCode: requireString(raw, 'account_code'),
    accountName: requireString(raw, 'account_name'),
    amount: nonNegativeDecimal(raw, 'amount'),
  };
}

function nonNegativeInteger(record: Record<string, unknown>, key: string): number {
  const value = requireInteger(record, key);
  if (value < 0) throw new ContractError(`Campo «${key}» es negativo`);
  return value;
}

function parseDeliveryNotice(raw: unknown, deliveryDate: string | null): DeliveryNotice | null {
  if (raw === null || raw === undefined) {
    if (deliveryDate === null) throw new ContractError('Falta el aviso de la fecha de entrega');
    return null;
  }
  if (!isRecord(raw)) throw new ContractError('Aviso de entrega no válido');
  const codeText = requireString(raw, 'code');
  const code = (DELIVERY_NOTICE_CODES as readonly string[]).includes(codeText)
    ? (codeText as DeliveryNoticeCode)
    : null;
  const maxDays = nonNegativeInteger(raw, 'max_days');
  const days =
    raw['days'] === null || raw['days'] === undefined ? null : requireInteger(raw, 'days');
  if (code === 'delivery_date_missing' && deliveryDate !== null) {
    throw new ContractError('Aviso de fecha de entrega que falta con fecha de entrega');
  }
  if (code === 'late_invoice' && (deliveryDate === null || days === null || days <= maxDays)) {
    throw new ContractError('Aviso de factura tardía incoherente');
  }
  return { code, message: requireString(raw, 'message'), days, maxDays };
}

export function parseSalesInvoiceDetail(raw: unknown): SalesInvoiceDetail {
  if (!isRecord(raw)) throw new ContractError('Factura de venta no válida');
  const summary = parseSummaryFields(raw);
  const lines = requireArray(raw, 'lines').map(parseLine);
  lines.forEach((line, index) => {
    if (line.lineNo !== index + 1) throw new ContractError('Líneas de la factura mal numeradas');
  });
  if (compareDecimals(summary.total, sumDecimals(lines.map((line) => line.amount))) !== 0) {
    throw new ContractError('Total distinto de la suma de las líneas');
  }
  const language = raw['language'];
  if (!isInvoiceLanguage(language)) throw new ContractError('Idioma de la factura desconocido');
  const deliveryDate = optionalDate(raw, 'delivery_date');
  return {
    ...summary,
    deliveryDate,
    deliveryNotice: parseDeliveryNotice(raw['delivery_notice'], deliveryDate),
    language,
    fiscalYearId: optionalPositiveId(raw, 'fiscal_year'),
    customerCity: requireString(raw, 'customer_city'),
    customerCountry: requireString(raw, 'customer_country'),
    customerKind: requireString(raw, 'customer_kind'),
    notes: optionalString(raw, 'notes'),
    customerAddress: optionalString(raw, 'customer_address'),
    createdByEmail: optionalString(raw, 'created_by_email'),
    issuedByEmail: optionalString(raw, 'issued_by_email'),
    lines,
  };
}

// ------------------------------------------------------------------------------ lista

export type SalesStatusFilter = 'all' | SalesStatus;

export interface SalesInvoiceListQuery {
  /** Número o cliente. */
  search?: string;
  status: SalesStatusFilter;
  /** '' = todos los clientes. */
  customerId: string;
  /** Fecha de emisión; '' = sin límite. */
  dateFrom: string;
  dateTo: string;
  page: number;
}

/** Parámetros de `GET invoices/` (estrictos: solo los que el backend conoce). */
export function salesInvoiceListParams(query: SalesInvoiceListQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (query.search) params.set('search', query.search);
  if (query.status !== 'all') params.set('status', query.status);
  if (query.customerId !== '') params.set('customer', query.customerId);
  if (query.dateFrom !== '') params.set('date_from', query.dateFrom);
  if (query.dateTo !== '') params.set('date_to', query.dateTo);
  params.set('page', String(query.page));
  return params;
}

// -------------------------------------------------------------------------------- PDF

/** views.CUSTOMER_DATA_MISSING_HEADER */
export const CUSTOMER_DATA_MISSING_HEADER = 'X-Customer-Data-Missing';
/** views.ISSUER_DATA_MISSING_HEADER */
export const ISSUER_DATA_MISSING_HEADER = 'X-Issuer-Data-Missing';

/** printing.CUSTOMER_PRINT_FIELDS */
export const CUSTOMER_PRINT_FIELDS = ['tax_id', 'address'] as const;
/** printing.ISSUER_PRINT_FIELDS */
export const ISSUER_PRINT_FIELDS = [
  'legal_name',
  'tax_id',
  'street_address',
  'city',
  'country',
  'legal_form',
  'share_capital',
  'trade_register_number',
  'trade_register_place',
] as const;

/**
 * Códigos de una cabecera de datos que faltan («tax_id,address»): solo los conocidos,
 * sin repetir y en el orden del servidor. `unknown` dice si había alguno desconocido
 * (se avisa de forma genérica).
 */
export function missingDataCodes<T extends string>(
  header: string | null,
  known: readonly T[],
): { codes: T[]; unknown: boolean } {
  if (header === null) return { codes: [], unknown: false };
  const codes: T[] = [];
  let unknown = false;
  for (const item of header.split(',')) {
    const code = item.trim();
    if (code === '') continue;
    if ((known as readonly string[]).includes(code)) {
      if (!codes.includes(code as T)) codes.push(code as T);
    } else {
      unknown = true;
    }
  }
  return { codes, unknown };
}

// ----------------------------------------------------------------------------- avisos

/**
 * services.*_CODE: avisos que no bloquean al guardar (`draft_due_date_past`) o al emitir
 * (`vat_not_included` siempre el primero, `missing_customer_tax_id`, `late_invoice`,
 * `delivery_date_missing`). Llegan en `warnings` (textos) y `warning_codes` (mismo orden).
 */
export const SALES_WARNING_CODES = [
  'vat_not_included',
  'draft_due_date_past',
  'missing_customer_tax_id',
  'late_invoice',
  'delivery_date_missing',
] as const;
export type SalesWarningCode = (typeof SALES_WARNING_CODES)[number];

/** Un aviso del servidor; `code` null si no llega o esta versión no lo conoce. */
export interface SalesWarning {
  code: SalesWarningCode | null;
  message: string;
}

function isSalesWarningCode(value: unknown): value is SalesWarningCode {
  return typeof value === 'string' && (SALES_WARNING_CODES as readonly string[]).includes(value);
}

/**
 * `warnings` y `warning_codes` emparejados por posición. Sin códigos, o con una lista de
 * otra longitud, se conservan los textos sin código (se muestran tal cual).
 */
export function parseSalesWarnings(raw: Record<string, unknown>): SalesWarning[] {
  if (raw['warnings'] === undefined) return [];
  const messages = requireArray(raw, 'warnings').map((item) => {
    if (typeof item !== 'string') throw new ContractError('Aviso no válido');
    return item;
  });
  const codes = raw['warning_codes'];
  const paired = Array.isArray(codes) && codes.length === messages.length;
  return messages.map((message, index) => {
    const code: unknown = paired ? codes[index] : null;
    return { code: isSalesWarningCode(code) ? code : null, message };
  });
}

/** Respuesta de crear, editar o emitir: el detalle y los avisos del servidor. */
export interface SalesInvoiceWriteResult {
  invoice: SalesInvoiceDetail;
  warnings: SalesWarning[];
}

export function parseSalesInvoiceWrite(raw: unknown): SalesInvoiceWriteResult {
  if (!isRecord(raw)) throw new ContractError('Factura de venta no válida');
  return { invoice: parseSalesInvoiceDetail(raw), warnings: parseSalesWarnings(raw) };
}

// ----------------------------------------------------------------------------- escritura

/** models.MAX_INVOICE_LINES */
export const MAX_SALES_INVOICE_LINES = 200;
/** models.NOTES_MAX_LENGTH */
export const SALES_NOTES_MAX_LENGTH = 500;
/** models.LINE_DESCRIPTION_MAX_LENGTH */
export const SALES_LINE_DESCRIPTION_MAX_LENGTH = 255;
/** models.DEFAULT_INVOICE_LANGUAGE */
export const DEFAULT_INVOICE_LANGUAGE: InvoiceLanguage = 'es';

export interface SalesLineInput {
  description: string;
  /** Texto decimal canónico («2», «1.5»). */
  quantity: string;
  unitPrice: string;
  /** '' = sin descuento. */
  discountPercent: string;
  /** null = la cuenta de ingresos por defecto de la configuración. */
  accountId: string | null;
}

export interface SalesInvoiceInput {
  customerId: string;
  /** '' = sin fecha (al emitir, hoy en Malabo). */
  issueDate: string;
  /** '' = sin vencimiento (al emitir, según el plazo de pago del cliente). */
  dueDate: string;
  /** '' = sin fecha de entrega (P30: solo avisa). */
  deliveryDate: string;
  language: InvoiceLanguage;
  lines: SalesLineInput[];
  /** null: el rol no ve ni edita las observaciones (no se envían). */
  notes: string | null;
}

function lineBody(line: SalesLineInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    description: line.description,
    quantity: line.quantity,
    unit_price: line.unitPrice,
  };
  // Sin descuento o con 0 % es lo mismo (el backend toma 0): así un «0» escrito a mano no
  // cuenta como cambio al editar ni reenvía las líneas.
  if (line.discountPercent !== '' && !isZeroDecimal(line.discountPercent)) {
    body['discount_percent'] = line.discountPercent;
  }
  if (line.accountId !== null) body['account'] = Number(line.accountId);
  return body;
}

function fields(input: SalesInvoiceInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    customer: Number(input.customerId),
    issue_date: input.issueDate === '' ? null : input.issueDate,
    due_date: input.dueDate === '' ? null : input.dueDate,
    delivery_date: input.deliveryDate === '' ? null : input.deliveryDate,
    language: input.language,
    lines: input.lines.map(lineBody),
  };
  if (input.notes !== null) body['notes'] = input.notes;
  return body;
}

const DATE_FIELDS = ['issue_date', 'due_date', 'delivery_date'];

/** InvoiceCreateSerializer. Las fechas vacías y las observaciones vacías no se envían. */
export function salesInvoiceCreateBody(input: SalesInvoiceInput): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(fields(input)).filter(
      ([key, value]) =>
        !(DATE_FIELDS.includes(key) && value === null) && !(key === 'notes' && value === ''),
    ),
  );
}

/**
 * InvoiceEditSerializer: solo lo que cambia respecto al borrador guardado (las líneas, si
 * cambia alguna, se envían todas; una fecha vaciada va como null). Vacío: nada que guardar.
 */
export function salesInvoiceEditBody(
  current: SalesInvoiceDetail,
  input: SalesInvoiceInput,
): Record<string, unknown> {
  const before = fields(salesDetailToInput(current, input.notes !== null));
  const after = fields(input);
  const body: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(after)) {
    if (JSON.stringify(before[key]) !== JSON.stringify(value)) body[key] = value;
  }
  return body;
}

/** «1500.00» → «1500»; «12.50» → «12.5» (sin `number`). */
export function plainDecimal(value: string): string {
  const [integer = '0', fraction = ''] = value.split('.');
  const int = integer.replace(/^0+(?=\d)/, '');
  const frac = fraction.replace(/0+$/, '');
  return frac === '' ? int : `${int}.${frac}`;
}

export function isZeroDecimal(value: string): boolean {
  return /^0+(\.0+)?$/.test(value);
}

/** Los datos de un borrador guardado como entrada (para comparar al editar). */
export function salesDetailToInput(
  invoice: SalesInvoiceDetail,
  withNotes: boolean,
): SalesInvoiceInput {
  return {
    customerId: invoice.customerId,
    issueDate: invoice.issueDate ?? '',
    dueDate: invoice.dueDate ?? '',
    deliveryDate: invoice.deliveryDate ?? '',
    language: invoice.language,
    lines: invoice.lines.map((line) => ({
      description: line.description,
      quantity: plainDecimal(line.quantity),
      unitPrice: plainDecimal(line.unitPrice),
      discountPercent: isZeroDecimal(line.discountPercent)
        ? ''
        : plainDecimal(line.discountPercent),
      accountId: line.accountId,
    })),
    notes: withNotes ? (invoice.notes ?? '') : null,
  };
}

// ------------------------------------------------------------------------ configuración

/** models: cuentas de ingresos (plan SYSCOHADA oficial, D-276). */
export const DEFAULT_REVENUE_PREFIX = '70';
export const EXCLUDED_REVENUE_PREFIX = '709';
/** models.EXCLUDED_REVENUE_REGEX: rebajas concedidas 70x9 (7019, 7029...). */
const EXCLUDED_REVENUE_REGEX = /^70[0-9]9/;
/** models.RECEIVABLE_ACCOUNT_PREFIX */
export const RECEIVABLE_ACCOUNT_PREFIX = '41';

/** models.revenue_account_allowed: 70 salvo 709 y 70x9, más los prefijos adicionales. */
export function revenueAccountAllowed(code: string, extraPrefixes: readonly string[]): boolean {
  if (code.startsWith(EXCLUDED_REVENUE_PREFIX)) return false;
  if (EXCLUDED_REVENUE_REGEX.test(code)) return false;
  if (code.startsWith(DEFAULT_REVENUE_PREFIX)) return true;
  return extraPrefixes.some((prefix) => code.startsWith(prefix));
}

/** GET settings/ (InvoicingSettingsView.represent). */
export interface InvoicingSettings {
  salesJournalId: string | null;
  salesJournalCode: string | null;
  receivableAccountId: string | null;
  receivableAccountCode: string | null;
  defaultRevenueAccountId: string | null;
  defaultRevenueAccountCode: string | null;
  extraRevenuePrefixes: string[];
  /** Texto de la regla de cuentas de ingresos (del servidor, en español). */
  revenueRule: string;
}

/** models.REVENUE_PREFIX_REGEX */
const REVENUE_PREFIX = /^7[0-9]{1,9}$/;

export function parseInvoicingSettings(raw: unknown): InvoicingSettings {
  if (!isRecord(raw)) throw new ContractError('Configuración de facturación no válida');
  const code = (key: string) => {
    const value = optionalString(raw, key);
    if (value !== null && !/^\d+$/.test(value)) {
      throw new ContractError(`Campo «${key}» no es un código de cuenta`);
    }
    return value;
  };
  return {
    salesJournalId: optionalPositiveId(raw, 'sales_journal'),
    salesJournalCode: optionalString(raw, 'sales_journal_code'),
    receivableAccountId: optionalPositiveId(raw, 'receivable_account'),
    receivableAccountCode: code('receivable_account_code'),
    defaultRevenueAccountId: optionalPositiveId(raw, 'default_revenue_account'),
    defaultRevenueAccountCode: code('default_revenue_account_code'),
    extraRevenuePrefixes: requireArray(raw, 'extra_revenue_prefixes').map((item) => {
      if (typeof item !== 'string' || !REVENUE_PREFIX.test(item)) {
        throw new ContractError('Prefijo de ingresos no válido');
      }
      return item;
    }),
    revenueRule: requireString(raw, 'revenue_rule'),
  };
}

/** ¿Falta lo que la emisión exige (diario de ventas y cuenta de clientes)? */
export function missingIssueSettings(settings: InvoicingSettings): boolean {
  return settings.salesJournalId === null || settings.receivableAccountId === null;
}

// ------------------------------------------------------------- errores del servidor

export const SALES_HEADER_FIELDS = [
  'customer',
  'issueDate',
  'dueDate',
  'deliveryDate',
  'language',
  'notes',
] as const;
export type SalesHeaderField = (typeof SALES_HEADER_FIELDS)[number];
export type SalesLineField =
  'description' | 'quantity' | 'unitPrice' | 'discountPercent' | 'account' | 'line';

export type SalesErrors = DocumentErrors<SalesHeaderField, SalesLineField>;

const SALES_HEADER_KEYS: Record<string, SalesHeaderField> = {
  customer: 'customer',
  issue_date: 'issueDate',
  due_date: 'dueDate',
  delivery_date: 'deliveryDate',
  language: 'language',
  notes: 'notes',
};

const SALES_LINE_KEYS: Record<string, SalesLineField> = {
  description: 'description',
  quantity: 'quantity',
  unit_price: 'unitPrice',
  discount_percent: 'discountPercent',
  account: 'account',
};

/**
 * Mensajes de services.py que llegan como `detail` sin `field` (respuestas antiguas): el
 * principio del mensaje dice su campo. El orden importa (el más largo primero).
 * `salesInvoiceContract.test.ts` comprueba que cada prefijo sigue en Python.
 */
export const SALES_DETAIL_HEADER_PREFIXES: readonly (readonly [string, SalesHeaderField])[] = [
  ['El cliente', 'customer'],
  ['El tercero', 'customer'],
  ['La fecha de emisión', 'issueDate'],
  ['La fecha de vencimiento', 'dueDate'],
  ['El vencimiento', 'dueDate'],
  ['La fecha de entrega', 'deliveryDate'],
  ['El idioma de la factura', 'language'],
  ['Las observaciones', 'notes'],
];

export const SALES_DETAIL_LINE_PREFIXES: readonly (readonly [string, SalesLineField])[] = [
  ['la descripción', 'description'],
  ['la cantidad', 'quantity'],
  ['el precio unitario', 'unitPrice'],
  ['el descuento', 'discountPercent'],
  ['la cuenta', 'account'],
  ['indica la cuenta', 'account'],
];

/** Errores de un 400 al crear o editar: por campo, por línea y generales. */
export function parseSalesErrors(body: unknown): SalesErrors {
  return parseDocumentErrors<SalesHeaderField, SalesLineField>(body, {
    headerKeys: SALES_HEADER_KEYS,
    lineKeys: SALES_LINE_KEYS,
    headerPrefixes: SALES_DETAIL_HEADER_PREFIXES,
    linePrefixes: SALES_DETAIL_LINE_PREFIXES,
  });
}
