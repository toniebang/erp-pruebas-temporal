/**
 * Llamadas a la API de contabilidad (plan de cuentas y ejercicios).
 *
 * La empresa es la del Host de la página (D-111): ninguna función la recibe. Las claves
 * de caché sí llevan el id de la empresa de la sesión (`data/queryKeys.ts`).
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  type Account,
  accountCreateBody,
  type AccountCreateInput,
  accountRenameBody,
  ContractError,
  type ChartCompletion,
  type ChartTemplateLoadResult,
  chartTemplateLoadBody,
  type FiscalYear,
  fiscalYearCreateBody,
  type FiscalYearCreateInput,
  parseAccount,
  parseChartCompletion,
  parseChartTemplateLoad,
  parseFiscalYear,
  parsePage,
} from './contract';

/** Tope de páginas por lista: con 50 por página, 10 000 cuentas. Evita bucles sin fin. */
const MAX_PAGES = 200;

/**
 * Lee todas las páginas de una lista (`?page=1`, `?page=2`… mientras haya `next`).
 * Si la consulta se cancela (pantalla cerrada, fin de sesión) no pide más páginas.
 */
export async function fetchAllPages<T>(
  client: ApiClient,
  path: string,
  parseItem: (raw: unknown) => T,
  signal?: AbortSignal,
  /** Filas por página, si la lista lo admite; sin él, las del servidor (50). */
  pageSize?: number,
): Promise<T[]> {
  const size = pageSize === undefined ? '' : `&page_size=${String(pageSize)}`;
  const items: T[] = [];
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    signal?.throwIfAborted();
    const options = signal ? { signal } : {};
    const body = await client.request(`${path}?page=${String(page)}${size}`, options);
    const parsed = parsePage(body, parseItem);
    items.push(...parsed.results);
    if (!parsed.hasNext) return items;
  }
  throw new ContractError('La lista tiene demasiadas páginas');
}

/** Máximo que admite la lista de cuentas (ACCOUNT_MAX_PAGE_SIZE): el plan oficial, 3 páginas. */
const ACCOUNT_PAGE_SIZE = 500;

export function fetchAccounts(client: ApiClient, signal?: AbortSignal): Promise<Account[]> {
  return fetchAllPages(
    client,
    apiConfig.endpoints.accounts,
    parseAccount,
    signal,
    ACCOUNT_PAGE_SIZE,
  );
}

export async function createAccount(
  client: ApiClient,
  input: AccountCreateInput,
): Promise<Account> {
  const body = await client.request(apiConfig.endpoints.accounts, {
    method: 'POST',
    body: accountCreateBody(input),
  });
  return parseAccount(body);
}

export type AccountAction = keyof typeof apiConfig.accountActions;

/** Acción sobre una cuenta (activar, desactivar, indicadores…). Devuelve la cuenta. */
export async function runAccountAction(
  client: ApiClient,
  accountId: string,
  action: AccountAction,
  body: Record<string, unknown> = {},
): Promise<Account> {
  const path = `${apiConfig.endpoints.accounts}${encodeURIComponent(accountId)}/${apiConfig.accountActions[action]}/`;
  const response = await client.request(path, { method: 'POST', body });
  return parseAccount(response);
}

export function renameAccount(
  client: ApiClient,
  accountId: string,
  name: string,
): Promise<Account> {
  return runAccountAction(client, accountId, 'rename', accountRenameBody(name));
}

export async function loadChartTemplate(
  client: ApiClient,
  language: string,
): Promise<ChartTemplateLoadResult> {
  const body = await client.request(apiConfig.endpoints.loadChartTemplate, {
    method: 'POST',
    body: chartTemplateLoadBody(language),
  });
  return parseChartTemplateLoad(body);
}

/** Cuentas oficiales que le faltan a la empresa y las que no caben. No cambia nada. */
export async function fetchChartCompletion(
  client: ApiClient,
  language: string,
  signal?: AbortSignal,
): Promise<ChartCompletion> {
  const options = signal ? { signal } : {};
  return parseChartCompletion(
    await client.request(
      `${apiConfig.endpoints.completeChartTemplate}?language=${language}`,
      options,
    ),
  );
}

export async function completeChartTemplate(
  client: ApiClient,
  language: string,
): Promise<ChartTemplateLoadResult> {
  const body = await client.request(apiConfig.endpoints.completeChartTemplate, {
    method: 'POST',
    body: chartTemplateLoadBody(language),
  });
  return parseChartTemplateLoad(body);
}

export function fetchFiscalYears(client: ApiClient, signal?: AbortSignal): Promise<FiscalYear[]> {
  return fetchAllPages(client, apiConfig.endpoints.fiscalYears, parseFiscalYear, signal);
}

export async function createFiscalYear(
  client: ApiClient,
  input: FiscalYearCreateInput,
): Promise<FiscalYear> {
  const body = await client.request(apiConfig.endpoints.fiscalYears, {
    method: 'POST',
    body: fiscalYearCreateBody(input),
  });
  return parseFiscalYear(body);
}
