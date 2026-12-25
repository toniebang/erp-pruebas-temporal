import type { ReportPeriod } from '../api/contract';

/** Mayor de una cuenta con las fechas del ejercicio. */
export function ledgerPath(code: string, period: ReportPeriod): string {
  const params = new URLSearchParams({
    date_from: period.dateFrom,
    date_to: period.dateTo,
    account_code: code,
  });
  return `/ledger?${params.toString()}`;
}
