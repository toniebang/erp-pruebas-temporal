import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  isRecord,
  parseCountedPage,
  requireBoolean,
  requireString,
  requireDate,
  requireDecimal,
} from './contract';
import { positiveId } from './entryContract';
import { isIsoInstant } from './usersContract';

export const kinds = [
  'day_overtime',
  'night_overtime',
  'absence',
  'late',
  'vacation',
  'leave',
  'bonus',
  'deduction',
] as const;
export const statuses = ['pending', 'approved', 'rejected', 'cancelled'] as const;
export type Kind = (typeof kinds)[number];
export type Decision = Exclude<(typeof statuses)[number], 'pending'>;
export function unit(kind: Kind) {
  if (kind === 'vacation' || kind === 'leave') return 'dates';
  if (kind === 'bonus' || kind === 'deduction') return 'amount';
  return 'hours';
}
function parse(raw: unknown) {
  if (!isRecord(raw)) throw new ContractError('Incidencia inválida');
  const kind = kinds.find((k) => k === raw['kind']);
  const status = statuses.find((k) => k === raw['status']);
  const created = requireString(raw, 'created_at');
  const start = requireDate(raw, 'start'),
    end = requireDate(raw, 'end');
  const hours = raw['hours'] === null ? null : requireDecimal(raw, 'hours');
  const amount = raw['amount'] === null ? null : requireDecimal(raw, 'amount');
  if (
    !kind ||
    !status ||
    !isIsoInstant(created) ||
    start > end ||
    (unit(kind) !== 'dates' && start !== end) ||
    (hours !== null) !== (unit(kind) === 'hours') ||
    (amount !== null) !== (unit(kind) === 'amount')
  )
    throw new ContractError('Incidencia incoherente');
  return {
    kind,
    status,
    created,
    start,
    end,
    hours,
    amount,
    id: positiveId(raw, 'incident_id'),
    version: positiveId(raw, 'version'),
    employee: positiveId(raw, 'employee_id'),
    code: requireString(raw, 'code'),
    name: requireString(raw, 'name'),
    note: requireString(raw, 'note'),
    reason: requireString(raw, 'reason'),
    author: requireString(raw, 'author'),
    /** La registró o editó quien consulta: no puede aprobarla (D-252). */
    own: requireBoolean(raw, 'own'),
  };
}
export type Incident = ReturnType<typeof parse>;
const base = apiConfig.endpoints.incidents;
export async function incidents(
  client: ApiClient,
  params: string,
  signal: AbortSignal,
  id?: string,
) {
  const path = id ? base + id + '/history/' : base;
  return parseCountedPage(await client.request(path + '?' + params, { signal }), parse);
}
export interface Details {
  kind: Kind;
  start: string;
  end: string;
  note: string;
  hours?: string;
  amount?: string;
}
export async function saveIncident(
  client: ApiClient,
  row: Incident | null,
  employee: string,
  data: Details | { status: Decision; reason: string; days?: number },
) {
  const path = row ? base + row.id + ('status' in data ? '/decide/' : '/revise/') : base;
  const id = Number(row ? row.version : employee);
  if (!Number.isSafeInteger(id) || id < 1) throw new ContractError('Identificador inválido');
  return parse(
    await client.request(path, {
      method: 'POST',
      body: row ? { ...data, version: id } : { ...data, employee_id: id },
    }),
  );
}
