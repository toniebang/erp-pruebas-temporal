import { documentPanelPath } from '../components/documentPanel';

/** Rutas de las pantallas de facturas de compra. */
export const PURCHASE_INVOICES_PATH = '/purchase-invoices';
export const NEW_PURCHASE_INVOICE_PATH = '/purchase-invoices/new';
export const RECEIVED_BOOK_PATH = '/purchase-invoices?tab=book';

/** Una factura: la lista con su panel abierto (no hay página de detalle propia). */
export function purchaseInvoicePath(invoiceId: string): string {
  return documentPanelPath(PURCHASE_INVOICES_PATH, invoiceId);
}

/** Dirección antigua del detalle (`/purchase-invoices/501`): redirige al panel. */
export function legacyPurchaseInvoicePath(invoiceId: string): string {
  return `${PURCHASE_INVOICES_PATH}/${encodeURIComponent(invoiceId)}`;
}

export function editPurchaseInvoicePath(invoiceId: string): string {
  return `${legacyPurchaseInvoicePath(invoiceId)}/edit`;
}

/**
 * Estado de la navegación al detalle: qué se acaba de hacer y los avisos del servidor.
 * Lleva la sesión (usuario) y la empresa que lo crearon: queda en `history.state`, y tras
 * un cambio de usuario en la misma pestaña «Atrás» no debe mostrar avisos de otra sesión.
 */
export interface PurchaseNavigationState {
  done: 'saved';
  warnings: string[];
  session: string;
  companyId: string;
}

export function navigationStateOf(
  state: unknown,
  current: { session: string | null; companyId: string },
): PurchaseNavigationState | null {
  if (typeof state !== 'object' || state === null) return null;
  const { done, warnings, session, companyId } = state as Partial<PurchaseNavigationState>;
  if (done !== 'saved' || !Array.isArray(warnings)) return null;
  if (current.session === null || session !== current.session) return null;
  if (companyId !== current.companyId) return null;
  return {
    done,
    warnings: warnings.filter((item): item is string => typeof item === 'string'),
    session,
    companyId,
  };
}
