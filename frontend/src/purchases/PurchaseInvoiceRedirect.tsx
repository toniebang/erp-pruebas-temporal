import { Navigate, useLocation, useParams } from 'react-router';
import { purchaseInvoicePath } from './links';

/**
 * Dirección antigua del detalle (`/purchase-invoices/501`, enlaces guardados o
 * compartidos): sustituye la entrada por la lista con la factura abierta en el panel
 * lateral. Un id no válido llega igual al panel, que dice que la factura no existe.
 */
export function PurchaseInvoiceRedirect() {
  const { invoiceId = '' } = useParams();
  const { state } = useLocation() as { state: unknown };
  return <Navigate to={purchaseInvoicePath(invoiceId)} replace state={state} />;
}
