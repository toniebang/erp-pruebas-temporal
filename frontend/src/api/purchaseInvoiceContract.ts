/**
 * Contrato de las facturas de compra (función 6b; backend/apps/invoicing:
 * purchase_serializers.py, purchase_views.py). Único módulo que conoce sus nombres de campo.
 *
 * Formatos:
 *   PurchaseInvoiceSerializer (lista, paginación de DRF de 50): { id, version (entero
 *     >= 1, control de concurrencia optimista), status
 *     (draft|registered), number (FC-AAAA-NNNNNN o null en borrador),
 *     supplier_invoice_number, supplier_invoice_date, registration_date?, due_date?,
 *     supplier, supplier_name, supplier_tax_id, supplier_data_is_snapshot, currency, total
 *     (suma de las líneas), supplier_total (base sin IVA según el proveedor, D-133),
 *     journal_entry?, journal_entry_number?, created_at, registered_at? }
 *   Detalle: lo mismo + fiscal_year, supplier_city, supplier_country, supplier_kind, lines
 *     y, solo administrador y contador, notes, supplier_address, created_by_email y
 *     registered_by_email (el lector no los recibe).
 *   Crear (POST, Idempotency-Key), edit/ (POST, { expected_version, ...cambios }) y
 *     register/ (POST, Idempotency-Key, { expected_version, expected_total }) devuelven el
 *     detalle + warnings y warning_codes. También en GET de borradores. DELETE de un
 *     borrador con { expected_version } (obligatoria). Versión distinta de la
 *     guardada: 409 `version_conflict` (documentVersion.ts).
 *   GET purchase-invoices/?search=&status=&supplier=&date_from=&date_to=&page= (estrictos; las
 *     fechas filtran la de registro).
 *   GET purchase-settings/ (todos los roles).
 *   GET reports/received-invoices/?date_from=&date_to=&page=&page_size=
 */
