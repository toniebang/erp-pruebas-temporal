import { Navigate, useLocation, useParams } from 'react-router';
import { salesInvoicePath } from './links';

/**
 * Dirección antigua del detalle (`/sales-invoices/501`, enlazada desde las tareas de
 * cierre y en enlaces guardados): sustituye la entrada por la lista con la factura
 * abierta en el panel lateral. Un id no válido llega igual al panel, que dice que la
 * factura no existe.
 */
export function SalesInvoiceRedirect() {
  const { invoiceId = '' } = useParams();
  const { state } = useLocation() as { state: unknown };
  return <Navigate to={salesInvoicePath(invoiceId)} replace state={state} />;
}
