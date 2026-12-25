import type { ReactNode } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router';
import { INVOICE_LINK_ATTRIBUTE, OPENED_FROM_LIST, withInvoiceParam } from './documentPanel';

/**
 * Enlace de una fila de la lista que abre el documento en el panel lateral: misma
 * pantalla, mismos parámetros y `?invoice=<id>`. Es un enlace real (se puede abrir en
 * otra pestaña o copiar) y añade una entrada al historial, así Atrás cierra el panel.
 */
export function DocumentPanelLink({
  invoiceId,
  className,
  children,
}: {
  invoiceId: string;
  className?: string | undefined;
  children: ReactNode;
}) {
  const [params] = useSearchParams();
  const { pathname } = useLocation();
  return (
    <Link
      to={{ pathname, search: withInvoiceParam(params, invoiceId) }}
      state={OPENED_FROM_LIST}
      className={className}
      {...{ [INVOICE_LINK_ATTRIBUTE]: invoiceId }}
    >
      {children}
    </Link>
  );
}