import { parseDocumentErrors } from './documentErrors';
import {
  ContractError,
  isRecord,
  optionalString,
  parseReportHeader,
  parseReportPage,
  type ReportPageInfo,
  type ReportPeriod,
  requireArray,
  requireBoolean,
  requireDate,
  requireDecimal,
  requireInteger,
  requireLastPostingNumber,
  requireRecord,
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
import { compareDecimals, subtractDecimals, sumDecimals } from '../format/decimalMath';

/** purchase_models.PURCHASE_NUMBER_REGEX */
const PURCHASE_NUMBER = /^FC-\d{4}-\d{6,}$/;

export const PURCHASE_STATUSES = ['draft', 'registered'] as const;
export type PurchaseStatus = (typeof PURCHASE_STATUSES)[number];

function isPurchaseStatus(value: unknown): value is PurchaseStatus {
  return typeof value === 'string' && (PURCHASE_STATUSES as readonly string[]).includes(value);
}

/** Conserva los textos de aviso si el servidor no ofrece códigos. */
function parseWarnings(body: Record<string, unknown>): string[] {
  if (body['warnings'] === undefined) return [];
  return requireArray(body, 'warnings').map((item) => {
    if (typeof item !== 'string') throw new ContractError('Aviso no válido');
    return item;
  });
}

// --------------------------------------------------------------------------- facturas

export interface PurchaseInvoiceSummary {
  id: string;
  /**
   * Versión del borrador (control de concurrencia optimista): sube con cada cambio. Las
   * acciones sobre el borrador la envían como `expected_version`.
   */
  version: number;
  status: PurchaseStatus;
  /** Número interno FC; null en borrador. */
  number: string | null;
  supplierInvoiceNumber: string;
  supplierInvoiceDate: string;
  registrationDate: string | null;
  dueDate: string | null;
  supplierId: string;
  supplierName: string;
  supplierTaxId: string;
  /** Registrada: datos fijos del proveedor al registrar; borrador: los de la ficha. */
  supplierDataIsSnapshot: boolean;
  currency: string;
  /** Suma de las líneas (calculada por el servidor). */
  total: string;
  /** Base sin IVA según la factura del proveedor (D-133). */
  supplierTotal: string;
  journalEntryId: string | null;
  journalEntryNumber: string | null;
  createdAt: string;
  registeredAt: string | null;
  recordedBy?: string | null;
}

export interface PurchaseInvoiceLine {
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

export interface PurchaseInvoiceDetail extends PurchaseInvoiceSummary {
  draftWarnings?: string[];
  fiscalYearId: string | null;
  supplierCity: string;
  supplierCountry: string;
  supplierKind: string;
  /** null: el rol no las recibe (lector). */
  notes: string | null;
  supplierAddress: string | null;
  createdByEmail: string | null;
  registeredByEmail: string | null;
  lines: PurchaseInvoiceLine[];
}

/** Respuesta de crear, editar o registrar: el detalle y los avisos del servidor. */
export interface PurchaseInvoiceWriteResult {
  invoice: PurchaseInvoiceDetail;
  warnings: string[];
}

function parseSummaryFields(raw: Record<string, unknown>): PurchaseInvoiceSummary {
  const status = raw['status'];
  if (!isPurchaseStatus(status)) throw new ContractError('Estado de la factura desconocido');
  const number = matching(raw, 'number', PURCHASE_NUMBER, 'no es un número FC');
  const journalEntryId = optionalPositiveId(raw, 'journal_entry');
  const journalEntryNumber = matching(
    raw,
    'journal_entry_number',
    ENTRY_NUMBER,
    'no es un número de asiento',
  );
  const registered = status === 'registered';
  // Registrada: número, fecha y asiento siempre; borrador: ninguno.
  if (registered !== (number !== null) || registered !== (journalEntryId !== null)) {
    throw new ContractError('Número o asiento incoherente con el estado');
  }
  if ((journalEntryId === null) !== (journalEntryNumber === null)) {
    throw new ContractError('Asiento sin su número');
  }
  const registrationDate = optionalDate(raw, 'registration_date');
  if (registered && registrationDate === null) {
    throw new ContractError('Factura registrada sin fecha de registro');
  }
  const snapshot = requireBoolean(raw, 'supplier_data_is_snapshot');
  if (snapshot !== registered) throw new ContractError('Copia fija incoherente con el estado');
  return {
    id: positiveId(raw, 'id'),
    version: documentVersion(raw),
    status,
    number,
    supplierInvoiceNumber: requireString(raw, 'supplier_invoice_number'),
    supplierInvoiceDate: requireDate(raw, 'supplier_invoice_date'),
    registrationDate,
    dueDate: optionalDate(raw, 'due_date'),
    supplierId: positiveId(raw, 'supplier'),
    supplierName: requireString(raw, 'supplier_name'),
    supplierTaxId: requireString(raw, 'supplier_tax_id'),
    supplierDataIsSnapshot: snapshot,
    currency: currencyOf(raw),
    total: nonNegativeDecimal(raw, 'total'),
    supplierTotal: nonNegativeDecimal(raw, 'supplier_total'),
    journalEntryId,
    journalEntryNumber,
    createdAt: instant(raw, 'created_at'),
    recordedBy: optionalString(raw, 'recorded_by'),
    registeredAt: optionalInstant(raw, 'registered_at'),
  };
}

export function parsePurchaseInvoiceSummary(raw: unknown): PurchaseInvoiceSummary {
  if (!isRecord(raw)) throw new ContractError('Factura de compra no válida');
  return parseSummaryFields(raw);
}

function parseLine(raw: unknown): PurchaseInvoiceLine {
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

function draftNotices(raw: Record<string, unknown>, summary: PurchaseInvoiceSummary): string[] {
  const warnings = parseWarnings(raw);
  const codes = raw['warning_codes'];
  // La ficha ya explica la diferencia en el idioma y la moneda del usuario.
  if (
    !Array.isArray(codes) ||
    codes.length !== warnings.length ||
    compareDecimals(summary.total, summary.supplierTotal) === 0
  )
    return warnings;
  return warnings.filter((_, index) => codes[index] !== 'supplier_total_mismatch');
}

export function parsePurchaseInvoiceDetail(raw: unknown): PurchaseInvoiceDetail {
  if (!isRecord(raw)) throw new ContractError('Factura de compra no válida');
  const summary = parseSummaryFields(raw);
  const lines = requireArray(raw, 'lines').map(parseLine);
  lines.forEach((line, index) => {
    if (line.lineNo !== index + 1) throw new ContractError('Líneas de la factura mal numeradas');
  });
  if (compareDecimals(summary.total, sumDecimals(lines.map((line) => line.amount))) !== 0) {
    throw new ContractError('Total distinto de la suma de las líneas');
  }
  return {
    ...summary,
    ...(summary.status === 'draft' && raw['warnings'] !== undefined
      ? { draftWarnings: draftNotices(raw, summary) }
      : {}),
    fiscalYearId: optionalPositiveId(raw, 'fiscal_year'),
    supplierCity: requireString(raw, 'supplier_city'),
    supplierCountry: requireString(raw, 'supplier_country'),
    supplierKind: requireString(raw, 'supplier_kind'),
    notes: optionalString(raw, 'notes'),
    supplierAddress: optionalString(raw, 'supplier_address'),
    createdByEmail: optionalString(raw, 'created_by_email'),
    registeredByEmail: optionalString(raw, 'registered_by_email'),
    lines,
  };
}

export function parsePurchaseInvoiceWrite(raw: unknown): PurchaseInvoiceWriteResult {
  if (!isRecord(raw)) throw new ContractError('Factura de compra no válida');
  return { invoice: parsePurchaseInvoiceDetail(raw), warnings: parseWarnings(raw) };
}

// ------------------------------------------------------------------------------ lista

export type PurchaseStatusFilter = 'all' | PurchaseStatus;

export interface PurchaseInvoiceListQuery {
  search?: string;
  status: PurchaseStatusFilter;
  /** '' = todos los proveedores. */
  supplierId: string;
  /** Fecha de registro; '' = sin límite. */
  dateFrom: string;
  dateTo: string;
  page: number;
}

/** Parámetros de `GET purchase-invoices/` (estrictos: solo los que el backend conoce). */
export function purchaseInvoiceListParams(query: PurchaseInvoiceListQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (query.search) params.set('search', query.search);
  if (query.status !== 'all') params.set('status', query.status);
  if (query.supplierId !== '') params.set('supplier', query.supplierId);
  if (query.dateFrom !== '') params.set('date_from', query.dateFrom);
  if (query.dateTo !== '') params.set('date_to', query.dateTo);
  params.set('page', String(query.page));
  return params;
}

// ----------------------------------------------------------------------------- escritura

/** purchase_models.MAX_PURCHASE_INVOICE_LINES */
export const MAX_PURCHASE_INVOICE_LINES = 200;
/** purchase_models.SUPPLIER_NUMBER_MAX_LENGTH */
export const SUPPLIER_NUMBER_MAX_LENGTH = 60;
/** PurchaseInvoice.notes max_length */
export const PURCHASE_NOTES_MAX_LENGTH = 500;
/** models.LINE_DESCRIPTION_MAX_LENGTH */
export const PURCHASE_LINE_DESCRIPTION_MAX_LENGTH = 255;

export interface PurchaseLineInput {
  description: string;
  /** Texto decimal canónico («2», «1.5»). */
  quantity: string;
  unitPrice: string;
  /** '' = sin descuento. */
  discountPercent: string;
  /** null = la cuenta de gasto por defecto de la configuración. */
  accountId: string | null;
}

export interface PurchaseInvoiceInput {
  supplierId: string;
  supplierInvoiceNumber: string;
  supplierInvoiceDate: string;
  /** '' = sin fecha (al registrar, hoy). */
  registrationDate: string;
  /** '' = sin vencimiento (al registrar, según el plazo del proveedor). */
  dueDate: string;
  /** Base sin IVA de la factura del proveedor, texto decimal canónico. */
  supplierTotal: string;
  lines: PurchaseLineInput[];
  /** null: el rol no ve ni edita las observaciones (no se envían). */
  notes: string | null;
}

function lineBody(line: PurchaseLineInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    description: line.description,
    quantity: line.quantity,
    unit_price: line.unitPrice,
  };
  if (line.discountPercent !== '') body['discount_percent'] = line.discountPercent;
  if (line.accountId !== null) body['account'] = Number(line.accountId);
  return body;
}

function fields(input: PurchaseInvoiceInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    supplier: Number(input.supplierId),
    supplier_invoice_number: input.supplierInvoiceNumber,
    supplier_invoice_date: input.supplierInvoiceDate,
    registration_date: input.registrationDate === '' ? null : input.registrationDate,
    due_date: input.dueDate === '' ? null : input.dueDate,
    supplier_total: input.supplierTotal,
    lines: input.lines.map(lineBody),
  };
  if (input.notes !== null) body['notes'] = input.notes;
  return body;
}

/** PurchaseInvoiceCreateSerializer. Las fechas vacías no se envían. */
export function purchaseInvoiceCreateBody(input: PurchaseInvoiceInput): Record<string, unknown> {
  const body = fields(input);
  if (body['registration_date'] === null) delete body['registration_date'];
  if (body['due_date'] === null) delete body['due_date'];
  if (body['notes'] === '') delete body['notes'];
  return body;
}

/**
 * PurchaseInvoiceEditSerializer: solo lo que cambia respecto al borrador guardado (las
 * líneas, si cambia alguna, se envían todas). Cuerpo vacío: nada que guardar.
 */
export function purchaseInvoiceEditBody(
  current: PurchaseInvoiceDetail,
  input: PurchaseInvoiceInput,
): Record<string, unknown> {
  const before = fields(detailToInput(current, input.notes !== null));
  const after = fields(input);
  const body: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(after)) {
    if (JSON.stringify(before[key]) !== JSON.stringify(value)) body[key] = value;
  }
  return body;
}

