/**
 * Contrato de asientos, diarios y de los informes «Libro diario» y «Centralización»
 * (backend/apps/accounting: serializers.py, views.py, report_views.py). Único módulo que
 * conoce sus nombres de campo.
 *
 * Formatos:
 *   JournalSerializer: { id, code, name, is_active, created_at }
 *   EntrySerializer (lista, paginación de DRF de 50): { id, number, registration_number,
 *     fiscal_year, journal, journal_code, year, sequence_number, date, description,
 *     document_reference, document_date, line_count, reversal_of, reversal_of_number,
 *     reversed_by, reversed_by_number, created_at }
 *     Incluye total_debit, total_credit y source (D-146).
 *   EntryDetailSerializer: lo mismo + created_by_email (el lector no lo recibe, D-093) +
 *     lines: [{ line_no, account, account_code, account_name, debit, credit,
 *     description, currency, amount_currency, exchange_rate, party, party_code,
 *     party_name }]
 *     Debe y Haber en moneda base, como texto con 2 decimales («1837500.00»). Moneda
 *     extranjera opcional (los tres a la vez): `exchange_rate` = unidades de moneda base
 *     por unidad de la extranjera; la coherencia y el redondeo están POR VERIFICAR, así
 *     que aquí solo se muestran, sin ninguna regla.
 *   Número de registro (migración 0021): vuelve a 1 en cada ejercicio; `fiscal_year` es
 *     el id del ejercicio. El orden «por registro» es (ejercicio, número).
 *   Storno (migración 0021): la reversión repite las líneas del original en la misma
 *     columna con TODOS los importes en negativo (también `amount_currency`), así que sus
 *     totales son negativos. Solo una reversión puede llevar negativos. Las reversiones
 *     anteriores a la 0021 (Debe y Haber intercambiados, importes positivos) siguen siendo
 *     válidas: un asiento de reversión lleva todos sus importes con el mismo signo.
 *   GET entries/?date_from=&date_to=&order=number|registration|date&journal=&page=
 *     (parámetros estrictos: desconocidos o repetidos → 400).
 *   POST entries/ (Idempotency-Key opcional): { journal, date, description,
 *     document_reference, document_date?, lines: [{ account, debit?, credit?,
 *     description?, party? }] } (2..500 líneas; importes como texto).
 *   POST entries/{id}/reverse/ (Idempotency-Key opcional): { date, document_reference,
 *     document_date?, description? }.
 *   reports/general-journal/?date_from=&date_to=&order=date|registration&page=&page_size=
 *   reports/centralization/?date_from=&date_to=
 */
import { compareDecimals, sumDecimals } from '../format/decimalMath';
import {
  ContractError,
  CURRENCY_CODE,
  type DebitCredit,
  isNegativeDecimal,
  isRecord,
  requireFiscalYearId,
  requireLastPostingNumber,
  validationEntries,
  optionalString,
  parseDebitCredit,
  parseReportHeader,
  parseReportPage,
  type ReportPageInfo,
  type ReportPeriod,
  requireArray,
  requireBoolean,
  requireDate,
  requireDecimal,
  requireInteger,
  requireRecord,
  requireString,
} from './contract';

// ---------------------------------------------------------------------------- comunes

/** Id de la base: entero positivo (no texto, no cero ni negativo). */
export function positiveId(record: Record<string, unknown>, key: string): string {
  const value = record[key];
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 1) {
    throw new ContractError(`Campo «${key}» no es un identificador positivo`);
  }
  return String(value);
}

function optionalPositiveId(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : positiveId(record, key);
}

/** models.JOURNAL_CODE_REGEX: de 2 a 5 letras mayúsculas o dígitos, empieza por letra. */
const JOURNAL_CODE = /^[A-Z][A-Z0-9]{1,4}$/;

function journalCode(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (!JOURNAL_CODE.test(value))
    throw new ContractError(`Campo «${key}» no es un código de diario`);
  return value;
}

