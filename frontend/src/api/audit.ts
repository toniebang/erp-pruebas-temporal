/**
 * Auditoría de la empresa (D-269, solo administradores). Único módulo que conoce sus
 * nombres de campo (backend/apps/core/audit_log.py):
 *   GET audit-log/?page=&area=&user=|system=true&date_from=&date_to=&search=
 *     { id, action, area, kind, object_type, object_id, reference, changes, names,
 *       user: { id, full_name, email|null } | null, created_at }
 *     `changes`: `{campo: [anterior, nuevo]}` en una modificación y `{campo: valor}` en un
 *     alta o un borrado. `names`: `{campo: {id: nombre}}` de los ids que aparecen en él.
 *     `user` null: cambio sin persona de la empresa. `email` null: antiguo miembro.
 *   GET audit-log/people/ → { results: [persona] }
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  type CountedPage,
  isRecord,
  parseCountedPage,
  parsePage,
  requireId,
  requireRecord,
  requireString,
} from './contract';
import { isIsoInstant } from './usersContract';

/** `AREAS` de backend/apps/core/audit_log.py, en el orden del filtro. */
export const AUDIT_AREAS = [
  'users',
  'company',
  'accounting',
  'parties',
  'sales',
  'purchases',
  'payroll',
] as const;
export type AuditArea = (typeof AUDIT_AREAS)[number];

export interface AuditPerson {
  id: string;
  fullName: string;
  email: string | null;
}

export interface AuditRecord {
  id: string;
  action: string;
  area: string;
  kind: string;
  objectType: string;
  objectId: string;
  reference: string;
  changes: Record<string, unknown>;
  names: Record<string, Record<string, string>>;
  user: AuditPerson | null;
  createdAt: string;
}

/** Valor del filtro de personas para los cambios sin persona de la empresa. */
export const SYSTEM_PERSON = 'system';

export interface AuditQuery {
  page: number;
  area: AuditArea | '';
  /** Id de la persona, `SYSTEM_PERSON` o vacío (todas). */
  person: string;
  dateFrom: string;
  dateTo: string;
  /** Autor o referencia. */
  search: string;
}

function parsePerson(raw: unknown): AuditPerson {
  if (!isRecord(raw)) throw new ContractError('Persona no válida');
  return {
    id: requireId(raw, 'id'),
    fullName: requireString(raw, 'full_name'),
    email: raw['email'] === null ? null : requireString(raw, 'email'),
  };
}

export function parseAuditRecord(raw: unknown): AuditRecord {
  if (!isRecord(raw)) throw new ContractError('Registro de auditoría no válido');
  const createdAt = requireString(raw, 'created_at');
  if (!isIsoInstant(createdAt)) throw new ContractError('Campo «created_at» no es un instante');
  const names: AuditRecord['names'] = {};
  for (const [field, byId] of Object.entries(requireRecord(raw, 'names'))) {
    if (!isRecord(byId)) throw new ContractError('Campo «names» no válido');
    names[field] = Object.fromEntries(Object.keys(byId).map((id) => [id, requireString(byId, id)]));
  }
  return {
    id: requireId(raw, 'id'),
    action: requireString(raw, 'action'),
    area: requireString(raw, 'area'),
    kind: requireString(raw, 'kind'),
    objectType: requireString(raw, 'object_type'),
    objectId: requireString(raw, 'object_id'),
    reference: requireString(raw, 'reference'),
    changes: requireRecord(raw, 'changes'),
    names,
    user: raw['user'] === null ? null : parsePerson(raw['user']),
    createdAt,
  };
}

export function auditParams(query: AuditQuery): URLSearchParams {
  const params = new URLSearchParams({ page: String(query.page) });
  if (query.area) params.set('area', query.area);
  if (query.person === SYSTEM_PERSON) params.set('system', 'true');
  else if (query.person) params.set('user', query.person);
  if (query.dateFrom) params.set('date_from', query.dateFrom);
  if (query.dateTo) params.set('date_to', query.dateTo);
  if (query.search) params.set('search', query.search);
  return params;
}

export async function fetchAuditLog(
  client: ApiClient,
  query: AuditQuery,
  signal: AbortSignal,
): Promise<CountedPage<AuditRecord>> {
  const path = `${apiConfig.endpoints.auditLog}?${auditParams(query).toString()}`;
  return parseCountedPage(await client.request(path, { signal }), parseAuditRecord);
}

export async function fetchAuditPeople(
  client: ApiClient,
  signal: AbortSignal,
): Promise<AuditPerson[]> {
  const body = await client.request(apiConfig.endpoints.auditPeople, { signal });
  return parsePage(body, parsePerson).results;
}
