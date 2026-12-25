import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { DashboardEntry } from '../api/dashboardContract';
import { SafeText } from '../components/SafeText';
import { entryPath } from '../entries/links';
import { fiscalYearYears } from '../fiscalYears/useFiscalYearName';
import { useFormat } from '../format/useFormat';
import styles from './Dashboard.module.css';

/**
 * Últimos asientos (docs/dashboard.md §4.10): los 5 últimos por número de contabilización,
 * con «Registro N · ejercicio AAAA» como el diario, concepto, fecha y la marca «Storno de
 * X». Cada fila abre el asiento; el pie lleva al libro diario.
 *
 * Con las cifras ocultas (`hidden`, D-188 y B6), solo el número y la fecha: el concepto
 * y la marca de storno salen del DOM, como los importes.
 */
export function LatestEntries({
  entries,
  hidden = false,
}: {
  entries: readonly DashboardEntry[];
  hidden?: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const titleId = useId();
  return (
    <section className={styles.block} aria-labelledby={titleId}>
      <h2 id={titleId} className={styles.blockTitle}>
        {t('dashboard.entries.title')}
      </h2>
      {entries.length === 0 ? (
        <p className={styles.muted}>{t('dashboard.entries.empty')}</p>
      ) : (
        <ul role="list" className={styles.rows}>
          {entries.map((entry) => {
            const year = fiscalYearYears(entry.fiscalYear, (startYear, endYear) =>
              t('fiscal.yearSpan', { startYear, endYear }),
            );
            return (
              <li key={entry.id}>
                <Link to={entryPath(entry.id)} className={styles.rowLink}>
                  <span className={styles.rowMain}>
                    <span className={styles.code}>
                      {t('entries.registration.inYear', {
                        number: entry.registrationNumber,
                        year,
                      })}
                    </span>
                    {!hidden && (
                      <span className={styles.rowText}>
                        <SafeText text={entry.description} />
                      </span>
                    )}
                    {!hidden && entry.reversalOfNumber !== null && (
                      <span className={styles.rowHint}>
                        {t('entries.stornoOf', { number: entry.reversalOfNumber })}
                      </span>
                    )}
                  </span>
                  <span className={styles.rowDate}>{format.date(entry.date)}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      <Link to="/journal" className={styles.footLink}>
        {t('dashboard.entries.all')}
      </Link>
    </section>
  );
}
