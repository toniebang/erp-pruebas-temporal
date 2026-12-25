/**
 * Llamadas a la API de terceros y a sus informes (mayor y saldo por tercero).
 *
 * La empresa es la del Host de la página (D-111): ninguna función la recibe. Las claves
 * de caché sí llevan el id de la empresa de la sesión (`data/queryKeys.ts`).
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  type CountedPage,
  type Party,
  partyCreateBody,
  type PartyBalancePage,
  type PartyBalanceRow,
  type PartyInput,
  type PartyLedger,
  partyListParams,
  type PartyListQuery,
  parseCountedPage,
  parseParty,
  parsePartyBalancePage,
  parsePartyLedger,
  type ReportPeriod,
  reportPeriodParams,
} from './contract';

function options(signal?: AbortSignal) {
  return signal ? { signal } : {};
}

/** Id de tercero válido: entero positivo sin ceros a la izquierda (como en la URL). */
const PARTY_ID = /^[1-9]\d*$/;

export function isPartyId(value: string): boolean {
  return PARTY_ID.test(value);
}

/** Exige un id válido antes de construir una URL con él (nunca se envía otra cosa). */
function requirePartyId(partyId: string): string {
  if (!isPartyId(partyId)) throw new Error('Id de tercero no válido');
  return partyId;
}

function partyPath(partyId: string, action?: keyof typeof apiConfig.partyActions): string {
  requirePartyId(partyId);
  const base = `${apiConfig.endpoints.parties}${encodeURIComponent(partyId)}/`;
  return action ? `${base}${apiConfig.partyActions[action]}/` : base;
}

/** Una página de la lista, filtrada y buscada en el servidor. */
export async function fetchParties(
  client: ApiClient,
  query: PartyListQuery,
  signal?: AbortSignal,
): Promise<CountedPage<Party>> {
  const path = `${apiConfig.endpoints.parties}?${partyListParams(query).toString()}`;
  return parseCountedPage(await client.request(path, options(signal)), parseParty);
}

export async function fetchParty(
  client: ApiClient,
  partyId: string,
  signal?: AbortSignal,
): Promise<Party> {
  return parseParty(await client.request(partyPath(partyId), options(signal)));
}

/**
 * Alta. `idempotencyKey`: la misma clave con el mismo contenido devuelve el tercero ya
 * creado en lugar de crear otro (reintento tras un corte de red).
 */
export async function createParty(
  client: ApiClient,
  input: PartyInput,
  idempotencyKey: string,
): Promise<Party> {
  const body = await client.request(apiConfig.endpoints.parties, {
    method: 'POST',
    body: partyCreateBody(input),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  return parseParty(body);
}

/** Edición: `changes` lleva solo los campos que cambian (`partyEditBody`). */
export async function editParty(
  client: ApiClient,
  partyId: string,
  changes: Record<string, unknown>,
): Promise<Party> {
  const body = await client.request(partyPath(partyId, 'edit'), {
    method: 'POST',
    body: changes,
  });
  return parseParty(body);
}

export async function setPartyActive(
  client: ApiClient,
  partyId: string,
  active: boolean,
): Promise<Party> {
  const body = await client.request(partyPath(partyId, active ? 'activate' : 'deactivate'), {
    method: 'POST',
    body: {},
  });
  return parseParty(body);
}

export interface PartyLedgerQuery extends ReportPeriod {
  page: number;
}

/** Mayor del tercero en todas sus cuentas (100 líneas por página, las del servidor). */
export async function fetchPartyLedger(
  client: ApiClient,
  partyId: string,
  query: PartyLedgerQuery,
  signal?: AbortSignal,
): Promise<PartyLedger> {
  const params = reportPeriodParams(query);
  params.set('party', requirePartyId(partyId));
  params.set('page', String(query.page));
  const path = `${apiConfig.endpoints.partyLedger}?${params.toString()}`;
  return parsePartyLedger(await client.request(path, options(signal)));
}

/** reports.PARTY_BALANCE_MAX_PAGE_SIZE: el máximo que admite el servidor. */
export const PARTY_BALANCE_SCAN_PAGE_SIZE = 500;
/**
 * Como mucho 5 páginas (2 500 terceros con saldo del mismo tipo): cada página es un
 * informe completo en el servidor, y el recorrido no debe cargarlo de más.
 */
export const PARTY_BALANCE_SCAN_MAX_PAGES = 5;
/** Veces que se empieza de nuevo si el informe cambia entre páginas. */
export const PARTY_BALANCE_SCAN_RESTARTS = 1;

export type PartyBalanceResult =
  | { status: 'found'; period: ReportPeriod; currency: string; row: PartyBalanceRow }
  | { status: 'none'; period: ReportPeriod; currency: string }
  /** No aparece en las páginas que se miran y hay más: no se sabe. */
  | { status: 'tooMany' }
  /** El informe ha cambiado entre páginas (también al reintentar): no se sabe. */
  | { status: 'unstable' };

/** Lo que debe seguir igual entre las páginas de un mismo recorrido. */
function fingerprint(report: PartyBalancePage): string {
  return `${String(report.page.count)}/${String(report.lastPostingNumber)}`;
}

/**
 * Saldo de un tercero por cuenta (balance auxiliar). El backend no filtra
 * `party-balance/` por tercero: se pide filtrado por las marcas del tercero (cliente,
 * proveedor), solo con los que tienen saldo o movimientos, con el tamaño de página
 * máximo, y se busca su fila página a página. Si no aparece, no tiene saldo ni
 * movimientos en el periodo. Pendiente del backend: un parámetro `party`.
 *
 * Cada página es una petición distinta: si entre una y otra cambia el informe (otro
 * recuento de terceros o asientos nuevos), las filas pueden haberse movido de página y
 * «no aparece» ya no significa «sin saldo». Entonces se empieza de nuevo una vez; si
 * vuelve a cambiar, el resultado es `unstable` (nunca `none`).
 */
export async function findPartyBalance(
  client: ApiClient,
  party: Pick<Party, 'id' | 'isCustomer' | 'isSupplier'>,
  period: ReportPeriod,
  signal?: AbortSignal,
): Promise<PartyBalanceResult> {
  const fetchPage = async (page: number) => {
    signal?.throwIfAborted();
    const params = reportPeriodParams(period);
    params.set('is_customer', party.isCustomer ? 'true' : 'false');
    params.set('is_supplier', party.isSupplier ? 'true' : 'false');
    params.set('page', String(page));
    params.set('page_size', String(PARTY_BALANCE_SCAN_PAGE_SIZE));
    const path = `${apiConfig.endpoints.partyBalance}?${params.toString()}`;
    return parsePartyBalancePage(await client.request(path, options(signal)));
  };

  for (let attempt = 0; attempt <= PARTY_BALANCE_SCAN_RESTARTS; attempt += 1) {
    let first: string | null = null;
    let changed = false;
    for (let page = 1; page <= PARTY_BALANCE_SCAN_MAX_PAGES; page += 1) {
      const report = await fetchPage(page);
      const current = fingerprint(report);
      if (first === null) first = current;
      else if (current !== first) {
        changed = true;
        break;
      }
      const row = report.rows.find((item) => item.party.id === party.id);
      if (row) return { status: 'found', period: report.period, currency: report.currency, row };
      if (report.page.page >= report.page.numPages) {
        return { status: 'none', period: report.period, currency: report.currency };
      }
    }
    if (!changed) return { status: 'tooMany' };
  }
  return { status: 'unstable' };
}
