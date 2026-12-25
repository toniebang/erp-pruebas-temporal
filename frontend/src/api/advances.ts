import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  isRecord,
  parseCountedPage,
  requireString,
  requireInteger,
  requireDate,
  requireDecimal,
} from './contract';
import { positiveId } from './entryContract';
import { isIsoInstant } from './usersContract';
import { subtractDecimals, compareDecimals } from '../format/decimalMath';

function endpoint(loan: boolean) {
  return loan ? apiConfig.endpoints.loans : apiConfig.endpoints.advances;
}
export const states = ['open', 'paid', 'cancelled'] as const;
const actions = ['repay', 'correct', 'cancel'] as const;
export type Action = (typeof actions)[number];

function record(raw: unknown) {
  if (!isRecord(raw)) throw new ContractError('Registro inválido');
  const created = requireString(raw, 'created_at');
  const amount = requireDecimal(raw, 'amount');
  if (!isIsoInstant(created) || !/^[-]?[0-9]{1,14}$/.test(amount))
    throw new ContractError('Movimiento inválido');
  return {
    id: positiveId(raw, 'id'),
    date: requireDate(raw, 'date'),
    amount,
    created,
    note: requireString(raw, 'note'),
    author: requireString(raw, 'author'),
  };
}

function parse(raw: unknown) {
  if (!isRecord(raw)) throw new ContractError('Anticipo inválido');
  const row = record(raw);
  const status = states.find((s) => s === raw['status']);
  const paid = requireDecimal(raw, 'paid'),
    remaining = requireDecimal(raw, 'remaining');
  const version = requireInteger(raw, 'version');
  const last = requireDate(raw, 'last_date');
  if (
    !status ||
    version < 0 ||
    last < row.date ||
    compareDecimals(row.amount, '0') <= 0 ||
    !/^\d+$/.test(paid) ||
    !/^\d+$/.test(remaining) ||
    (status === 'cancelled'
      ? paid !== '0' || remaining !== '0'
      : subtractDecimals(row.amount, paid) !== remaining ||
        (status === 'paid') !== (remaining === '0'))
  )
    throw new ContractError('Saldo de anticipo inválido');
  return {
    ...row,
    manual: raw['manual'] === undefined ? paid : requireDecimal(raw, 'manual'),
    installment: raw['installment'] == null ? null : requireDecimal(raw, 'installment'),
    first: raw['first_month'] == null ? null : requireDate(raw, 'first_month'),
    status,
    paid,
    remaining,
    version,
    last,
    employee: positiveId(raw, 'employee_id'),
    code: requireString(raw, 'code'),
    name: requireString(raw, 'name'),
  };
}
export type Advance = ReturnType<typeof parse>;
export async function advances(
  client: ApiClient,
  params: string,
  signal: AbortSignal,
  loan = false,
) {
  const base = endpoint(loan);
  return parseCountedPage(await client.request(base + '?' + params, { signal }), parse);
}
export async function history(
  client: ApiClient,
  id: string,
  page: number,
  signal: AbortSignal,
  loan = false,
) {
  const base = endpoint(loan);
  const body = await client.request(base + id + '/history/?page=' + String(page), { signal });
  if (!isRecord(body)) throw new ContractError('Historial inválido');
  const advance = parse(body['advance']);
  if (advance.id !== id) throw new ContractError('Anticipo inesperado');
  return {
    advance,
    ...parseCountedPage(body, (raw) => {
      const kind =
        isRecord(raw) && ([...actions, 'payroll'] as const).find((k) => k === raw['kind']);
      if (!kind) throw new ContractError('Operación inválida');
      return {
        ...record(raw),
        kind,
        month: isRecord(raw) && kind === 'payroll' ? requireDate(raw, 'month') : null,
      };
    }),
  };
}
type Entry = { date: string; note: string } & (
  | {
      employee_id: number;
      request_key: string;
      amount: string;
      installment?: string;
      first_month?: string;
    }
  | { kind: Action; version: number; amount?: string }
);
export async function saveAdvance(
  client: ApiClient,
  id: string | undefined,
  body: Entry,
  loan = false,
) {
  const base = endpoint(loan);
  return parse(await client.request(id ? base + id + '/move/' : base, { method: 'POST', body }));
}
