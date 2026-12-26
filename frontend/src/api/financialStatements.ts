/**
 * Balance, cuenta de resultados y flujos de tesorería de un ejercicio (backend/apps/accounting/statements.py).
 * El servidor calcula todo; aquí solo se comprueba que lo recibido es coherente.
 */
import { compareDecimals, subtractDecimals } from '../format/decimalMath';
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  isRecord,
  type ReportPeriod,
  parseReportHeader,
  requireArray,
  requireBoolean,
  requireDate,
  requireDecimal,
  requireInteger,
  requireRecord,
  requireString,
} from './contract';
import { parseSnapshot, positiveId, type ReportSnapshot } from './entryContract';

export const STATEMENT_KINDS = ['line', 'group', 'total', 'grand_total'] as const;
export type StatementKind = (typeof STATEMENT_KINDS)[number];

export interface StatementAmounts {
  /** Solo en el activo. */
  gross: string | null;
  depreciation: string | null;
  amount: string;
  /** null: la empresa no tiene ejercicio anterior. */
  previous: string | null;
}

export interface StatementAccount extends StatementAmounts {
  id: string;
  code: string;
  name: string;
}

export interface StatementLine extends StatementAmounts {
  ref: string;
  kind: StatementKind;
  label: string;
  sign: string;
  accounts: StatementAccount[];
}

export interface StatementYear extends ReportPeriod {
  id: string;
  months: number;
}

export interface StatementChecks {
  difference: string;
  pendingResult: string;
  customersInCredit: string;
  suppliersInDebit: string;
  /** Tesorería del balance al cierre menos la que dan los flujos. */
  cashDifference: string;
}

export interface StatementEntry {
  id: string;
  number: string;
}

export interface UnassignedAccount {
  id: string;
  code: string;
  name: string;
  reason: 'no_line' | 'wrong_side';
  /** Debe − Haber. */
  balance: string;
  previous: string | null;
}

export const NOTE_STATUSES = [
  'included',
  'text_only',
  'separate',
  'missing',
  'empty',
  'unknown',
] as const;
export type NoteStatus = (typeof NOTE_STATUSES)[number];

export interface NoteAccount {
  id: string;
  code: string;
  name: string;
  amount: string;
  previous: string | null;
}

export interface NoteRow {
  kind: StatementKind;
  label: string;
  amount: string;
  previous: string | null;
  /** En % o en importe, según la nota. null: sin importe anterior con el que comparar. */
  variation: string | null;
  /** Variación que conviene explicar. */
  notable: boolean;
  accounts: NoteAccount[];
}

/** Lo escrito en un apartado. Versión 0: todavía no hay nada. */
export interface NoteText {
  text: string;
  declared: boolean;
  version: number;
  savedAt: string | null;
  /** Vacío si nadie ha escrito o si el rol no puede ver quién. */
  author: string;
}

export interface StatementNote {
  code: string;
  label: string;
  status: NoteStatus;
  /** La variación va en %; si no, en importe. */
  percent: boolean;
  tables: { title: string; rows: NoteRow[] }[];
  text: NoteText;
}

/** Apartado de la nota 2 («2A» es la declaración de conformidad). */
export interface MandatoryPart extends NoteText {
  section: string;
  label: string;
}

/** Estado de la declaración de conformidad. */
export interface NoteDeclaration {
  valid: boolean;
  /** Se declaró, pero después cambiaron las cifras o los textos. */
  expired: boolean;
  /** Huella de lo que se está viendo: se devuelve al declarar. */
  basis: string;
}

export const MANDATORY_NOTE = '2';
export const DECLARATION = '2A';
/** Reglas y métodos contables. */
export const METHODS = '2B';
/** `MAX_TEXT` de backend/apps/accounting/notes.py. */
export const NOTE_MAX_LENGTH = 5000;

export interface FinancialStatements {
  company: { name: string; taxId: string };
  period: ReportPeriod;
  currency: string;
  snapshot: ReportSnapshot;
  year: StatementYear;
  previousYear: StatementYear | null;
  provisional: boolean;
  assets: StatementLine[];
  liabilities: StatementLine[];
  income: StatementLine[];
  cashFlows: StatementLine[];
  unassigned: UnassignedAccount[];
  sharedAccounts: string[];
  /** Asientos que saldan las clases 6 a 8 contra la 13: no cuentan en los resultados. */
  closingEntries: StatementEntry[];
  /** Mezclan las clases 6 a 8 con las cuentas 11, 12 o 13 sin ser un cierre. */
  mixedEntries: StatementEntry[];
  /** Mezclan dinero con otras operaciones de inversión o financiación. */
  cashEntries: StatementEntry[];
  checks: StatementChecks;
  /** Todas las del modelo, en su orden. */
  notes: StatementNote[];
  mandatory: MandatoryPart[];
  declaration: NoteDeclaration;
}

function check(ok: boolean): asserts ok {
  if (!ok) throw new ContractError('Datos incoherentes en los estados financieros');
}

