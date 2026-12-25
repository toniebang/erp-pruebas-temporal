import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import { EXPORT_TOO_LARGE, type ReportExport } from '../api/reportExports';
import { isRecord } from '../api/contract';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import { describeApiError } from '../data/apiErrorMessage';
import styles from './ExportCsvButton.module.css';
import { useReportExport } from './useReportExport';

/**
 * «Exportar CSV» de un informe (icono en la barra de la lista): exporta con los filtros
 * aplicados (`spec`) y en el idioma de la interfaz. Sin `spec` (falta la cuenta del
 * mayor) el botón no se muestra.
 */
export function ExportCsvButton({ spec }: { spec: ReportExport | null }) {
  const { t } = useTranslation();
  const { run, busy, error } = useReportExport();
  if (spec === null) return null;

  return (
    <div className={styles.export}>
      <Button
        className={styles.button}
        onClick={() => void run(spec)}
        disabled={busy}
        aria-busy={busy}
        aria-label={busy ? t('reports.export.busy') : t('reports.export.button')}
        title={t('reports.export.button')}
      >
        <Icon name={busy ? 'loading' : 'download'} className={busy ? styles.spin : undefined} />
      </Button>
      {busy && (
        <span role="status" className={styles.visuallyHidden}>
          {t('reports.export.busy')}
        </span>
      )}
      {error !== null && (
        <p role="alert" className={styles.error}>
          {exportErrorMessage(error, t)}
        </p>
      )}
    </div>
  );
}

function exportErrorMessage(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (
      error.kind === 'validation' &&
      isRecord(error.body) &&
      error.body['code'] === EXPORT_TOO_LARGE
    ) {
      return t('reports.export.tooLarge');
    }
    if (error.kind === 'rateLimited') return t('reports.export.rateLimited');
    if (error.kind === 'serverBusy') return t('reports.export.timeout');
  }
  return `${t('reports.export.error')} ${describeApiError(error, t).message}`;
}
