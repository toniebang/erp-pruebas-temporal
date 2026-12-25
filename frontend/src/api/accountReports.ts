import { compareDecimals, subtractDecimals, sumDecimals } from '../format/decimalMath';
import { isZeroAmount } from '../format/decimalText';
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  type BalanceAmounts,
  type ReportPeriod,
  ContractError,
  isNegativeDecimal,
  isRecord,
  parseAccount,
  parsePage,
  parseBalanceAmounts,
  parseDebitCredit,
  parseLedgerLine,
  parseReportHeader,
  parseReportPage,
  requireArray,
  requireBoolean,
  requireDecimal,
  requireInteger,
  requireRecord,
  requireString,
} from './contract';
import { parseSnapshot, positiveId } from './entryContract';

export interface LedgerQuery extends ReportPeriod {
  code: string;
  page: number;
}
export interface BalanceQuery extends ReportPeriod {
  includeZero: boolean;
  maxLevel: number | null;
}

export async function searchLedgerAccounts(client: ApiClient, search: string, signal: AbortSignal) {
  const params = new URLSearchParams({ search, page_size: '30' });
  const data = await client.request(apiConfig.endpoints.accounts + '?' + params.toString(), {
    signal,
  });
  return parsePage(data, parseAccount).results;
}

function check(ok: boolean): asserts ok {
  if (!ok) throw new ContractError('Datos incoherentes en el informe contable');
}

function header(body: Record<string, unknown>, period: ReportPeriod, currency: string) {
  const result = parseReportHeader(body);
  const snapshot = parseSnapshot(body);
  check(
    result.currency === currency &&
      result.period.dateFrom === period.dateFrom &&
      result.period.dateTo === period.dateTo &&
      snapshot.lastPostingNumber >= 0,
  );
  const prior =
    body['prior_year_result_balance'] === null
      ? null
      : requireDecimal(body, 'prior_year_result_balance');
  const warning = body['warning'] === null ? null : requireString(body, 'warning');
  check((prior !== null && !isZeroAmount(prior)) === Boolean(warning));
  return { ...result, snapshot, prior };
}

export function parseLedger(body: unknown, q: LedgerQuery, currency: string) {
  check(isRecord(body));
  const base = header(body, q, currency);
  const account = requireRecord(body, 'account');
  const code = requireString(account, 'code');
  const id = positiveId(account, 'id');
  const leaf = requireBoolean(account, 'is_leaf');
  check(code === q.code && /^\d{1,20}$/.test(code));
  const openingBalance = requireDecimal(body, 'opening_balance');
  const closingBalance = requireDecimal(body, 'closing_balance');
  const totals = parseDebitCredit(requireRecord(body, 'totals'));
  const page = parseReportPage(body);
  const lines = requireArray(body, 'results').map(parseLedgerLine);
  check(
    page.page === q.page &&
      page.pageSize > 0 &&
      page.count >= 0 &&
      page.numPages === Math.max(1, Math.ceil(page.count / page.pageSize)) &&
      page.page <= page.numPages &&
      lines.length === Math.min(page.pageSize, page.count - (page.page - 1) * page.pageSize),
  );
  check(
    compareDecimals(
      subtractDecimals(sumDecimals([openingBalance, totals.debit]), totals.credit),
      closingBalance,
    ) === 0,
  );
  let previous = page.page === 1 ? openingBalance : null;
  const seen = new Set<string>();
  for (const line of lines) {
    const key = line.entryId + '-' + String(line.lineNo);
    check(
      !seen.has(key) &&
        /^\d{1,20}$/.test(line.accountCode) &&
        line.accountCode.startsWith(code) &&
        (!leaf || (line.accountCode === code && line.accountId === id)) &&
        /^[1-9]\d*$/.test(line.entryId) &&
        line.lineNo > 0 &&
        line.date >= q.dateFrom &&
        line.date <= q.dateTo &&
        // El número de registro es por ejercicio (0021): no se compara con la foto fija,
        // que usa el número de contabilización. Los negativos (storno) los comprueba
        // parseLedgerLine: solo en las líneas de una corrección.
        line.registrationNumber > 0,
    );
    seen.add(key);
    if (previous !== null)
      check(
        compareDecimals(
          subtractDecimals(sumDecimals([previous, line.debit]), line.credit),
          line.balance,
        ) === 0,
      );
    previous = line.balance;
  }
  if (page.page === page.numPages && previous !== null)
    check(compareDecimals(previous, closingBalance) === 0);
  if (page.numPages === 1) {
    for (const side of ['debit', 'credit'] as const)
      check(compareDecimals(sumDecimals(lines.map((line) => line[side])), totals[side]) === 0);
  }
  return {
    ...base,
    account: {
      code,
      name: requireString(account, 'name'),
      leaf,
      active: requireBoolean(account, 'is_active'),
    },
    openingBalance,
    closingBalance,
    totals,
    page,
    lines,
  };
}

