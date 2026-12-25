import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import type { FiscalYear } from '../api/contract';
import { useCompany } from '../company/useCompany';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { ListHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { useFiscalYears } from '../data/accountingQueries';
import { fiscalYearContaining } from '../fiscalYears/fiscalYears';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { type Status, type Selection, useCloseStatus } from './closeStatus';
import { TaskGroups } from './TaskGroups';
import styles from './Closing.module.css';

function Ring({ percent }: { percent?: number }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 36 36"
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
    >
      <circle cx="18" cy="18" r="16" stroke="var(--color-border)" strokeWidth="2.4" />
      {percent !== undefined && percent > 0 && (
        <circle
          cx="18"
          cy="18"
          r="16"
          stroke={percent === 100 ? 'var(--color-ok)' : 'var(--color-primary)'}
          strokeWidth="2.4"
          pathLength="100"
          strokeDasharray={String(percent) + ' 100'}
          transform="rotate(-90 18 18)"
        />
      )}
      <path
        d="m11 13 1.4 1.4 2.4-2.6 M18 13h7 m-14 5 1.4 1.4 2.4-2.6 M18 18h7 m-14 5 1.4 1.4 2.4-2.6 M18 23h7"
        strokeWidth="1.5"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function CloseIndicator() {
  const company = useCompany();
  const { data } = useFiscalYears(company.id);
  const today = useBusinessToday();
  const current = data && fiscalYearContaining(data, today);
  return current ? <Indicator key={current.id} year={current} /> : null;
}

function Indicator({ year }: { year: FiscalYear }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const query = useCloseStatus(year.id);
  const data = query.isError ? undefined : query.data;
  const title = t('closing.short', { year: year.endDate.slice(0, 4) });
  const label = data
    ? [title, t('closing.label', data), String(data.percent) + '%'].join(' · ')
    : title;
  const close = () => setOpen(false);
  return (
    <>
      <button
        className={styles.indicator}
        type="button"
        title={label}
        aria-label={label}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <span className={styles.icon}>
          <Ring {...(data && { percent: data.percent })} />
          {data && data.pending > 0 && <span className={styles.badge}>{data.pending}</span>}
        </span>
        <span className={styles.caption}>
          {title}
          {data && (
            <strong>
              {data.done}/{data.total} · {data.percent}%
            </strong>
          )}
        </span>
      </button>
      {open && (
        <Dialog icon="closing" title={title} onClose={close}>
          <Panel year={year} onClose={close} />
          <DialogActions>
            <Button onClick={close}>{t('closing.hide')}</Button>
            <Link className={styles.all} to="/closing" onClick={close}>
              {t('closing.open')} →
            </Link>
          </DialogActions>
        </Dialog>
      )}
    </>
  );
}

export function ClosingPage() {
  const { t } = useTranslation();
  const company = useCompany();
  const years = useFiscalYears(company.id);
  const [params, setParams] = useSearchParams();
  const today = useBusinessToday();
  const format = useFormat();
  return (
    <section className={styles.page}>
      <ListHeader title={t('closing.title')} />
      <QueryBoundary
        query={years}
        loadingText={t('fiscal.loading')}
        errorTitle={t('fiscal.loadError')}
      >
        {(rows) => {
          const current = fiscalYearContaining(rows, today);
          const ordered = [...rows].sort((a, b) => b.startDate.localeCompare(a.startDate));
          const year = rows.find((row) => row.id === params.get('year')) ?? current ?? ordered[0];
          if (!year)
            return (
              <p>
                {t('closing.empty')} <Link to="/periods">{t('nav.periods')}</Link>
              </p>
            );
          return (
            <>
              <label className={styles.year}>
                {t('closing.year')}
                <select value={year.id} onChange={(e) => setParams({ year: e.target.value })}>
                  {ordered.map((row) => (
                    <option key={row.id} value={row.id}>
                      {format.date(row.startDate)} – {format.date(row.endDate)}
                    </option>
                  ))}
                </select>
              </label>
              <Panel year={year} key={year.id} />
            </>
          );
        }}
      </QueryBoundary>
    </section>
  );
}

function Panel({ year, onClose }: { year: FiscalYear; onClose?: () => void }) {
  const { t } = useTranslation();
  const [selection, select] = useState<Selection>();
  const query = useCloseStatus(year.id, selection);
  return (
    <div className={styles.panel}>
      <QueryBoundary
        query={query}
        loadingText={t('closing.loading')}
        errorTitle={t('closing.error')}
      >
        {(data) => (
          <>
            <Progress data={data} />
            <TaskGroups data={data} year={year} select={select} onClose={onClose} />
          </>
        )}
      </QueryBoundary>
      {!onClose && (
        <div>
          <Button
            disabled={query.isFetching}
            onClick={() => {
              void query.refetch();
            }}
          >
            {t('closing.refresh')}
          </Button>
        </div>
      )}
    </div>
  );
}

function Progress({ data }: { data: Status }) {
  const { t } = useTranslation();
  return (
    <div className={styles.summary}>
      <div className={styles.score}>
        <strong>{data.percent}%</strong>
        <div>
          {t('closing.label', data)}
          <progress value={data.done} max={data.total} aria-label={t('closing.title')} />
        </div>
      </div>
      <p>{t('closing.hint')}</p>
    </div>
  );
}
