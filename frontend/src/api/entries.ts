/**
 * Llamadas de asientos, diarios y de los informes «Libro diario» y «Centralización».
 *
 * La empresa es la del Host de la página (D-111): ninguna función la recibe. Las claves
 * de caché sí llevan el id de la empresa de la sesión (`data/queryKeys.ts`).
 */
import { fetchAllPages } from './accounting';
import type { ApiClient } from './client';
import { apiConfig } from './config';
import { ContractError, type CountedPage, parseCountedPage, type ReportPeriod } from './contract';
import {
  type Centralization,
  centralizationParams,
  type EntryDetail,
  type EntryInput,
  type EntryListQuery,
  type EntrySummary,
  entryCreateBody,
  entryListParams,
  entryReverseBody,
  type GeneralJournal,
  generalJournalParams,
  type GeneralJournalQuery,
  type Journal,
  parseCentralization,
  parseEntryDetail,
  parseEntrySummary,
  parseGeneralJournal,
  parseJournal,
  type ReverseInput,
} from './entryContract';

function options(signal?: AbortSignal) {
  return signal ? { signal } : {};
}

/** Id de asiento válido: entero positivo sin ceros a la izquierda (como en la URL). */
const ENTRY_ID = /^[1-9]\d*$/;

export function isEntryId(value: string): boolean {
  return ENTRY_ID.test(value);
}

function entryPath(entryId: string, action?: 'reverse'): string {
  if (!isEntryId(entryId)) throw new Error('Id de asiento no válido');
  const base = `${apiConfig.endpoints.entries}${encodeURIComponent(entryId)}/`;
  return action ? `${base}${action}/` : base;
}

/** Todos los diarios de la empresa (activos y desactivados), por código. */
export function fetchJournals(client: ApiClient, signal?: AbortSignal): Promise<Journal[]> {
  return fetchAllPages(client, apiConfig.endpoints.journals, parseJournal, signal);
}

/** Una página de la lista de asientos (50 por página, la de DRF). */
export async function fetchEntries(
  client: ApiClient,
  query: EntryListQuery,
  signal?: AbortSignal,
): Promise<CountedPage<EntrySummary>> {
  const path = `${apiConfig.endpoints.entries}?${entryListParams(query).toString()}`;
  return parseCountedPage(await client.request(path, options(signal)), parseEntrySummary);
}

export async function fetchEntry(
  client: ApiClient,
  entryId: string,
  signal?: AbortSignal,
): Promise<EntryDetail> {
  return parseEntryDetail(await client.request(entryPath(entryId), options(signal)));
}

/**
 * Alta (se contabiliza en el acto: no hay borradores en el servidor). `idempotencyKey`:
 * la misma clave con el mismo contenido devuelve el asiento ya creado en lugar de crear
 * otro (reintento tras un corte de red).
 */
export async function createEntry(
  client: ApiClient,
  input: EntryInput,
  idempotencyKey: string,
): Promise<EntryDetail> {
  const body = await client.request(apiConfig.endpoints.entries, {
    method: 'POST',
    body: entryCreateBody(input),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  return parseEntryDetail(body);
}

/** Reversión: devuelve el asiento de reversión. Misma regla de `Idempotency-Key`. */
export async function reverseEntry(
  client: ApiClient,
  entryId: string,
  input: ReverseInput,
  idempotencyKey: string,
): Promise<EntryDetail> {
  const body = await client.request(entryPath(entryId, 'reverse'), {
    method: 'POST',
    body: entryReverseBody(input),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  const reversal = parseEntryDetail(body);
  // La respuesta debe ser la reversión de ESTE asiento (no otro asiento cualquiera).
  if (reversal.reversalOfId !== entryId) {
    throw new ContractError('La reversión devuelta no es la del asiento pedido');
  }
  return reversal;
}

export async function fetchGeneralJournal(
  client: ApiClient,
  query: GeneralJournalQuery,
  signal?: AbortSignal,
): Promise<GeneralJournal> {
  const path = `${apiConfig.endpoints.generalJournal}?${generalJournalParams(query).toString()}`;
  return parseGeneralJournal(await client.request(path, options(signal)));
}

export async function fetchCentralization(
  client: ApiClient,
  period: ReportPeriod | null,
  signal?: AbortSignal,
): Promise<Centralization> {
  const params = centralizationParams(period).toString();
  const path = `${apiConfig.endpoints.centralization}${params === '' ? '' : `?${params}`}`;
  return parseCentralization(await client.request(path, options(signal)));
}
