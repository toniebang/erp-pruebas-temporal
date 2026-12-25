/**
 * Llamadas de facturas de compra, configuración de compras (solo lectura) y libro de
 * facturas recibidas. La empresa es la del Host (D-111).
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import { ContractError, type CountedPage, parseCountedPage } from './contract';
import { withExpectedVersion } from './documentVersion';
import {
  type PurchaseInvoiceDetail,
  type PurchaseInvoiceInput,
  type PurchaseInvoiceListQuery,
  type PurchaseInvoiceSummary,
  type PurchaseInvoiceWriteResult,
  type PurchasingSettings,
  parsePurchaseInvoiceDetail,
  parsePurchaseInvoiceSummary,
  parsePurchaseInvoiceWrite,
  parsePurchasingSettings,
  parseReceivedInvoicesBook,
  purchaseInvoiceCreateBody,
  purchaseInvoiceListParams,
  type ReceivedInvoicesBook,
  type ReceivedInvoicesQuery,
  receivedInvoicesParams,
} from './purchaseInvoiceContract';

function options(signal?: AbortSignal) {
  return signal ? { signal } : {};
}

const INVOICE_ID = /^[1-9]\d*$/;

export function isPurchaseInvoiceId(value: string): boolean {
  return INVOICE_ID.test(value);
}

export function invoicePath(invoiceId: string, action?: 'edit' | 'register'): string {
  if (!isPurchaseInvoiceId(invoiceId)) throw new Error('Id de factura no válido');
  const base = `${apiConfig.endpoints.purchaseInvoices}${encodeURIComponent(invoiceId)}/`;
  return action ? `${base}${action}/` : base;
}

/** La respuesta debe ser la factura pedida (no otra cualquiera). */
function sameInvoice(result: PurchaseInvoiceWriteResult, invoiceId: string) {
  if (result.invoice.id !== invoiceId) {
    throw new ContractError('La factura devuelta no es la pedida');
  }
  return result;
}

export async function fetchPurchaseInvoices(
  client: ApiClient,
  query: PurchaseInvoiceListQuery,
  signal?: AbortSignal,
): Promise<CountedPage<PurchaseInvoiceSummary>> {
  const path = `${apiConfig.endpoints.purchaseInvoices}?${purchaseInvoiceListParams(query).toString()}`;
  return parseCountedPage(await client.request(path, options(signal)), parsePurchaseInvoiceSummary);
}

export async function fetchPurchaseInvoice(
  client: ApiClient,
  invoiceId: string,
  signal?: AbortSignal,
): Promise<PurchaseInvoiceDetail> {
  const invoice = parsePurchaseInvoiceDetail(
    await client.request(invoicePath(invoiceId), options(signal)),
  );
  if (invoice.id !== invoiceId) throw new ContractError('La factura devuelta no es la pedida');
  return invoice;
}

/** Crear el borrador. La misma `idempotencyKey` con el mismo contenido no crea otro. */
export async function createPurchaseInvoice(
  client: ApiClient,
  input: PurchaseInvoiceInput,
  idempotencyKey: string,
): Promise<PurchaseInvoiceWriteResult> {
  const body = await client.request(apiConfig.endpoints.purchaseInvoices, {
    method: 'POST',
    body: purchaseInvoiceCreateBody(input),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  return parsePurchaseInvoiceWrite(body);
}

/**
 * Editar el borrador con los campos que cambian (`purchaseInvoiceEditBody`).
 * `expectedVersion`: la versión con la que se abrió el borrador (409 si ya no es la
 * guardada).
 */
export async function editPurchaseInvoice(
  client: ApiClient,
  invoiceId: string,
  expectedVersion: number,
  changes: Record<string, unknown>,
  editToken?: string,
): Promise<PurchaseInvoiceWriteResult> {
  const body = await client.request(invoicePath(invoiceId, 'edit'), {
    method: 'POST',
    body: withExpectedVersion(expectedVersion, changes),
    ...(editToken ? { headers: { 'X-Edit-Lock': editToken } } : {}),
  });
  return sameInvoice(parsePurchaseInvoiceWrite(body), invoiceId);
}

/**
 * Registrar (contabiliza el asiento). Cuerpo `{ expected_version, expected_total }`: lo
 * que el usuario ve en la confirmación. Misma regla de `Idempotency-Key` (mismo cuerpo).
 */
export async function registerPurchaseInvoice(
  client: ApiClient,
  invoiceId: string,
  idempotencyKey: string,
  expectedVersion: number,
  expectedTotal: string,
  confirmedPostingDate?: string,
): Promise<PurchaseInvoiceWriteResult> {
  const body = await client.request(invoicePath(invoiceId, 'register'), {
    method: 'POST',
    body: purchaseRegisterBody(expectedVersion, expectedTotal, confirmedPostingDate),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  const result = sameInvoice(parsePurchaseInvoiceWrite(body), invoiceId);
  if (result.invoice.status !== 'registered') {
    throw new ContractError('La factura devuelta no está registrada');
  }
  return result;
}

/** Borrar un borrador (204), con la versión que el usuario ve (409 si cambió). */
export async function deletePurchaseInvoice(
  client: ApiClient,
  invoiceId: string,
  expectedVersion: number,
): Promise<void> {
  await client.request(invoicePath(invoiceId), {
    method: 'DELETE',
    body: withExpectedVersion(expectedVersion),
  });
}

/** Cuerpo de register/ (también sirve para ligar la `Idempotency-Key` a su contenido). */
export function purchaseRegisterBody(
  expectedVersion: number,
  expectedTotal: string,
  confirmedPostingDate?: string,
): Record<string, unknown> {
  return withExpectedVersion(expectedVersion, {
    expected_total: expectedTotal,
    ...(confirmedPostingDate ? { confirmed_posting_date: confirmedPostingDate } : {}),
  });
}

export async function fetchPurchasingSettings(
  client: ApiClient,
  signal?: AbortSignal,
): Promise<PurchasingSettings> {
  return parsePurchasingSettings(
    await client.request(apiConfig.endpoints.purchaseSettings, options(signal)),
  );
}

export async function fetchReceivedInvoices(
  client: ApiClient,
  query: ReceivedInvoicesQuery,
  signal?: AbortSignal,
): Promise<ReceivedInvoicesBook> {
  const path = `${apiConfig.endpoints.receivedInvoices}?${receivedInvoicesParams(query).toString()}`;
  return parseReceivedInvoicesBook(await client.request(path, options(signal)));
}
