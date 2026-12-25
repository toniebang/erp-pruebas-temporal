import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { FiscalYear, Period } from '../api/contract';
import { Table } from '../components/Table';
import { Tag } from '../components/Tag';
import { useFormat } from '../format/useFormat';
import styles from './FiscalYears.module.css';

/** Un ejercicio con sus periodos mensuales (solo lectura). */
export function FiscalYearSection({ year, current }: { year: FiscalYear; current: boolean }) {
  const { t } = useTranslation();
  const format = useFormat();
  const titleId = useId();
  const range = { start: format.date(year.startDate), end: format.date(year.endDate) };

  return (
    <section className={styles.year} aria-labelledby={titleId}>
      <div className={styles.yearHeader}>
        <h2 id={titleId}>{t('fiscal.year.title', range)}</h2>
        {current && <Tag>{t('fiscal.year.current')}</Tag>}
      </div>
      <Table<Period>
        caption={t('fiscal.table.caption', range)}
        hideCaption
        rows={year.periods}
        rowKey={(period) => period.id}
        columns={[
          {
            key: 'period',
            header: t('fiscal.table.period'),
            render: (period) => (
              <span className={styles.month}>{format.month(period.startDate)}</span>
            ),
          },
          {
            key: 'from',
            header: t('fiscal.table.from'),
            render: (period) => <span className="num">{format.date(period.startDate)}</span>,
          },
          {
            key: 'to',
            header: t('fiscal.table.to'),
            render: (period) => <span className="num">{format.date(period.endDate)}</span>,
          },
          {
            key: 'status',
            header: t('fiscal.table.status'),
            render: (period) => (
              <Tag tone={period.status === 'closed' ? 'positive' : 'neutral'}>
                {t(`fiscal.status.${period.status}`)}
              </Tag>
            ),
          },
          {
            key: 'deadline',
            header: t('fiscal.table.deadline'),
            render: (period) => (
              <span className="num">
                {period.closeOverdue
                  ? t('fiscal.overdue', { date: format.date(period.closeDeadline) })
                  : format.date(period.closeDeadline)}
              </span>
            ),
          },
        ]}
      />
    </section>
  );
}
