import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  isRecord,
  parseCountedPage,
  requireInteger,
  requireString,
} from './contract';
import { positiveId } from './entryContract';
import { isIsoInstant } from './usersContract';

const endpoint = (id: string) => apiConfig.endpoints.employees + id + '/vacations/';

export async function vacationBalance(
  client: ApiClient,
  id: string,
  page: number,
  signal: AbortSignal,
) {
  const body = await client.request(endpoint(id) + '?page=' + String(page), { signal });
  if (!isRecord(body)) throw new ContractError('Saldo inválido');
  const balance = requireInteger(body, 'balance'),
    version = requireInteger(body, 'version');
  if (balance < 0 || version < 0) throw new ContractError('Saldo inválido');
  return {
    balance,
    version,
    ...parseCountedPage(body, (raw) => {
      if (!isRecord(raw)) throw new ContractError('Movimiento inválido');
      const kind = raw['kind'];
      const created = requireString(raw, 'created_at');
      if ((kind !== 'adjust' && kind !== 'refund' && kind !== 'debit') || !isIsoInstant(created))
        throw new ContractError('Movimiento inválido');
      return {
        id: positiveId(raw, 'id'),
        kind,
        created,
        days: requireInteger(raw, 'days'),
        reason: requireString(raw, 'reason'),
        author: requireString(raw, 'author'),
        incident: raw['incident_id'] === null ? null : positiveId(raw, 'incident_id'),
      } as const;
    }),
  };
}

export async function adjustBalance(
  client: ApiClient,
  id: string,
  version: number,
  days: number,
  reason: string,
) {
  await client.request(endpoint(id) + 'adjust/', {
    method: 'POST',
    body: { version, days, reason },
  });
}
