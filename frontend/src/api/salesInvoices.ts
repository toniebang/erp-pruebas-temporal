/**
 * Llamadas de facturas de venta: lista, detalle, PDF, alta, edición y borrado del
 * borrador, emisión y configuración de facturación (lectura). La empresa es la del Host
 * (D-111): todas las rutas son relativas a la API del subdominio.
 */
import type { ApiClient, DownloadedFile } from './client';
import { apiConfig } from './config';
import { ContractError, type CountedPage, parseCountedPage } from './contract';
import { withExpectedVersion } from './documentVersion';
import { filenameFromDisposition } from './reportExports';
import {
  CUSTOMER_DATA_MISSING_HEADER,
  CUSTOMER_PRINT_FIELDS,
  ISSUER_DATA_MISSING_HEADER,
  ISSUER_PRINT_FIELDS,
  type InvoicingSettings,
  missingDataCodes,
  parseInvoicingSettings,
  parseSalesInvoiceDetail,
  parseSalesInvoiceSummary,
  parseSalesInvoiceWrite,
  type SalesInvoiceDetail,
  type SalesInvoiceInput,
  type SalesInvoiceListQuery,
  type SalesInvoiceSummary,
  type SalesInvoiceWriteResult,
  salesInvoiceCreateBody,
  salesInvoiceListParams,
} from './salesInvoiceContract';

function options(signal?: AbortSignal) {
  return signal ? { signal } : {};
}

const INVOICE_ID = /^[1-9]\d{0,15}$/;

export function isSalesInvoiceId(value: string): boolean {
  return INVOICE_ID.test(value);
}

export function salesInvoiceEndpoint(invoiceId: string, action?: 'pdf' | 'edit' | 'issue'): string {
  if (!isSalesInvoiceId(invoiceId)) throw new Error('Id de factura no válido');
  const base = `${apiConfig.endpoints.salesInvoices}${encodeURIComponent(invoiceId)}/`;
  return action ? `${base}${action}/` : base;
}

export async function fetchSalesInvoices(
  client: ApiClient,
  query: SalesInvoiceListQuery,
  signal?: AbortSignal,
): Promise<CountedPage<SalesInvoiceSummary>> {
  const path = `${apiConfig.endpoints.salesInvoices}?${salesInvoiceListParams(query).toString()}`;
  return parseCountedPage(await client.request(path, options(signal)), parseSalesInvoiceSummary);
}

export async function fetchSalesInvoice(
  client: ApiClient,
  invoiceId: string,
  signal?: AbortSignal,
): Promise<SalesInvoiceDetail> {
  const invoice = parseSalesInvoiceDetail(
    await client.request(salesInvoiceEndpoint(invoiceId), options(signal)),
  );
  if (invoice.id !== invoiceId) throw new ContractError('La factura devuelta no es la pedida');
  return invoice;
}

export interface SalesInvoicePdf {
  blob: Blob;
  filename: string;
  /** Datos del cliente que faltan en el PDF (`X-Customer-Data-Missing`). */
  missingCustomer: { codes: (typeof CUSTOMER_PRINT_FIELDS)[number][]; unknown: boolean };
  /** Datos del emisor que faltan (`X-Issuer-Data-Missing`). */
  missingIssuer: { codes: (typeof ISSUER_PRINT_FIELDS)[number][]; unknown: boolean };
}

/** Nombre del PDF si el servidor no da uno válido. */
const FALLBACK_PDF_NAME = 'factura.pdf';

/**
 * Descarga el PDF con la sesión (cabecera Authorization), no con un enlace directo. El
 * idioma es el guardado en la factura: el endpoint no admite elegirlo.
 */
export async function downloadSalesInvoicePdf(
  client: ApiClient,
  invoiceId: string,
  signal?: AbortSignal,
): Promise<SalesInvoicePdf> {
  const file = (await client.request(salesInvoiceEndpoint(invoiceId, 'pdf'), {
    responseType: 'file',
    ...options(signal),
  })) as DownloadedFile;
  // Se comprueba la forma y no `instanceof Blob`: el Blob de la respuesta puede venir de
  // otro entorno (pruebas) y seguir siendo válido.
  const blob: unknown = file.blob;
  if (
    typeof blob !== 'object' ||
    blob === null ||
    typeof (blob as Partial<Blob>).size !== 'number' ||
    typeof (blob as Partial<Blob>).arrayBuffer !== 'function'
  ) {
    throw new ContractError('PDF sin archivo');
  }
  const name = filenameFromDisposition(file.contentDisposition);
  return {
    blob: file.blob,
    filename: /\.pdf$/i.test(name) ? name : FALLBACK_PDF_NAME,
    missingCustomer: missingDataCodes(
      file.headers.get(CUSTOMER_DATA_MISSING_HEADER),
      CUSTOMER_PRINT_FIELDS,
    ),
    missingIssuer: missingDataCodes(
      file.headers.get(ISSUER_DATA_MISSING_HEADER),
      ISSUER_PRINT_FIELDS,
    ),
  };
}

