/**
 * Campana de avisos (backend/apps/core/notices.py, D-153). Solo administradores.
 *   GET notices/ → { notices: [
 *     { kind: 'payroll_ready', count, month } |
 *     { kind: 'periods_overdue', count, month, fiscal_year } ] }
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import { ContractError, isRecord, requireDate, requireId, requireInteger } from './contract';

export type Notice =
  | { kind: 'payroll_ready'; count: number; month: string }
  | { kind: 'periods_overdue'; count: number; month: string; fiscalYear: string };

function parseNotice(raw: unknown): Notice | null {
  if (!isRecord(raw)) throw new ContractError('Aviso inválido');
  const kind = raw['kind'];
  // Un aviso que esta versión no conoce no impide ver los demás.
  if (kind !== 'payroll_ready' && kind !== 'periods_overdue') return null;
  const base = { count: requireInteger(raw, 'count'), month: requireDate(raw, 'month') };
  return kind === 'payroll_ready'
    ? { kind, ...base }
    : { kind, ...base, fiscalYear: requireId(raw, 'fiscal_year') };
}

export async function fetchNotices(client: ApiClient, signal?: AbortSignal): Promise<Notice[]> {
  const body = await client.request(apiConfig.endpoints.notices, signal ? { signal } : {});
  if (!isRecord(body) || !Array.isArray(body['notices'])) throw new ContractError('Avisos');
  return body['notices'].map(parseNotice).filter((notice) => notice !== null);
}
