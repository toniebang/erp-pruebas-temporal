import type { ApiClient } from './client';
import { asLanguage, type Language } from '../i18n/languages';
import { apiConfig } from './config';
import { ContractError, isRecord, parseCountedPage, requireId, requireString } from './contract';

export const schedules = ['day', 'night', 'mixed', 'offshore'] as const;
export const contractStatuses = ['unregistered', 'active', 'expired', 'terminated'] as const;
const events = ['conditions', 'register', 'renew', 'terminate', 'rehire'] as const;
export type ContractChange =
  | { operation: 'register'; start: string; end: string | null }
  | { operation: 'renew'; end: string | null }
  | { operation: 'terminate'; start: string; reason: string };
export interface EmployeeInput {
  code: string;
  name: string;
  position: string;
  department: string;
  schedule: (typeof schedules)[number];
  base_salary: string;
  effective_from: string;
}
export interface Employee extends EmployeeInput {
  position_labels: Record<Language, string> | null;
  contract_status: (typeof contractStatuses)[number];
  event: (typeof events)[number];
  contract_start: string | null;
  contract_end: string | null;
  inactive_from: string | null;
  exit_reason: string;
  employee_id: string;
  version: string;
  /** Sin historial: el administrador puede anularlo (D-237). Solo lo calcula el listado. */
  voidable: boolean;
}

function money(raw: Record<string, unknown>, key: string) {
  const amount = requireString(raw, key);
  if (!/^\d+$/.test(amount)) throw new ContractError('Importe XAF inválido');
  return amount;
}

export function positionLabel(employee: Employee, language: string) {
  return employee.position_labels?.[asLanguage(language)] ?? employee.position;
}

function parseLabels(value: unknown): Employee['position_labels'] {
  if (value == null) return null;
  if (!isRecord(value)) throw new ContractError('Traducciones del puesto inválidas');
  return {
    es: requireString(value, 'es'),
    fr: requireString(value, 'fr'),
    en: requireString(value, 'en'),
  };
}

function parseEmployee(raw: unknown): Employee {
  if (!isRecord(raw)) throw new ContractError('Empleado inválido');
  for (const key of ['employee_id', 'version']) {
    const id = requireId(raw, key);
    if (!/^[1-9]\d*$/.test(id) || !Number.isSafeInteger(Number(id)))
      throw new ContractError('Identificador de nómina inválido');
  }
  const schedule = schedules.find((s) => s === raw['schedule']);
  const contract_status = contractStatuses.find((s) => s === raw['contract_status']);
  const event = events.find((e) => e === raw['event']);
  if (!contract_status || !event) throw new ContractError('Estado de contrato inválido');
  function date(value: unknown) {
    if (value === null) return null;
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
    throw new ContractError('Fecha de contrato inválida');
  }
  const effective_from = requireString(raw, 'effective_from');
  if (!schedule || !/^\d{4}-\d{2}-\d{2}$/.test(effective_from))
    throw new ContractError('Contrato inválido');
  return {
    employee_id: requireId(raw, 'employee_id'),
    contract_status,
    event,
    contract_start: date(raw['contract_start']),
    contract_end: date(raw['contract_end']),
    inactive_from: date(raw['inactive_from']),
    exit_reason: requireString(raw, 'exit_reason'),
    version: requireId(raw, 'version'),
    voidable: raw['voidable'] === true,
    code: requireString(raw, 'code'),
    name: requireString(raw, 'name'),
    position: requireString(raw, 'position'),
    position_labels: parseLabels(raw['position_labels']),
    department: requireString(raw, 'department'),
    schedule,
    effective_from,
    base_salary: money(raw, 'base_salary'),
  };
}

const base = apiConfig.endpoints.employees;
export async function changeContract(
  client: ApiClient,
  employee: Employee,
  change: ContractChange,
) {
  return parseEmployee(
    await client.request(`${base}${employee.employee_id}/contract/`, {
      method: 'POST',
      body: { ...change, version: Number(employee.version) },
    }),
  );
}
/** Anula un empleado creado por error: no se borra, deja de aparecer (D-237). */
export async function voidEmployee(client: ApiClient, employee: Employee, reason: string) {
  await client.request(`${base}${employee.employee_id}/void/`, {
    method: 'POST',
    body: { version: Number(employee.version), reason },
  });
}
export async function employees(client: ApiClient, query: string, signal: AbortSignal) {
  const raw = await client.request(base + '?' + query, { signal });
  if (!isRecord(raw)) throw new ContractError('Lista inválida');
  const departments: unknown = raw['departments'] ?? [];
  if (
    !Array.isArray(departments) ||
    !departments.every((item: unknown): item is string => typeof item === 'string')
  )
    throw new ContractError('Departamentos inválidos');
  return {
    ...parseCountedPage(raw, parseEmployee),
    total: money(raw, 'total_base_salary'),
    departments,
  };
}

export async function history(
  client: ApiClient,
  employee: Employee,
  page: number,
  signal: AbortSignal,
) {
  return parseCountedPage(
    await client.request(`${base}${employee.employee_id}/history/?page=${page}`, { signal }),
    parseEmployee,
  );
}

export async function saveEmployee(
  client: ApiClient,
  input: EmployeeInput,
  previous: Employee | null,
) {
  const { code, ...fields } = input;
  const url = previous ? base + previous.employee_id + '/revise/' : base;
  const body = previous ? { ...fields, version: Number(previous.version) } : { ...fields, code };
  return parseEmployee(await client.request(url, { method: 'POST', body }));
}

export async function employeeOptions(
  client: ApiClient,
  search: string,
  page: number,
  signal: AbortSignal,
) {
  const params = new URLSearchParams({ page: String(page) });
  if (search) params.set('search', search);
  const response = await client.request(base + 'lookup/?' + params.toString(), { signal });
  return parseCountedPage(response, (raw) => {
    if (!isRecord(raw)) throw new ContractError('Empleado inválido');
    return {
      value: requireId(raw, 'employee_id'),
      label: requireString(raw, 'name') + ' · ' + requireString(raw, 'code'),
    };
  });
}
