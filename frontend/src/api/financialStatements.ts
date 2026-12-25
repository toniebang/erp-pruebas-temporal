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