/** Los datos de un borrador guardado como entrada (para comparar al editar). */
export function detailToInput(
  invoice: PurchaseInvoiceDetail,
  withNotes: boolean,
): PurchaseInvoiceInput {
  return {
    supplierId: invoice.supplierId,
    supplierInvoiceNumber: invoice.supplierInvoiceNumber,
    supplierInvoiceDate: invoice.supplierInvoiceDate,
    registrationDate: invoice.registrationDate ?? '',
    dueDate: invoice.dueDate ?? '',
    supplierTotal: canonicalDecimal(invoice.supplierTotal),
    lines: invoice.lines.map((line) => ({
      description: line.description,
      quantity: canonicalDecimal(line.quantity),
      unitPrice: canonicalDecimal(line.unitPrice),
      discountPercent: isZero(line.discountPercent) ? '' : canonicalDecimal(line.discountPercent),
      accountId: line.accountId,
    })),
    notes: withNotes ? (invoice.notes ?? '') : null,
  };
}

/** «1500.00» → «1500»; «12.50» → «12.5» (sin `number`). */
export function canonicalDecimal(value: string): string {
  const [integer = '0', fraction = ''] = value.split('.');
  const int = integer.replace(/^0+(?=\d)/, '');
  const frac = fraction.replace(/0+$/, '');
  return frac === '' ? int : `${int}.${frac}`;
}

