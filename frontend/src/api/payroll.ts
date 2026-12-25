import type { ApiClient } from './client';
import { type Attachment, downloadFile, parseAttachment } from './attachments';
import { isIsoInstant } from './usersContract';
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

export const profileFields = [
  'payment_method',
  'bank',
  'account_holder',
  'account_number',
  'id_document',
  'tax_id',
  'inseso_number',
] as const;
export type ProfileField = (typeof profileFields)[number];
export type ProfileInput = Record<ProfileField, string>;
export interface EmployeeProfile extends ProfileInput {
  payment_method: '' | 'cash' | 'transfer';
  /** 0: aún sin datos. */
  version: number;
  updated: { author: string; at: string } | null;
}
export const documentKinds = ['cv', 'contract'] as const;
export type DocumentKind = (typeof documentKinds)[number];
export interface EmployeeDocument extends Attachment {
  kind: DocumentKind;
}
export const MAX_DOCUMENTS = 10;
export interface EmployeeRecord {
  employee: Employee;
  profile: EmployeeProfile;
  documents: EmployeeDocument[];
}

function parseProfile(raw: unknown): EmployeeProfile {
  if (!isRecord(raw)) throw new ContractError('Datos del empleado inválidos');
  const version = raw['version'];
  const method = raw['payment_method'];
  if (typeof version !== 'number' || !Number.isSafeInteger(version) || version < 0)
    throw new ContractError('Versión de los datos inválida');
  if (method !== '' && method !== 'cash' && method !== 'transfer')
    throw new ContractError('Forma de pago inválida');
  const at = version ? requireString(raw, 'updated_at') : '';
  if (version && !isIsoInstant(at)) throw new ContractError('Fecha de los datos inválida');
  return {
    version,
    payment_method: method,
    bank: requireString(raw, 'bank'),
    account_holder: requireString(raw, 'account_holder'),
    account_number: requireString(raw, 'account_number'),
    id_document: requireString(raw, 'id_document'),
    tax_id: requireString(raw, 'tax_id'),
    inseso_number: requireString(raw, 'inseso_number'),
    updated: version ? { author: requireString(raw, 'updated_by'), at } : null,
  };
}

function parseDocument(raw: unknown): EmployeeDocument {
  const file = parseAttachment(raw);
  const kind = documentKinds.find((k) => isRecord(raw) && raw['kind'] === k);
  if (!kind) throw new ContractError('Documento inválido');
  return { ...file, kind };
}

/** Un id que no puede existir (texto, ceros a la izquierda) no se pide al servidor. */
export function isEmployeeId(value: string) {
  return /^[1-9]\d{0,15}$/.test(value) && Number.isSafeInteger(Number(value));
}

/** Todo lo que enseña la página del empleado, salvo el historial y las vacaciones. */
export async function employeeRecord(
  client: ApiClient,
  id: string,
  signal: AbortSignal,
): Promise<EmployeeRecord> {
  const raw = await client.request(`${base}${id}/`, { signal });
  if (!isRecord(raw) || !Array.isArray(raw['documents'])) throw new ContractError('Ficha inválida');
  return {
    employee: parseEmployee(raw),
    profile: parseProfile(raw['profile']),
    documents: raw['documents'].map(parseDocument),
  };
}

export async function saveProfile(
  client: ApiClient,
  id: string,
  input: ProfileInput,
  version: number,
) {
  return parseProfile(
    await client.request(`${base}${id}/profile/`, { method: 'POST', body: { ...input, version } }),
  );
}

export async function uploadDocument(
  client: ApiClient,
  id: string,
  kind: DocumentKind,
  file: File,
) {
  const body = new FormData();
  body.append('kind', kind);
  body.append('file', file);
  return parseDocument(await client.request(`${base}${id}/documents/`, { method: 'POST', body }));
}

export function downloadDocument(client: ApiClient, id: string, file: EmployeeDocument) {
  return downloadFile(client, `${base}${id}/documents/${file.id}/`, file);
}

export async function removeDocument(client: ApiClient, id: string, file: EmployeeDocument) {
  await client.request(`${base}${id}/documents/${file.id}/`, { method: 'DELETE' });
}