/** Líneas numeradas 1..n, sin huecos ni repetidas, en orden. */
function checkLineNumbers(lines: readonly { lineNo: number }[]): void {
  lines.forEach((line, index) => {
    if (line.lineNo !== index + 1) throw new ContractError('Líneas del asiento mal numeradas');
  });
}

/** Una reversión trae a la vez el id y el número del asiento que revierte. */
function checkPair(id: string | null, number: string | null, what: string): void {
  if ((id === null) !== (number === null)) throw new ContractError(what);
}

// ---------------------------------------------------------------------------- diarios

export interface Journal {
  id: string;
  /** De 2 a 5 letras mayúsculas o dígitos (VE, OD, BAN1). */
  code: string;
  name: string;
  isActive: boolean;
}

export function parseJournal(raw: unknown): Journal {
  if (!isRecord(raw)) throw new ContractError('Diario no válido');
  return {
    id: positiveId(raw, 'id'),
    code: journalCode(raw, 'code'),
    name: requireString(raw, 'name'),
    isActive: requireBoolean(raw, 'is_active'),
  };
}

// --------------------------------------------------------------------------- asientos

/** Número visible: `{diario}-{año}-{número de 6 cifras o más}` (models.format_entry_number). */
const ENTRY_NUMBER = /^[A-Z][A-Z0-9]{1,4}-\d{4}-\d{6,}$/;

function entryNumber(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (!ENTRY_NUMBER.test(value))
    throw new ContractError(`Campo «${key}» no es un número de asiento`);
  return value;
}

function optionalEntryNumber(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : entryNumber(record, key);
}

function optionalDate(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : requireDate(record, key);
}

/** Asiento tal como lo da la lista (sin líneas). */
export interface EntrySummary {
  partial?: boolean;
  hasPartials?: boolean;
  operationDate?: string;
  totals?: DebitCredit;
  source?: 'sales_invoice' | 'purchase_invoice' | null;
  id: string;
  /** «OD-2026-000012». */
  number: string;
  /**
   * Número de registro: correlativo de la empresa en su ejercicio, común a todos los
   * diarios; vuelve a 1 en cada ejercicio (migración 0021).
   */
  registrationNumber: number;
  /** Ejercicio al que pertenece el número de registro (id). */
  fiscalYearId: string;
  journalId: string;
  journalCode: string;
  date: string;
  description: string;
  documentReference: string;
  documentDate: string | null;
  lineCount: number;
  /** Si es una reversión: el asiento que revierte. */
  reversalOfId: string | null;
  reversalOfNumber: string | null;
  /** Si ya está revertido: su reversión. */
  reversedById: string | null;
  reversedByNumber: string | null;
  /**
   * Corrección por storno del asiento `reversalOfNumber`: mismas líneas y columnas con los
   * importes en negativo. false en los asientos normales y en las reversiones anteriores
   * a la migración 0021 (Debe y Haber intercambiados). En la lista se deduce de los
   * totales (negativos); en el detalle, de las líneas.
   */
  storno: boolean;
  /** Instante ISO de la contabilización. */
  createdAt: string;
}

/** Datos de moneda extranjera de una línea (solo informativos, POR VERIFICAR). */
export interface ForeignAmount {
  currency: string;
  amount: string;
  /** Unidades de moneda base por una unidad de `currency`. */
  exchangeRate: string;
}

export interface EntryLineParty {
  id: string;
  /** '' si el tercero no tiene código. */
  code: string;
  name: string;
}

export interface EntryLine {
  remaining?: string;
  originalLineNo?: number;
  lineNo: number;
  accountId: string;
  accountCode: string;
  accountName: string;
  /** En moneda base. */
  debit: string;
  credit: string;
  description: string;
  foreign: ForeignAmount | null;
  party: EntryLineParty | null;
}

export interface EntryDetail extends EntrySummary {
  corrections?: { id: string; number: string; date: string }[];
  /** Quién lo contabilizó; null si el rol no ve los emails internos (D-093). */
  createdByEmail: string | null;
  lines: EntryLine[];
}

