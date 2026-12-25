import type { SalesWarning } from '../api/salesInvoiceContract';
import { SALES_WARNING_CODES } from '../api/salesInvoiceContract';
import { documentPanelPath } from '../components/documentPanel';

/** Ruta de la lista de facturas de venta. */
export const SALES_INVOICES_PATH = '/sales-invoices';
export const NEW_SALES_INVOICE_PATH = '/sales-invoices/new';

/** Una factura de venta: la lista con su panel abierto (no hay página de detalle propia). */
export function salesInvoicePath(invoiceId: string): string {
  return documentPanelPath(SALES_INVOICES_PATH, invoiceId);
}

/** Edición del borrador (`/sales-invoices/501/edit`). */
export function editSalesInvoicePath(invoiceId: string): string {
  return `${SALES_INVOICES_PATH}/${encodeURIComponent(invoiceId)}/edit`;
}

/**
 * Estado de la navegación al panel tras guardar: los avisos del servidor. Lleva la
 * sesión (usuario) y la empresa que lo crearon: queda en `history.state`, y tras un
 * cambio de usuario en la misma pestaña «Atrás» no debe mostrar avisos de otra sesión.
 */
export interface SalesNavigationState {
  done: 'saved';
  warnings: SalesWarning[];
  session: string;
  companyId: string;
}

function isWarning(value: unknown): value is SalesWarning {
  if (typeof value !== 'object' || value === null) return false;
  const { code, message } = value as Partial<SalesWarning>;
  return (
    typeof message === 'string' &&
    (code === null || (SALES_WARNING_CODES as readonly unknown[]).includes(code))
  );
}

export function salesNavigationStateOf(
  state: unknown,
  current: { session: string | null; companyId: string },
): SalesNavigationState | null {
  if (typeof state !== 'object' || state === null) return null;
  const { done, warnings, session, companyId } = state as Partial<SalesNavigationState>;
  if (done !== 'saved' || !Array.isArray(warnings)) return null;
  if (current.session === null || session !== current.session) return null;
  if (companyId !== current.companyId) return null;
  return { done, warnings: warnings.filter(isWarning), session, companyId };
}
