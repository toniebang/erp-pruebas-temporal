import type { ApiClient } from './client';
import { apiConfig } from './config';
import { ContractError, isRecord, requireArray, requireInteger, requireString } from './contract';
import { isIsoInstant } from './usersContract';

/** Ajustes de nómina con vigencia mensual (D-232). Valores POR VERIFICAR con asesora. */
export const settingValues = [
  'day_overtime_rate',
  'night_overtime_rate',
  'social_rate',
  'fund_rate',
  'employer_rate',
] as const;
export type SettingKey = (typeof settingValues)[number];
export type SettingValues = Record<SettingKey, string | null>;
/** Importes enteros en XAF; el resto son porcentajes. */
export const amountKeys: readonly SettingKey[] = ['day_overtime_rate', 'night_overtime_rate'];

export interface SettingsVersion extends SettingValues {
  id: number;
  effectiveFrom: string;
  author: string;
  createdAt: string;
}

export interface PayrollSettingsState {
  month: string;
  version: number;
  current: SettingsVersion | null;
  suggested: SettingValues;
  history: SettingsVersion[];
  lastApprovedMonth: string | null;
}

const base = apiConfig.endpoints.payrollSettings;
const DATE = /^\d{4}-\d{2}-01$/;
const DECIMAL = /^\d{1,14}(\.\d{1,3})?$/;

function values(raw: Record<string, unknown>): SettingValues {
  const out = {} as SettingValues;
  for (const key of settingValues) {
    const value = raw[key];
    if (value === null) out[key] = null;
    else if (typeof value === 'string' && DECIMAL.test(value)) out[key] = value;
    else throw new ContractError('Ajuste de nómina inválido');
  }
  return out;
}

function month(raw: Record<string, unknown>, key: string): string {
  const value = requireString(raw, key);
  if (!DATE.test(value)) throw new ContractError('Mes inválido');
  return value;
}

function parseVersion(raw: unknown): SettingsVersion {
  if (!isRecord(raw)) throw new ContractError('Versión de ajustes inválida');
  const createdAt = requireString(raw, 'created_at');
  if (!isIsoInstant(createdAt)) throw new ContractError('Fecha de ajustes inválida');
  return {
    ...values(raw),
    id: requireInteger(raw, 'id'),
    effectiveFrom: month(raw, 'effective_from'),
    author: requireString(raw, 'author'),
    createdAt,
  };
}

export async function fetchPayrollSettings(
  client: ApiClient,
  forMonth: string,
  signal: AbortSignal,
): Promise<PayrollSettingsState> {
  const raw = await client.request(`${base}?month=${forMonth}`, { signal });
  if (!isRecord(raw) || !isRecord(raw['suggested'])) throw new ContractError('Ajustes inválidos');
  const approved = raw['last_approved_month'];
  return {
    month: month(raw, 'month'),
    version: requireInteger(raw, 'version'),
    current: raw['current'] === null ? null : parseVersion(raw['current']),
    suggested: values(raw['suggested']),
    history: requireArray(raw, 'history').map(parseVersion),
    lastApprovedMonth: approved === null ? null : month(raw, 'last_approved_month'),
  };
}

export async function savePayrollSettings(
  client: ApiClient,
  body: SettingValues & { effective_from: string; expected_version: number },
): Promise<SettingsVersion> {
  return parseVersion(await client.request(base, { method: 'POST', body }));
}