/** Importes de una línea con signo: Debe, Haber y, si lo hay, el de moneda extranjera. */
function signedAmounts(line: { debit: string; credit: string; foreign?: ForeignAmount | null }) {
  return [line.debit, line.credit, ...(line.foreign ? [line.foreign.amount] : [])];
}

/**
 * Comprueba los signos de las líneas y dice si el asiento es un storno. Un asiento que no
 * es reversión no lleva negativos; una reversión lleva todos sus importes negativos
 * (storno) o todos positivos (reversión anterior a la 0021), nunca mezclados.
 */
function checkLineSigns(
  isReversal: boolean,
  lines: readonly { debit: string; credit: string; foreign?: ForeignAmount | null }[],
): boolean {
  const amounts = lines.flatMap(signedAmounts);
  const negative = amounts.some(isNegativeDecimal);
  if (!negative) return false;
  if (!isReversal) {
    throw new ContractError('Importes negativos en un asiento que no es una corrección');
  }
  if (amounts.some((value) => compareDecimals(value, '0') > 0)) {
    throw new ContractError('Corrección con importes positivos y negativos mezclados');
  }
  return true;
}

function parseSummaryFields(raw: Record<string, unknown>): EntrySummary {
  const reversalOfId = optionalPositiveId(raw, 'reversal_of');
  const reversedById = optionalPositiveId(raw, 'reversed_by');
  const reversalOfNumber = optionalEntryNumber(raw, 'reversal_of_number');
  const reversedByNumber = optionalEntryNumber(raw, 'reversed_by_number');
  checkPair(reversalOfId, reversalOfNumber, 'Reversión sin su número');
  checkPair(reversedById, reversedByNumber, 'Asiento revertido sin el número de su reversión');
  const createdAt = requireString(raw, 'created_at');
  if (Number.isNaN(new Date(createdAt).getTime())) {
    throw new ContractError('Campo «created_at» no es un instante');
  }
  const source = raw['source'];
  if (source != null && source !== 'sales_invoice' && source !== 'purchase_invoice')
    throw new ContractError('Origen de asiento desconocido');
  let totals;
  if (raw['total_debit'] !== undefined || raw['total_credit'] !== undefined) {
    const debit = requireDecimal(raw, 'total_debit');
    const credit = requireDecimal(raw, 'total_credit');
    // Positivos; negativos solo en una corrección por storno. Nunca cero.
    const sign = compareDecimals(debit, '0');
    if (compareDecimals(debit, credit) !== 0 || sign === 0 || (sign < 0 && reversalOfId === null))
      throw new ContractError('Totales del asiento incoherentes');
    totals = { debit, credit };
  }
  return {
    ...(source !== undefined ? { source } : {}),
    ...(totals ? { totals } : {}),
    id: positiveId(raw, 'id'),
    number: entryNumber(raw, 'number'),
    ...(raw['is_partial'] === true ? { partial: true } : {}),
    ...(raw['has_partials'] === true ? { hasPartials: true } : {}),
    registrationNumber: requireInteger(raw, 'registration_number'),
    fiscalYearId: requireFiscalYearId(raw),
    journalId: positiveId(raw, 'journal'),
    journalCode: journalCode(raw, 'journal_code'),
    date: requireDate(raw, 'date'),
    ...(raw['operation_date'] != null ? { operationDate: requireDate(raw, 'operation_date') } : {}),
    description: requireString(raw, 'description'),
    documentReference: requireString(raw, 'document_reference'),
    documentDate: optionalDate(raw, 'document_date'),
    lineCount: requireInteger(raw, 'line_count'),
    reversalOfId,
    reversalOfNumber,
    reversedById,
    reversedByNumber,
    storno: totals !== undefined && compareDecimals(totals.debit, '0') < 0,
    createdAt,
  };
}

export function parseEntrySummary(raw: unknown): EntrySummary {
  if (!isRecord(raw)) throw new ContractError('Asiento no válido');
  return parseSummaryFields(raw);
}

