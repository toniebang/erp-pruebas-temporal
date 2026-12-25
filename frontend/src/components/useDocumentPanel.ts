import { useCallback } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router';
import { INVOICE_PARAM, openedFromList, withInvoiceParam } from './documentPanel';

/**
 * Documento abierto en el panel lateral de la lista (`?invoice=`) y cómo cerrarlo. Si el
 * panel se abrió desde la lista, cerrar vuelve atrás (como el botón Atrás del navegador);
 * si se llegó por un enlace directo, quita el parámetro sin añadir otra entrada. En los
 * dos casos se conservan la pestaña y el periodo de la dirección, y los filtros de la
 * lista siguen en pantalla porque la lista no se desmonta.
 */
export function useDocumentPanel() {
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const invoiceId = params.get(INVOICE_PARAM);
  const fromList = openedFromList(location.state);

  const close = useCallback(() => {
    if (fromList) {
      void navigate(-1);
      return;
    }
    void navigate(
      { pathname: location.pathname, search: withInvoiceParam(params, null) },
      { replace: true },
    );
  }, [fromList, navigate, location.pathname, params]);

  return { invoiceId, close };
}