function amounts(raw: unknown): BalanceAmounts {
  const a = parseBalanceAmounts(raw);
  // Saldos inicial y final netos, siempre en su columna y sin signo. Los movimientos del
  // periodo pueden ser negativos: con el storno son netos de correcciones (0021).
  check(
    [a.openingDebit, a.openingCredit, a.closingDebit, a.closingCredit].every(
      (value) => !isNegativeDecimal(value),
    ),
  );
  check(
    compareDecimals(
      sumDecimals([a.openingDebit, a.periodDebit, a.closingCredit]),
      sumDecimals([a.openingCredit, a.periodCredit, a.closingDebit]),
    ) === 0,
  );
  return a;
}

export function parseTrialBalance(body: unknown, q: BalanceQuery, currency: string) {
  check(isRecord(body));
  const base = header(body, q, currency);
  check(
    base.prior !== null &&
      body['include_zero'] === q.includeZero &&
      body['max_level'] === q.maxLevel,
  );
  const totals = amounts(body['totals']);
  check(
    compareDecimals(totals.openingDebit, totals.openingCredit) === 0 &&
      compareDecimals(totals.periodDebit, totals.periodCredit) === 0 &&
      compareDecimals(totals.closingDebit, totals.closingCredit) === 0,
  );
  const codes = new Set<string>();
  const ids = new Set<string>();
  const rows = requireArray(body, 'rows').map((raw) => {
    check(isRecord(raw));
    const id = positiveId(raw, 'account');
    const code = requireString(raw, 'code');
    const depth = requireInteger(raw, 'depth');
    check(
      !codes.has(code) &&
        !ids.has(id) &&
        /^\d{1,20}$/.test(code) &&
        requireInteger(raw, 'level') === code.length &&
        depth >= 1 &&
        depth <= code.length &&
        code.length <= (q.maxLevel ?? 20),
    );
    codes.add(code);
    ids.add(id);
    return {
      id,
      code,
      depth,
      name: requireString(raw, 'name'),
      leaf: requireBoolean(raw, 'is_leaf'),
      active: requireBoolean(raw, 'is_active'),
      amounts: amounts(raw),
    };
  });
  // Cuentas contabilizadas con saldo inicial o líneas en el periodo, sin las de
  // agrupación; no depende de max_level ni de include_zero (tarjeta de la pantalla).
  const accountsWithMovement = requireInteger(body, 'accounts_with_movement');
  check(accountsWithMovement >= 0);
  return { ...base, rows, totals, accountsWithMovement };
}

export type GeneralLedger = ReturnType<typeof parseLedger>;
export type TrialBalance = ReturnType<typeof parseTrialBalance>;

export async function fetchLedger(
  client: ApiClient,
  q: LedgerQuery,
  currency: string,
  signal: AbortSignal,
) {
  const params = new URLSearchParams({
    date_from: q.dateFrom,
    date_to: q.dateTo,
    account_code: q.code,
    page: String(q.page),
  });
  return parseLedger(
    await client.request(apiConfig.endpoints.ledger + '?' + params.toString(), { signal }),
    q,
    currency,
  );
}
export async function fetchTrialBalance(
  client: ApiClient,
  q: BalanceQuery,
  currency: string,
  signal: AbortSignal,
) {
  const params = new URLSearchParams({
    date_from: q.dateFrom,
    date_to: q.dateTo,
    include_zero: String(q.includeZero),
  });
  if (q.maxLevel !== null) params.set('max_level', String(q.maxLevel));
  return parseTrialBalance(
    await client.request(apiConfig.endpoints.trialBalance + '?' + params.toString(), { signal }),
    q,
    currency,
  );
}