function parseForeign(raw: Record<string, unknown>): ForeignAmount | null {
  const keys = ['currency', 'amount_currency', 'exchange_rate'] as const;
  const present = keys.filter((key) => raw[key] !== null && raw[key] !== undefined);
  if (present.length === 0) return null;
  if (present.length !== keys.length) throw new ContractError('Moneda extranjera incompleta');
  const currency = requireString(raw, 'currency');
  if (!CURRENCY_CODE.test(currency)) throw new ContractError('Moneda de la línea no válida');
  return {
    currency,
    amount: requireDecimal(raw, 'amount_currency'),
    exchangeRate: requireDecimal(raw, 'exchange_rate'),
  };
}

function parseLineParty(raw: Record<string, unknown>): EntryLineParty | null {
  const id = optionalPositiveId(raw, 'party');
  if (id === null) return null;
  return {
    id,
    code: optionalString(raw, 'party_code') ?? '',
    name: requireString(raw, 'party_name'),
  };
}

function parseEntryLine(raw: unknown): EntryLine {
  if (!isRecord(raw)) throw new ContractError('Línea de asiento no válida');
  return {
    ...(raw['remaining'] !== undefined ? { remaining: requireDecimal(raw, 'remaining') } : {}),
    ...(raw['original_line_no'] !== undefined
      ? { originalLineNo: requireInteger(raw, 'original_line_no') }
      : {}),
    lineNo: requireInteger(raw, 'line_no'),
    accountId: positiveId(raw, 'account'),
    accountCode: requireString(raw, 'account_code'),
    accountName: requireString(raw, 'account_name'),
    debit: requireDecimal(raw, 'debit'),
    credit: requireDecimal(raw, 'credit'),
    description: requireString(raw, 'description'),
    foreign: parseForeign(raw),
    party: parseLineParty(raw),
  };
}

export function parseEntryDetail(raw: unknown): EntryDetail {
  if (!isRecord(raw)) throw new ContractError('Asiento no válido');
  const summary = parseSummaryFields(raw);
  const lines = requireArray(raw, 'lines').map(parseEntryLine);
  if (lines.length !== summary.lineCount) {
    throw new ContractError('El asiento no trae todas sus líneas (line_count)');
  }
  checkLineNumbers(lines);
  const storno = checkLineSigns(summary.reversalOfId !== null, lines);
  if (summary.partial || lines.some((l) => l.originalLineNo !== undefined)) {
    const origins = new Set(lines.map((l) => l.originalLineNo));
    if (
      !storno ||
      origins.size !== lines.length ||
      lines.some((l) => !l.originalLineNo || l.originalLineNo < 1 || l.foreign)
    ) {
      throw new ContractError('Asignaciones de storno incoherentes');
    }
  }
  if (summary.hasPartials) {
    if (summary.reversalOfId || requireArray(raw, 'corrections').length === 0) {
      throw new ContractError('Historial de correcciones incompleto');
    }
    const debit: string[] = [];
    const credit: string[] = [];
    for (const line of lines) {
      const amount = line.remaining;
      const isDebit = compareDecimals(line.debit, '0') > 0;
      if (
        line.foreign ||
        amount === undefined ||
        compareDecimals(amount, '0') < 0 ||
        compareDecimals(amount, isDebit ? line.debit : line.credit) > 0
      ) {
        throw new ContractError('Saldo de línea no válido');
      }
      (isDebit ? debit : credit).push(amount);
    }
    const balance = sumDecimals(debit);
    if (
      compareDecimals(balance, sumDecimals(credit)) !== 0 ||
      (compareDecimals(balance, '0') === 0) !== (summary.reversedById !== null)
    ) {
      throw new ContractError('Saldo de asiento incoherente');
    }
  }
  if (summary.totals && compareDecimals(summary.totals.debit, '0') < 0 !== storno) {
    throw new ContractError('Totales del asiento incoherentes con sus líneas');
  }
  return {
    ...summary,
    ...(summary.hasPartials
      ? {
          corrections: requireArray(raw, 'corrections').map((item) => {
            if (!isRecord(item)) throw new ContractError('Corrección no válida');
            return {
              id: positiveId(item, 'id'),
              number: entryNumber(item, 'number'),
              date: requireDate(item, 'date'),
            };
          }),
        }
      : {}),
    createdByEmail: optionalString(raw, 'created_by_email'),
    lines,
    storno,
  };
}