function isZero(value: string): boolean {
  return /^0+(\.0+)?$/.test(value);
}

// ------------------------------------------------------------------------ configuración

export interface ExpenseRule {
  allowed: string[];
  excluded: string[];
  patterns: string[];
}

function parseExpenseRule(raw: unknown): ExpenseRule {
  if (!isRecord(raw)) throw new ContractError('Regla de gastos no válida');
  const prefixes = (key: string, pattern: RegExp) =>
    requireArray(raw, key).map((item) => {
      if (typeof item !== 'string' || !pattern.test(item))
        throw new ContractError('Prefijo de gastos no válido');
      return item;
    });
  return {
    allowed: prefixes('allowed_prefixes', /^6[0-9]{1,9}$/),
    excluded: prefixes('excluded_prefixes', /^6[0-9]{1,9}$/),
    patterns: prefixes('excluded_patterns', /^6[0-9x]{1,9}$/),
  };
}

export interface PurchasingSettings {
  rule?: ExpenseRule;
  maxAmount?: string;
  purchaseJournalCode: string | null;
  payableAccountId: string | null;
  payableAccountCode: string | null;
  defaultExpenseAccountId: string | null;
  defaultExpenseAccountCode: string | null;
  extraExpensePrefixes: string[];
  /** Texto de la regla de cuentas de gasto (del servidor, en español). */
  expenseRule: string;
}