function record(raw: unknown): Record<string, unknown> {
  check(isRecord(raw));
  return raw;
}

function parseYear(raw: unknown): StatementYear {
  const body = record(raw);
  return {
    id: positiveId(body, 'id'),
    dateFrom: requireDate(body, 'start_date'),
    dateTo: requireDate(body, 'end_date'),
    months: requireInteger(body, 'months'),
  };
}

function parseAmounts(
  body: Record<string, unknown>,
  asset: boolean,
  hasPrevious: boolean,
): StatementAmounts {
  const amounts = {
    gross: asset ? requireDecimal(body, 'gross') : null,
    depreciation: asset ? requireDecimal(body, 'depreciation') : null,
    amount: requireDecimal(body, 'amount'),
    previous: hasPrevious ? requireDecimal(body, 'previous') : null,
  };
  if (amounts.gross !== null && amounts.depreciation !== null)
    check(
      compareDecimals(subtractDecimals(amounts.gross, amounts.depreciation), amounts.amount) === 0,
    );
  check(hasPrevious || body['previous'] === null);
  return amounts;
}

function parseLines(rows: unknown[], asset: boolean, hasPrevious: boolean): StatementLine[] {
  const seen = new Set<string>();
  return rows.map((raw) => {
    const body = record(raw);
    const ref = requireString(body, 'ref');
    const kind = STATEMENT_KINDS.find((value) => value === body['kind']);
    check(kind !== undefined && /^[A-Z]{2}$/.test(ref) && !seen.has(ref));
    seen.add(ref);
    return {
      ref,
      kind,
      label: requireString(body, 'label'),
      sign: requireString(body, 'sign'),
      ...parseAmounts(body, asset, hasPrevious),
      accounts: requireArray(body, 'accounts').map((item) => {
        const account = record(item);
        const code = requireString(account, 'code');
        check(/^\d{1,20}$/.test(code));
        return {
          id: positiveId(account, 'account'),
          code,
          name: requireString(account, 'name'),
          ...parseAmounts(account, asset, hasPrevious),
        };
      }),
    };
  });
}

function parseEntries(rows: unknown[]): StatementEntry[] {
  return rows.map((raw) => {
    const entry = record(raw);
    return { id: positiveId(entry, 'id'), number: requireString(entry, 'number') };
  });
}

function parseNoteText(body: Record<string, unknown>): NoteText {
  const savedAt = body['saved_at'];
  check(savedAt === null || (typeof savedAt === 'string' && !Number.isNaN(Date.parse(savedAt))));
  const author = body['author'] ?? '';
  check(typeof author === 'string');
  // `requireString` no admite texto vacío: aquí es lo normal.
  const text = body['text'];
  check(typeof text === 'string');
  return {
    text,
    declared: requireBoolean(body, 'declared'),
    version: requireInteger(body, 'version'),
    savedAt,
    author,
  };
}

function parseDeclaration(body: Record<string, unknown>): NoteDeclaration {
  const declaration = {
    valid: requireBoolean(body, 'valid'),
    expired: requireBoolean(body, 'expired'),
    basis: requireString(body, 'basis'),
  };
  check(!(declaration.valid && declaration.expired));
  return declaration;
}

function parseNote(raw: unknown, hasPrevious: boolean): StatementNote {
  const body = record(raw);
  const code = requireString(body, 'code');
  const status = NOTE_STATUSES.find((value) => value === body['status']);
  check(status !== undefined && /^\d{1,2}[A-Z]?$/.test(code));
  const amounts = (row: Record<string, unknown>) => {
    check(hasPrevious || row['previous'] === null);
    return {
      amount: requireDecimal(row, 'amount'),
      previous: hasPrevious ? requireDecimal(row, 'previous') : null,
    };
  };
  return {
    code,
    label: requireString(body, 'label'),
    status,
    percent: requireBoolean(body, 'percent'),
    tables: requireArray(body, 'tables').map((item) => {
      const table = record(item);
      const title = table['title'];
      check(typeof title === 'string');
      return {
        title,
        rows: requireArray(table, 'rows').map((entry) => {
          const row = record(entry);
          const kind = STATEMENT_KINDS.find((value) => value === row['kind']);
          check(kind !== undefined);
          return {
            kind,
            label: requireString(row, 'label'),
            ...amounts(row),
            variation: row['variation'] === null ? null : requireDecimal(row, 'variation'),
            notable: requireBoolean(row, 'notable'),
            accounts: requireArray(row, 'accounts').map((detail) => {
              const account = record(detail);
              const number = requireString(account, 'code');
              check(/^\d{1,20}$/.test(number));
              return {
                id: positiveId(account, 'account'),
                code: number,
                name: requireString(account, 'name'),
                ...amounts(account),
              };
            }),
          };
        }),
      };
    }),
    text: parseNoteText(requireRecord(body, 'text')),
  };
}