export const ENTRY_ORDERS = ['number', 'registration', 'date'] as const;
export type EntryOrder = (typeof ENTRY_ORDERS)[number];

export interface EntryListQuery {
  search?: string;
  /** '' = sin límite. */
  dateFrom: string;
  dateTo: string;
  order: EntryOrder;
  page: number;
}

/** Parámetros de `GET entries/` (estrictos: solo los que el backend conoce, sin repetir). */
export function entryListParams(query: EntryListQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (query.dateFrom !== '') params.set('date_from', query.dateFrom);
  if (query.dateTo !== '') params.set('date_to', query.dateTo);
  if (query.search) params.set('search', query.search);
  if (query.order !== 'number') params.set('order', query.order);
  params.set('page', String(query.page));
  return params;
}

/** models.MAX_ENTRY_LINES */
export const MAX_ENTRY_LINES = 500;
/** EntryCreateSerializer: al menos dos líneas. */
export const MIN_ENTRY_LINES = 2;
/** models.DOCUMENT_REFERENCE_MAX_LENGTH */
export const DOCUMENT_REFERENCE_MAX_LENGTH = 100;
/** Concepto del asiento y de cada línea (max_length=255). */
export const DESCRIPTION_MAX_LENGTH = 255;

export interface EntryLineInput {
  accountId: string;
  /** Importes en texto decimal; '' en el lado que no lleva importe. */
  debit: string;
  credit: string;
  description: string;
  partyId: string | null;
}

export interface EntryInput {
  operationDate?: string;
  journalId: string;
  date: string;
  description: string;
  documentReference: string;
  /** '' = sin fecha de justificante. */
  documentDate: string;
  lines: EntryLineInput[];
}

/**
 * EntryCreateSerializer. Solo moneda base (decisión del usuario): nunca se envían
 * `currency`, `amount_currency` ni `exchange_rate`. El lado sin importe no se envía
 * (el backend lo pone a 0); el tercero, solo si lo hay.
 */
export function entryCreateBody(input: EntryInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    journal: Number(input.journalId),
    date: input.date,
    description: input.description,
    document_reference: input.documentReference,
    lines: input.lines.map((line) => {
      const out: Record<string, unknown> = { account: Number(line.accountId) };
      if (line.debit !== '') out['debit'] = line.debit;
      if (line.credit !== '') out['credit'] = line.credit;
      if (line.description !== '') out['description'] = line.description;
      if (line.partyId !== null) out['party'] = Number(line.partyId);
      return out;
    }),
  };
  if (input.operationDate) body['operation_date'] = input.operationDate;
  if (input.documentDate !== '') body['document_date'] = input.documentDate;
  return body;
}

export interface ReverseInput {
  allocations?: { line_no: number; amount: string }[];
  previousCorrections?: number;
  date: string;
  documentReference: string;
  /** '' = sin fecha de justificante. */
  documentDate: string;
  /** '' = el del backend («Reversión del asiento …»). */
  description: string;
}

/** EntryReverseSerializer. */
export function entryReverseBody(input: ReverseInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    date: input.date,
    document_reference: input.documentReference,
  };
  if (input.documentDate !== '') body['document_date'] = input.documentDate;
  if (input.allocations) body['allocations'] = input.allocations;
  if (input.previousCorrections) body['previous_corrections'] = input.previousCorrections;
  if (input.description !== '') body['description'] = input.description;
  return body;
}

// ------------------------------------------------------------- errores del servidor

