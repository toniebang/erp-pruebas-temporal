import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { DashboardPeriod } from '../api/dashboardContract';
import { Icon, type IconName } from '../components/Icon';
import { useFormat } from '../format/useFormat';
import styles from './Dashboard.module.css';

const STATUS_ICON: Record<DashboardPeriod['status'], IconName> = {
  open: 'open',
  locked: 'locked',
  closed: 'confirmed',
};

/** Mes corto de un periodo («ene 2026»). */
function periodMonth(isoDate: string, locale: string): string {
  const [year, month] = isoDate.split('-').map(Number);
  return new Intl.DateTimeFormat(locale, {
    timeZone: 'UTC',
    month: 'short',
    year: 'numeric',
  }).format(new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, 1)));
}

/**
 * Estado de los periodos (docs/dashboard.md §4.9): un mes por casilla con su icono y su
 * estado escrito (nunca solo el color). Un periodo vencido (D-055) dice «Vencido» con su
 * fecha límite y la misma nota que la pantalla de periodos. Cada mes lleva a
 * «Periodos y cierres»; debajo, el fin del ejercicio.
 */
export function PeriodStrip({
  yearId,
  yearEnd,
  periods,
}: {
  yearId: string;
  yearEnd: string;
  periods: readonly DashboardPeriod[];
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const titleId = useId();
  const to = '/periods?year=' + encodeURIComponent(yearId);
  const anyOverdue = periods.some((p) => p.closeOverdue);
  return (
    <section className={styles.block} aria-labelledby={titleId}>
      <h2 id={titleId} className={styles.blockTitle}>
        {t('dashboard.periods.title')}
      </h2>
      {periods.length === 0 ? (
        <p className={styles.muted}>{t('dashboard.periods.empty')}</p>
      ) : (
        <ul role="list" className={styles.periods}>
          {periods.map((period) => {
            const status = t(`fiscal.status.${period.status}`);
            return (
              <li key={period.id}>
                <Link
                  to={to}
                  className={styles.period}
                  data-overdue={period.closeOverdue || undefined}
                  title={format.month(period.startDate)}
                >
                  <span className={styles.periodMonth}>
                    {periodMonth(period.startDate, format.locale)}
                  </span>
                  <span className={styles.periodStatus}>
                    <Icon
                      name={period.closeOverdue ? 'overdue' : STATUS_ICON[period.status]}
                      size={14}
                    />
                    {period.closeOverdue ? t('dashboard.periods.overdue') : status}
                  </span>
                  {period.closeOverdue && (
                    <span className={styles.periodDeadline}>
                      {t('dashboard.periods.deadline', {
                        date: format.date(period.closeDeadline),
                      })}
                    </span>
                  )}
                  {period.closeOverdue && <span className="visually-hidden">{status}</span>}
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      <p className={styles.muted}>
        {t('dashboard.periods.yearEnd', { date: format.date(yearEnd) })}
      </p>
      {anyOverdue && <p className={styles.footnote}>{t('fiscal.deadlineNote')}</p>}
    </section>
  );
}
