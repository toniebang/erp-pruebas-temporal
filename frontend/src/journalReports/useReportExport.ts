import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { downloadReportExport, type ReportExport } from '../api/reportExports';
import { useServices } from '../app/servicesContext';
import { saveFile } from '../components/saveFile';
import { asLanguage } from '../i18n/languages';

/** Descarga de un informe en el idioma de la interfaz: una a la vez; al salir se cancela. */
export function useReportExport() {
  const { i18n } = useTranslation();
  const { client } = useServices();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  const run = async (spec: ReportExport) => {
    if (busy) return;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError(null);
    try {
      const file = await downloadReportExport(
        client,
        spec,
        asLanguage(i18n.language),
        abort.signal,
      );
      if (!abort.signal.aborted) saveFile(file.blob, file.filename);
    } catch (failure) {
      if (!abort.signal.aborted) setError(failure);
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  };
  return { run, busy, error };
}