export const ENTRY_HEADER_FIELDS = [
  'journal',
  'date',
  'documentReference',
  'documentDate',
  'description',
] as const;
export type EntryHeaderField = (typeof ENTRY_HEADER_FIELDS)[number];
export const ENTRY_LINE_FIELDS = ['account', 'party', 'amount', 'description', 'line'] as const;
export type EntryLineField = (typeof ENTRY_LINE_FIELDS)[number];

export interface EntryErrors {
  header: Partial<Record<EntryHeaderField, string>>;
  /** Por índice de línea (0 = primera línea). `line`: error de la línea sin campo. */
  lines: Record<number, Partial<Record<EntryLineField, string>>>;
  /** Lo que no es de ningún campo (p. ej. «El asiento no cuadra…»). */
  general: string[];
}

const HEADER_KEYS: Record<string, EntryHeaderField> = {
  journal: 'journal',
  date: 'date',
  document_reference: 'documentReference',
  document_date: 'documentDate',
  description: 'description',
};

const LINE_KEYS: Record<string, EntryLineField> = {
  account: 'account',
  party: 'party',
  debit: 'amount',
  credit: 'amount',
  description: 'description',
};

/**
 * Reglas de `services.py` que llegan como `detail` (sin campo): el principio del
 * mensaje dice a qué campo van. Compatibilidad con respuestas antiguas sin códigos.
 * `entryContract.test.ts` comprueba que cada prefijo sigue en services.py.
 */
export const ENTRY_DETAIL_HEADER_PREFIXES: readonly (readonly [string, EntryHeaderField])[] = [
  ['No se puede contabilizar con fecha', 'date'],
  ['La fecha del asiento', 'date'],
  ['La reversión no puede tener fecha anterior', 'date'],
  ['La fecha del justificante', 'documentDate'],
  ['La referencia del justificante', 'documentReference'],
  ['Esa referencia de justificante', 'documentReference'],
  ['El justificante ', 'documentReference'],
  ['El concepto del asiento', 'description'],
  ['El diario', 'journal'],
];

/** Dentro de «Línea N: …», el campo según el resto del mensaje. */
export const ENTRY_DETAIL_LINE_PREFIXES: readonly (readonly [string, EntryLineField])[] = [
  ['la cuenta', 'account'],
  ['el tercero', 'party'],
  ['el concepto', 'description'],
  ['Debe', 'amount'],
  ['Haber', 'amount'],
  ['indica un importe', 'amount'],
];

const LINE_MESSAGE = /^Línea (\d+): (.*)$/s;

function messagesOf(value: unknown): string[] {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.filter((item): item is string => typeof item === 'string');
  return [];
}

function append<K extends string>(target: Partial<Record<K, string>>, key: K, message: string) {
  const previous = target[key];
  target[key] = previous ? `${previous} ${message}` : message;
}

function lineErrors(errors: EntryErrors, index: number) {
  errors.lines[index] ??= {};
  return errors.lines[index];
}

function placeDetail(errors: EntryErrors, message: string) {
  const line = LINE_MESSAGE.exec(message);
  if (line) {
    const index = Number(line[1]) - 1;
    const rest = line[2] ?? '';
    const field = ENTRY_DETAIL_LINE_PREFIXES.find(([prefix]) => rest.startsWith(prefix))?.[1];
    append(lineErrors(errors, index), field ?? 'line', rest);
    return;
  }
  const header = ENTRY_DETAIL_HEADER_PREFIXES.find(([prefix]) => message.startsWith(prefix));
  if (header) append(errors.header, header[1], message);
  else errors.general.push(message);
}

/**
 * Errores de un 400 del alta o de la reversión: por campo de la cabecera, por línea
 * (`{"lines": {"0": {"debit": [...]}}}` o «Línea 3: …») y generales.
 */