export function parsePurchasingSettings(raw: unknown): PurchasingSettings {
  if (!isRecord(raw)) throw new ContractError('Configuración de compras no válida');
  return {
    ...(raw['max_amount'] === undefined
      ? {}
      : { maxAmount: nonNegativeDecimal(raw, 'max_amount') }),
    purchaseJournalCode: optionalString(raw, 'purchase_journal_code'),
    payableAccountId: optionalPositiveId(raw, 'payable_account'),
    payableAccountCode: optionalString(raw, 'payable_account_code'),
    defaultExpenseAccountId: optionalPositiveId(raw, 'default_expense_account'),
    defaultExpenseAccountCode: optionalString(raw, 'default_expense_account_code'),
    extraExpensePrefixes: requireArray(raw, 'extra_expense_prefixes').map((item) => {
      if (typeof item !== 'string' || !/^6\d{1,9}$/.test(item)) {
        throw new ContractError('Prefijo de gasto no válido');
      }
      return item;
    }),
    expenseRule: requireString(raw, 'expense_rule'),
    ...(raw['expense_rule_data'] === undefined
      ? {}
      : { rule: parseExpenseRule(raw['expense_rule_data']) }),
  };
}

/** ¿Falta algo de la configuración de compras (diario, proveedores o gasto por defecto)? */
export function missingPurchasingSettings(settings: PurchasingSettings): boolean {
  return (
    settings.purchaseJournalCode === null ||
    settings.payableAccountId === null ||
    settings.defaultExpenseAccountId === null
  );
}

/** purchase_models: prefijos de gasto por defecto y exclusiones (D-131 y D-276). */
export const DEFAULT_EXPENSE_PREFIXES = ['60', '61', '62', '63'] as const;
export const EXCLUDED_EXPENSE_PREFIXES = ['603', '609', '619', '68', '69'] as const;
const EXCLUDED_EXPENSE_REGEX = /^60[0-9]9/;

/** purchase_models.expense_account_allowed: ¿admite una compra la cuenta `code`? */
export function expenseAccountAllowed(
  code: string,
  extraPrefixes: readonly string[],
  rule?: ExpenseRule,
): boolean {
  if (rule) {
    // Cada x representa una cifra. No ejecutar expresiones regulares del servidor.
    const excluded = rule.patterns.some((pattern) => {
      if (code.length < pattern.length) return false;
      for (let i = 0; i < pattern.length; i++) {
        if (pattern[i] !== 'x' && pattern[i] !== code[i]) return false;
      }
      return true;
    });
    return (
      !excluded &&
      !rule.excluded.some((prefix) => code.startsWith(prefix)) &&
      rule.allowed.some((prefix) => code.startsWith(prefix))
    );
  }
  if (EXCLUDED_EXPENSE_PREFIXES.some((prefix) => code.startsWith(prefix))) return false;
  if (EXCLUDED_EXPENSE_REGEX.test(code)) return false;
  if (DEFAULT_EXPENSE_PREFIXES.some((prefix) => code.startsWith(prefix))) return true;
  return extraPrefixes.some((prefix) => code.startsWith(prefix));
}

// --------------------------------------------------------------- libro de recibidas

export interface ReceivedInvoiceRow {
  id: string;
  number: string;
  supplierInvoiceNumber: string;
  supplierInvoiceDate: string;
  registrationDate: string;
  dueDate: string;
  supplierId: string;
  supplierName: string;
  supplierTaxId: string;
  base: string;
  total: string;
  supplierTotal: string;
  journalEntryId: string;
  journalEntryNumber: string;
  outOfDateOrder: boolean;
}

export interface ManualMovement {
  entryId: string;
  entryNumber: string;
  date: string;
  documentReference: string;
  accountCode: string;
  partyName: string | null;
  debit: string;
  credit: string;
}

export interface ReceivedInvoicesBook {
  /** Aviso del servidor (informe interno, POR VERIFICAR). */
  notice: string;
  period: ReportPeriod;
  currency: string;
  /** Foto fija: último número de contabilización incluido (no el de registro). */
  lastPostingNumber: number;
  generatedAt: string;
  page: ReportPageInfo;
  totals: { count: number; base: string; total: string };
  outOfDateOrder: { count: number; notice: string | null };
  ledgerCheck: {
    bookTotal: string;
    invoiceEntriesCredit: string;
    difference: string;
    balanced: boolean;
    journalCode: string | null;
    manual: {
      journalCodes: string[];
      count: number;
      debitTotal: string;
      creditTotal: string;
      net: string;
      truncated: boolean;
      results: ManualMovement[];
    };
  };
  rows: ReceivedInvoiceRow[];
}