export function lineByRef(lines: readonly StatementLine[], ref: string): StatementLine {
  const line = lines.find((item) => item.ref === ref);
  check(line !== undefined);
  return line;
}

export function parseFinancialStatements(
  raw: unknown,
  fiscalYearId: string,
  currency: string,
): FinancialStatements {
  const body = record(raw);
  const header = parseReportHeader(body);
  const year = parseYear(body['fiscal_year']);
  const previousYear =
    body['previous_fiscal_year'] === null ? null : parseYear(body['previous_fiscal_year']);
  const hasPrevious = previousYear !== null;
  const company = requireRecord(body, 'company');
  const checks = requireRecord(body, 'checks');
  const result: FinancialStatements = {
    ...header,
    company: { name: requireString(company, 'name'), taxId: requireString(company, 'tax_id') },
    snapshot: parseSnapshot(body),
    year,
    previousYear,
    provisional: requireBoolean(body, 'provisional'),
    assets: parseLines(requireArray(body, 'assets'), true, hasPrevious),
    liabilities: parseLines(requireArray(body, 'liabilities'), false, hasPrevious),
    income: parseLines(requireArray(body, 'income'), false, hasPrevious),
    cashFlows: parseLines(requireArray(body, 'cash_flows'), false, hasPrevious),
    unassigned: requireArray(body, 'unassigned').map((item) => {
      const account = record(item);
      const reason = account['reason'];
      check(reason === 'no_line' || reason === 'wrong_side');
      return {
        id: positiveId(account, 'account'),
        code: requireString(account, 'code'),
        name: requireString(account, 'name'),
        reason,
        balance: requireDecimal(account, 'balance'),
        previous: hasPrevious ? requireDecimal(account, 'previous') : null,
      };
    }),
    sharedAccounts: requireArray(body, 'shared_accounts').map((code) => {
      check(typeof code === 'string');
      return code;
    }),
    closingEntries: parseEntries(requireArray(body, 'closing_entries')),
    mixedEntries: parseEntries(requireArray(body, 'mixed_entries')),
    cashEntries: parseEntries(requireArray(body, 'cash_entries')),
    checks: {
      difference: requireDecimal(checks, 'difference'),
      pendingResult: requireDecimal(checks, 'pending_result'),
      customersInCredit: requireDecimal(checks, 'customers_in_credit'),
      suppliersInDebit: requireDecimal(checks, 'suppliers_in_debit'),
      cashDifference: requireDecimal(checks, 'cash_difference'),
    },
    notes: requireArray(body, 'notes').map((item) => parseNote(item, hasPrevious)),
    mandatory: requireArray(body, 'mandatory').map((item) => {
      const part = record(item);
      return {
        section: requireString(part, 'section'),
        label: requireString(part, 'label'),
        ...parseNoteText(part),
      };
    }),
    declaration: parseDeclaration(requireRecord(body, 'declaration')),
  };
  // El sello de cuadre y el resultado se enseñan tal cual: deben coincidir con las líneas.
  const totalAssets = lineByRef(result.assets, 'BZ').amount;
  const totalLiabilities = lineByRef(result.liabilities, 'DZ').amount;
  const cash = subtractDecimals(
    lineByRef(result.assets, 'BT').amount,
    lineByRef(result.liabilities, 'DT').amount,
  );
  check(
    result.currency === currency &&
      year.id === fiscalYearId &&
      year.dateFrom === header.period.dateFrom &&
      year.dateTo === header.period.dateTo &&
      compareDecimals(subtractDecimals(totalAssets, totalLiabilities), result.checks.difference) ===
        0 &&
      compareDecimals(
        subtractDecimals(cash, lineByRef(result.cashFlows, 'ZH').amount),
        result.checks.cashDifference,
      ) === 0 &&
      compareDecimals(
        lineByRef(result.income, 'XI').amount,
        lineByRef(result.liabilities, 'CJ').amount,
      ) === 0,
  );
  return result;
}

export async function fetchFinancialStatements(
  client: ApiClient,
  query: { fiscalYearId: string; language: string; currency: string },
  signal: AbortSignal,
): Promise<FinancialStatements> {
  const params = new URLSearchParams({
    fiscal_year: query.fiscalYearId,
    language: query.language,
  });
  const body = await client.request(
    apiConfig.endpoints.financialStatements + '?' + params.toString(),
    { signal },
  );
  return parseFinancialStatements(body, query.fiscalYearId, query.currency);
}

/** Guarda un apartado de las notas. `version`: la que se leyó (0 si no había). */
export async function saveNote(
  client: ApiClient,
  fiscalYearId: string,
  input: { section: string; version: number; text: string; declared: boolean; basis?: string },
): Promise<NoteText> {
  const body = await client.request(`${apiConfig.endpoints.fiscalYears}${fiscalYearId}/notes/`, {
    method: 'POST',
    body: input,
  });
  return parseNoteText(record(body));
}