export function parseEntryErrors(body: unknown): EntryErrors {
  const errors: EntryErrors = { header: {}, lines: {}, general: [] };
  if (!isRecord(body)) return errors;
  for (const [key, value] of validationEntries(body, true)) {
    if (key === 'lines') {
      if (isRecord(value)) {
        for (const [indexText, lineValue] of Object.entries(value)) {
          const index = Number(indexText);
          if (!Number.isInteger(index) || index < 0 || !isRecord(lineValue)) continue;
          for (const [lineKey, messages] of Object.entries(lineValue)) {
            const field = LINE_KEYS[lineKey] ?? 'line';
            for (const message of messagesOf(messages)) {
              append(lineErrors(errors, index), field, message);
            }
          }
        }
      } else {
        errors.general.push(...messagesOf(value));
      }
      continue;
    }
    const messages = messagesOf(value);
    if (key === 'detail' || key === 'non_field_errors') {
      for (const message of messages) placeDetail(errors, message);
      continue;
    }
    const field = HEADER_KEYS[key];
    for (const message of messages) {
      if (field) append(errors.header, field, message);
      else errors.general.push(message);
    }
  }
  return errors;
}

// --------------------------------------------------------------------------- informes

export const GENERAL_JOURNAL_ORDERS = ['date', 'registration'] as const;
export type GeneralJournalOrder = (typeof GENERAL_JOURNAL_ORDERS)[number];

export interface GeneralJournalLine {
  lineNo: number;
  accountId: string;
  accountCode: string;
  accountName: string;
  debit: string;
  credit: string;
  description: string;
}

export interface GeneralJournalEntry {
  id: string;
  /** Número de registro en su ejercicio (vuelve a 1 en cada ejercicio). */
  registrationNumber: number;
  fiscalYearId: string;
  number: string;
  journalCode: string;
  date: string;
  description: string;
  documentReference: string;
  documentDate: string | null;
  reversalOfId: string | null;
  reversalOfNumber: string | null;
  lines: GeneralJournalLine[];
  /** Corrección por storno (importes en negativo). */
  storno: boolean;
}

/**
 * Foto fija del informe: último número de contabilización incluido (serie global de la
 * empresa, sin reinicio; no el número de registro, que es por ejercicio) y cuándo se
 * generó.
 */
export interface ReportSnapshot {
  lastPostingNumber: number;
  generatedAt: string;
}

export interface GeneralJournal {
  period: ReportPeriod;
  currency: string;
  snapshot: ReportSnapshot;
  order: GeneralJournalOrder;
  page: ReportPageInfo;
  /** De todo el periodo (todas las páginas), calculados por el servidor. */
  totals: DebitCredit;
  entries: GeneralJournalEntry[];
}

export function parseSnapshot(body: Record<string, unknown>): ReportSnapshot {
  const generatedAt = requireString(body, 'generated_at');
  if (Number.isNaN(new Date(generatedAt).getTime())) {
    throw new ContractError('Campo «generated_at» no es un instante');
  }
  return {
    lastPostingNumber: requireLastPostingNumber(body),
    generatedAt,
  };
}

function parseGeneralJournalEntry(raw: unknown): GeneralJournalEntry {
  if (!isRecord(raw)) throw new ContractError('Asiento del libro diario no válido');
  const reversalOfId = optionalPositiveId(raw, 'reversal_of');
  const reversalOfNumber = optionalEntryNumber(raw, 'reversal_of_number');
  checkPair(reversalOfId, reversalOfNumber, 'Reversión sin su número en el libro diario');
  const entry = {
    id: positiveId(raw, 'id'),
    registrationNumber: requireInteger(raw, 'registration_number'),
    fiscalYearId: requireFiscalYearId(raw),
    number: entryNumber(raw, 'number'),
    journalCode: journalCode(raw, 'journal_code'),
    date: requireDate(raw, 'date'),
    description: requireString(raw, 'description'),
    documentReference: requireString(raw, 'document_reference'),
    documentDate: optionalDate(raw, 'document_date'),
    reversalOfId,
    reversalOfNumber,
    lines: requireArray(raw, 'lines').map((item) => {
      if (!isRecord(item)) throw new ContractError('Línea del libro diario no válida');
      return {
        lineNo: requireInteger(item, 'line_no'),
        accountId: positiveId(item, 'account'),
        accountCode: requireString(item, 'account_code'),
        accountName: requireString(item, 'account_name'),
        debit: requireDecimal(item, 'debit'),
        credit: requireDecimal(item, 'credit'),
        description: requireString(item, 'description'),
      };
    }),
  };
  checkLineNumbers(entry.lines);
  return { ...entry, storno: checkLineSigns(reversalOfId !== null, entry.lines) };
}

