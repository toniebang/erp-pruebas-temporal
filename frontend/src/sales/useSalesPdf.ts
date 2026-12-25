import { useEffect, useRef, useState } from 'react';
import { downloadSalesInvoicePdf, type SalesInvoicePdf } from '../api/salesInvoices';
import { useServices } from '../app/servicesContext';
import { saveFile } from '../components/saveFile';

export interface SalesPdfState {
  busy: boolean;
  result: SalesInvoicePdf | null;
  error: unknown;
  download: () => void;
}

/**
 * Descarga del PDF de una factura con la sesión. El PDF sale en el idioma guardado en la
 * factura: el servidor no admite elegirlo al descargar (se elige en el borrador, parte 2).
 * Pulsar otra vez mientras descarga no pide otro; cerrar el panel cancela la descarga.
 */
export function useSalesPdf(invoiceId: string): SalesPdfState {
  const { client } = useServices();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<SalesInvoicePdf | null>(null);
  const controller = useRef<AbortController | null>(null);
  const running = useRef(false);
  useEffect(() => () => controller.current?.abort(), []);

  const run = async () => {
    if (running.current) return;
    running.current = true;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const pdf = await downloadSalesInvoicePdf(client, invoiceId, abort.signal);
      if (abort.signal.aborted) return;
      saveFile(pdf.blob, pdf.filename);
      setResult(pdf);
    } catch (failure) {
      if (!abort.signal.aborted) setError(failure);
    } finally {
      running.current = false;
      if (!abort.signal.aborted) setBusy(false);
    }
  };

  return { busy, result, error, download: () => void run() };
}
