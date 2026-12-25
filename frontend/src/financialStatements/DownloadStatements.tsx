import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import button from '../components/Button.module.css';
import { RowMenu } from '../components/RowMenu';
import { describeApiError } from '../data/apiErrorMessage';
import styles from '../journalReports/ExportCsvButton.module.css';
import { useReportExport } from '../journalReports/useReportExport';

/** Descargar los tres estados del ejercicio en PDF o Excel, con las líneas de la pantalla. */
export function DownloadStatements({
  fiscalYearId,
  includeZero,
}: {
  fiscalYearId: string;
  includeZero: boolean;
}) {
  const { t } = useTranslation();
  const { run, busy, error } = useReportExport();
  const item = (fileType: 'pdf' | 'xlsx', icon: 'filePdf' | 'fileExcel') => ({
    label: t(`statements.download.${fileType}`),
    icon,
    onSelect: () =>
      void run({
        report: 'financialStatements',
        period: null,
        fiscalYearId,
        fileType,
        includeZero,
      }),
  });
  return (
    <div className={styles.export}>
      <RowMenu
        label={busy ? t('statements.download.busy') : t('statements.download.button')}
        icon="download"
        // Mismo botón que «Exportar CSV» en los demás informes.
        className={`${button.button} ${button.secondary} ${styles.button}`}
        busy={busy}
        items={[item('pdf', 'filePdf'), item('xlsx', 'fileExcel')]}
      />
      {busy && (
        <span role="status" className={styles.visuallyHidden}>
          {t('statements.download.busy')}
        </span>
      )}
      {error !== null && (
        <p role="alert" className={styles.error}>
          {errorMessage(error, t)}
        </p>
      )}
    </div>
  );
}

function errorMessage(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (error.kind === 'rateLimited') return t('reports.export.rateLimited');
    if (error.kind === 'serverBusy') return t('statements.download.timeout');
    if (error.kind === 'notFound') return t('statements.notFound');
  }
  return `${t('statements.download.error')} ${describeApiError(error, t).message}`;
}