function isGeneralJournalOrder(value: unknown): value is GeneralJournalOrder {
  return typeof value === 'string' && (GENERAL_JOURNAL_ORDERS as readonly string[]).includes(value);
}

export function parseGeneralJournal(body: unknown): GeneralJournal {
  if (!isRecord(body)) throw new ContractError('Libro diario no válido');
  const order = body['order'];
  if (!isGeneralJournalOrder(order)) throw new ContractError('Orden del libro diario desconocido');
  return {
    ...parseReportHeader(body),
    snapshot: parseSnapshot(body),
    order,
    page: parseReportPage(body),
    totals: parseDebitCredit(requireRecord(body, 'totals')),
    entries: requireArray(body, 'results').map(parseGeneralJournalEntry),
  };
}

export interface CentralizationJournalRow extends DebitCredit {
  journalId: string;
  journalCode: string;
  journalName: string;
  journalIsActive: boolean;
}

export interface CentralizationMonth {
  year: number;
  /** 1..12 */
  month: number;
  /** El periodo no cubre el mes entero. */
  partial: boolean;
  journals: CentralizationJournalRow[];
  totals: DebitCredit;
}

export interface Centralization {
  period: ReportPeriod;
  currency: string;
  snapshot: ReportSnapshot;
  months: CentralizationMonth[];
  /** Total de cada diario en el periodo. */
  journals: CentralizationJournalRow[];
  totals: DebitCredit;
}

function parseCentralizationRow(raw: unknown): CentralizationJournalRow {
  if (!isRecord(raw)) throw new ContractError('Fila de la centralización no válida');
  return {
    journalId: positiveId(raw, 'journal'),
    journalCode: journalCode(raw, 'journal_code'),
    journalName: requireString(raw, 'journal_name'),
    journalIsActive: requireBoolean(raw, 'journal_is_active'),
    ...parseDebitCredit(raw),
  };
}

export function parseCentralization(body: unknown): Centralization {
  if (!isRecord(body)) throw new ContractError('Centralización no válida');
  return {
    ...parseReportHeader(body),
    snapshot: parseSnapshot(body),
    months: requireArray(body, 'months').map((raw) => {
      if (!isRecord(raw)) throw new ContractError('Mes de la centralización no válido');
      const month = requireInteger(raw, 'month');
      if (month < 1 || month > 12) throw new ContractError('Mes fuera de rango');
      return {
        year: requireInteger(raw, 'year'),
        month,
        partial: requireBoolean(raw, 'partial'),
        journals: requireArray(raw, 'journals').map(parseCentralizationRow),
        totals: parseDebitCredit(requireRecord(raw, 'totals')),
      };
    }),
    journals: requireArray(body, 'journals').map(parseCentralizationRow),
    totals: parseDebitCredit(requireRecord(body, 'totals')),
  };
}

export interface GeneralJournalQuery {
  /** null: el periodo por defecto del servidor (1 de enero a hoy). */
  period: ReportPeriod | null;
  order: GeneralJournalOrder;
  /** Número, concepto o referencia. Los totales siguen siendo los del periodo. */
  search?: string;
  page: number;
}

export function generalJournalParams(query: GeneralJournalQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (query.period) {
    params.set('date_from', query.period.dateFrom);
    params.set('date_to', query.period.dateTo);
  }
  params.set('order', query.order);
  if (query.search) params.set('search', query.search);
  params.set('page', String(query.page));
  return params;
}

export function centralizationParams(period: ReportPeriod | null): URLSearchParams {
  const params = new URLSearchParams();
  if (period) {
    params.set('date_from', period.dateFrom);
    params.set('date_to', period.dateTo);
  }
  return params;
}
