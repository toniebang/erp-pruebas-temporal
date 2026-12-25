/**
 * Documento (factura de compra o de venta) abierto en el panel lateral de su lista:
 * parámetro de la dirección, marca del historial y atributo de la fila. Lo comparten
 * `useDocumentPanel` y `DocumentPanelLink` (docs/diseno.md, «Panel lateral de documento»).
 */

/** Parámetro de la lista con el documento abierto en el panel lateral (`?invoice=501`). */
export const INVOICE_PARAM = 'invoice';

/** Atributo con el que la lista localiza la fila para devolverle el foco al cerrar. */
export const INVOICE_LINK_ATTRIBUTE = 'data-invoice-link';

/** Los parámetros actuales de la lista (pestaña, periodo) con el documento abierto o sin él. */
export function withInvoiceParam(params: URLSearchParams, invoiceId: string | null): string {
  const next = new URLSearchParams(params);
  if (invoiceId === null) next.delete(INVOICE_PARAM);
  else next.set(INVOICE_PARAM, invoiceId);
  const search = next.toString();
  return search === '' ? '' : `?${search}`;
}

/** `/lista?invoice=<id>`: la lista con el panel del documento abierto. */
export function documentPanelPath(listPath: string, invoiceId: string): string {
  return `${listPath}?${new URLSearchParams({ [INVOICE_PARAM]: invoiceId }).toString()}`;
}

/**
 * Marca en el historial de que el panel se abrió desde la lista (entrada nueva encima de
 * la lista): cerrarlo vuelve atrás en lugar de añadir otra entrada.
 */
export const OPENED_FROM_LIST = { documentPanel: 'list' } as const;

export function openedFromList(state: unknown): boolean {
  return (
    typeof state === 'object' &&
    state !== null &&
    (state as { documentPanel?: unknown }).documentPanel === OPENED_FROM_LIST.documentPanel
  );
}

/** El enlace de la fila del documento `invoiceId` dentro de `container` (para el foco). */
export function rowLinkOf(
  container: HTMLElement | null,
  invoiceId: string | null,
  isValidId: (id: string) => boolean,
): HTMLElement | null {
  if (container === null || invoiceId === null || !isValidId(invoiceId)) return null;
  return container.querySelector<HTMLElement>(`[${INVOICE_LINK_ATTRIBUTE}="${invoiceId}"]`);
}