/** La respuesta debe ser la factura pedida (no otra cualquiera). */
function sameInvoice(result: SalesInvoiceWriteResult, invoiceId: string) {
  if (result.invoice.id !== invoiceId) {
    throw new ContractError('La factura devuelta no es la pedida');
  }
  return result;
}

/** Crear el borrador. La misma `idempotencyKey` con el mismo contenido no crea otro. */
export async function createSalesInvoice(
  client: ApiClient,
  input: SalesInvoiceInput,
  idempotencyKey: string,
): Promise<SalesInvoiceWriteResult> {
  const body = await client.request(apiConfig.endpoints.salesInvoices, {
    method: 'POST',
    body: salesInvoiceCreateBody(input),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  const result = parseSalesInvoiceWrite(body);
  if (result.invoice.status !== 'draft') throw new ContractError('El alta no es un borrador');
  return result;
}

/**
 * Editar el borrador con los campos que cambian (`salesInvoiceEditBody`).
 * `expectedVersion`: la versión con la que se abrió el borrador (409 si ya no es la
 * guardada).
 */
export async function editSalesInvoice(
  client: ApiClient,
  invoiceId: string,
  expectedVersion: number,
  changes: Record<string, unknown>,
  editToken?: string,
): Promise<SalesInvoiceWriteResult> {
  const body = await client.request(salesInvoiceEndpoint(invoiceId, 'edit'), {
    method: 'POST',
    body: withExpectedVersion(expectedVersion, changes),
    ...(editToken ? { headers: { 'X-Edit-Lock': editToken } } : {}),
  });
  return sameInvoice(parseSalesInvoiceWrite(body), invoiceId);
}

/**
 * Emitir (numera, contabiliza el asiento y deja la factura inmutable). Cuerpo
 * `{ expected_version }`: la versión que el usuario ve en la confirmación. La misma
 * `idempotencyKey` con el mismo cuerpo devuelve la misma emisión; otra versión exige otra
 * clave. Si la fecha del borrador cae en un periodo cerrado, `confirmedIssueDate` (hoy)
 * confirma emitir con esa fecha.
 */
export async function issueSalesInvoice(
  client: ApiClient,
  invoiceId: string,
  idempotencyKey: string,
  expectedVersion: number,
  confirmedIssueDate?: string,
): Promise<SalesInvoiceWriteResult> {
  const body = await client.request(salesInvoiceEndpoint(invoiceId, 'issue'), {
    method: 'POST',
    body: salesIssueBody(expectedVersion, confirmedIssueDate),
    headers: { [apiConfig.idempotencyHeader]: idempotencyKey },
  });
  const result = sameInvoice(parseSalesInvoiceWrite(body), invoiceId);
  if (result.invoice.status !== 'issued') {
    throw new ContractError('La factura devuelta no está emitida');
  }
  return result;
}

export function salesIssueBody(
  expectedVersion: number,
  confirmedIssueDate?: string,
): Record<string, unknown> {
  return withExpectedVersion(
    expectedVersion,
    confirmedIssueDate ? { confirmed_issue_date: confirmedIssueDate } : {},
  );
}

/** Borrar un borrador (204), con la versión que el usuario ve (409 si cambió). */
export async function deleteSalesInvoice(
  client: ApiClient,
  invoiceId: string,
  expectedVersion: number,
): Promise<void> {
  await client.request(salesInvoiceEndpoint(invoiceId), {
    method: 'DELETE',
    body: withExpectedVersion(expectedVersion),
  });
}

export async function fetchInvoicingSettings(
  client: ApiClient,
  signal?: AbortSignal,
): Promise<InvoicingSettings> {
  return parseInvoicingSettings(
    await client.request(apiConfig.endpoints.invoicingSettings, options(signal)),
  );
}
