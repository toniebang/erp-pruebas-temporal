import { useTranslation } from 'react-i18next';
import type { ReportPeriod } from '../api/contract';
import type { ReportSnapshot } from '../api/entryContract';
import { useFormat } from '../format/useFormat';
import styles from './JournalReports.module.css';

/**
 * Periodo del informe (el que ha aplicado el servidor) y, en discreto, su foto fija:
 * último número de contabilización incluido (serie global de la empresa, que no se
 * reinicia; el de registro vuelve a 1 en cada ejercicio) y cuándo se generó. Con ellos se ve si un informe
 * impreso antes ha cambiado.
 */
export function ReportHeading({
  period,
  snapshot,
}: {
  period: ReportPeriod;
  snapshot: ReportSnapshot;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  return (
    <div className={styles.heading}>
      <p role="status">
        {t('journalReports.period', {
          from: format.date(period.dateFrom),
          to: format.date(period.dateTo),
        })}
      </p>
      <p className={styles.snapshot}>
        {t('journalReports.snapshot', {
          number: snapshot.lastPostingNumber,
          at: format.dateTime(snapshot.generatedAt),
        })}
      </p>
    </div>
  );
}