function requireStringList(record: Record<string, unknown>, key: string): string[] {
  return requireArray(record, key).map((item) => {
    if (typeof item !== 'string')
      throw new ContractError(`Campo «${key}» no es una lista de textos`);
    return item;
  });
}

function parseBookRow(raw: unknown): ReceivedInvoiceRow {
  if (!isRecord(raw)) throw new ContractError('Fila del libro de recibidas no válida');
  const number = requireString(raw, 'number');
  if (!PURCHASE_NUMBER.test(number)) throw new ContractError('Campo «number» no es un número FC');
  const entryNumber = requireString(raw, 'journal_entry_number');
  if (!ENTRY_NUMBER.test(entryNumber)) {
    throw new ContractError('Campo «journal_entry_number» no es un número de asiento');
  }
  return {
    id: positiveId(raw, 'id'),
    number,
    supplierInvoiceNumber: requireString(raw, 'supplier_invoice_number'),
    supplierInvoiceDate: requireDate(raw, 'supplier_invoice_date'),
    registrationDate: requireDate(raw, 'registration_date'),
    dueDate: requireDate(raw, 'due_date'),
    supplierId: positiveId(raw, 'supplier'),
    supplierName: requireString(raw, 'supplier_name'),
    supplierTaxId: requireString(raw, 'supplier_tax_id'),
    base: requireDecimal(raw, 'base'),
    total: requireDecimal(raw, 'total'),
    supplierTotal: requireDecimal(raw, 'supplier_total'),
    journalEntryId: positiveId(raw, 'journal_entry'),
    journalEntryNumber: entryNumber,
    outOfDateOrder: requireBoolean(raw, 'out_of_date_order'),
  };
}

function parseManualMovement(raw: unknown): ManualMovement {
  if (!isRecord(raw)) throw new ContractError('Movimiento manual no válido');
  return {
    entryId: positiveId(raw, 'entry'),
    entryNumber: requireString(raw, 'entry_number'),
    date: requireDate(raw, 'date'),
    documentReference: requireString(raw, 'document_reference'),
    accountCode: requireString(raw, 'account_code'),
    partyName: optionalString(raw, 'party_name'),
    debit: requireDecimal(raw, 'debit'),
    credit: requireDecimal(raw, 'credit'),
  };
}

export function parseReceivedInvoicesBook(body: unknown): ReceivedInvoicesBook {
  if (!isRecord(body)) throw new ContractError('Libro de facturas recibidas no válido');
  const totals = requireRecord(body, 'totals');
  const order = requireRecord(body, 'out_of_date_order');
  const check = requireRecord(body, 'ledger_check');
  const manual = requireRecord(check, 'manual_movements');
  const difference = requireDecimal(check, 'difference');
  const balanced = requireBoolean(check, 'balanced');
  if (balanced !== /^-?0+(\.0+)?$/.test(difference)) {
    throw new ContractError('Cuadre incoherente con la diferencia');
  }
  const expected = subtractDecimals(
    requireDecimal(check, 'book_total'),
    requireDecimal(check, 'invoice_entries_credit'),
  );
  if (compareDecimals(difference, expected) !== 0) {
    throw new ContractError('Diferencia distinta de libro − abonos de facturas');
  }
  return {
    notice: requireString(body, 'notice'),
    ...parseReportHeader(body),
    lastPostingNumber: requireLastPostingNumber(body),
    generatedAt: instant(body, 'generated_at'),
    page: parseReportPage(body),
    totals: {
      count: requireInteger(totals, 'count'),
      base: requireDecimal(totals, 'base'),
      total: requireDecimal(totals, 'total'),
    },
    outOfDateOrder: {
      count: requireInteger(order, 'count'),
      notice: optionalString(order, 'notice'),
    },
    ledgerCheck: {
      bookTotal: requireDecimal(check, 'book_total'),
      invoiceEntriesCredit: requireDecimal(check, 'invoice_entries_credit'),
      difference,
      balanced,
      journalCode: optionalString(check, 'journal_code'),
      manual: {
        journalCodes: requireStringList(manual, 'journal_codes'),
        count: requireInteger(manual, 'count'),
        debitTotal: requireDecimal(manual, 'debit_total'),
        creditTotal: requireDecimal(manual, 'credit_total'),
        net: requireDecimal(manual, 'net'),
        truncated: requireBoolean(manual, 'truncated'),
        results: requireArray(manual, 'results').map(parseManualMovement),
      },
    },
    rows: requireArray(body, 'results').map(parseBookRow),
  };
}

export interface ReceivedInvoicesQuery {
  /** null: el periodo por defecto del servidor. */
  period: ReportPeriod | null;
  /** Número o proveedor. Los totales siguen siendo los del libro. */
  search?: string;
  page: number;
}

export function receivedInvoicesParams(query: ReceivedInvoicesQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (query.search) params.set('search', query.search);
  if (query.period) {
    params.set('date_from', query.period.dateFrom);
    params.set('date_to', query.period.dateTo);
  }
  params.set('page', String(query.page));
  return params;
}

// ------------------------------------------------------------- errores del servidor

export const PURCHASE_HEADER_FIELDS = [
  'supplier',
  'supplierInvoiceNumber',
  'supplierInvoiceDate',
  'registrationDate',
  'dueDate',
  'supplierTotal',
  'notes',
] as const;
export type PurchaseHeaderField = (typeof PURCHASE_HEADER_FIELDS)[number];
export const PURCHASE_LINE_FIELDS = [
  'description',
  'quantity',
  'unitPrice',
  'discountPercent',
  'account',
  'line',
] as const;
export type PurchaseLineField = (typeof PURCHASE_LINE_FIELDS)[number];

export interface PurchaseErrors {
  header: Partial<Record<PurchaseHeaderField, string>>;
  /** Por índice de línea (0 = primera). */
  lines: Record<number, Partial<Record<PurchaseLineField, string>>>;
  general: string[];
}

const HEADER_KEYS: Record<string, PurchaseHeaderField> = {
  supplier: 'supplier',
  supplier_invoice_number: 'supplierInvoiceNumber',
  supplier_invoice_date: 'supplierInvoiceDate',
  registration_date: 'registrationDate',
  due_date: 'dueDate',
  supplier_total: 'supplierTotal',
  notes: 'notes',
};

const LINE_KEYS: Record<string, PurchaseLineField> = {
  description: 'description',
  quantity: 'quantity',
  unit_price: 'unitPrice',
  discount_percent: 'discountPercent',
  account: 'account',
};

/**
 * Reglas de purchase_services.py que llegan como `detail`: el principio del mensaje dice
 * su campo. Para respuestas antiguas sin campo explícito, `purchaseInvoiceContract.test.ts`
 * comprueba que cada prefijo sigue en Python. El orden importa (el más largo primero).
 */
export const PURCHASE_DETAIL_HEADER_PREFIXES: readonly (readonly [string, PurchaseHeaderField])[] =
  [
    ['El proveedor ya tiene registrada', 'supplierInvoiceNumber'],
    ['El número de la factura del proveedor', 'supplierInvoiceNumber'],
    ['Ese número de factura del proveedor', 'supplierInvoiceNumber'],
    ['El proveedor', 'supplier'],
    ['El tercero', 'supplier'],
    ['La fecha de la factura del proveedor', 'supplierInvoiceDate'],
    ['La fecha de registro', 'registrationDate'],
    ['La fecha de vencimiento', 'dueDate'],
    ['El vencimiento', 'dueDate'],
    ['La base sin IVA de la factura del proveedor', 'supplierTotal'],
    ['Las observaciones', 'notes'],
  ];

export const PURCHASE_DETAIL_LINE_PREFIXES: readonly (readonly [string, PurchaseLineField])[] = [
  ['la descripción', 'description'],
  ['la cantidad', 'quantity'],
  ['el precio unitario', 'unitPrice'],
  ['el descuento', 'discountPercent'],
  ['la cuenta', 'account'],
  ['indica la cuenta', 'account'],
];

/** Errores de un 400 de crear o editar: por campo, por línea y generales. */
export function parsePurchaseErrors(body: unknown): PurchaseErrors {
  return parseDocumentErrors<PurchaseHeaderField, PurchaseLineField>(body, {
    headerKeys: HEADER_KEYS,
    lineKeys: LINE_KEYS,
    headerPrefixes: PURCHASE_DETAIL_HEADER_PREFIXES,
    linePrefixes: PURCHASE_DETAIL_LINE_PREFIXES,
  });
}
