import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { SlidersHorizontal } from 'lucide-react';
import type { ReportPeriod } from '../api/contract';
import { useFiscalYears } from '../data/accountingQueries';
import { useFormat } from '../format/useFormat';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import styles from './EntryFilters.module.css';

const statuses = ['all', 'confirmed', 'draft'] as const;
export type EntryStatus = (typeof statuses)[number];

interface Props {
  companyId: string;
  status: EntryStatus;
  onStatus: (status: EntryStatus) => void;
  onSearch: (text: string) => void;
  period: ReportPeriod;
  onPeriod: (value: ReportPeriod) => void;
  confirmed: number | undefined;
  draft: number;
  actions: ReactNode;
  children: ReactNode;
}

export function EntryFilters({
  companyId,
  status,
  onStatus,
  onSearch,
  period,
  onPeriod,
  confirmed,
  draft,
  actions,
  children,
}: Props) {
  const { t } = useTranslation();
  const format = useFormat();
  const [text, setText] = useState('');
  const { data: years } = useFiscalYears(companyId);
  const months = (years ?? [])
    .flatMap((y) => y.periods)
    .sort((a, b) => b.startDate.localeCompare(a.startDate));
  const selected = months.find(
    (m) => m.startDate === period.dateFrom && m.endDate === period.dateTo,
  );
  const custom = !selected && Boolean(period.dateFrom || period.dateTo);
  const counts = { all: confirmed === undefined ? undefined : confirmed + draft, confirmed, draft };
  useEffect(() => {
    const timer = setTimeout(() => onSearch(text.trim()), 250);
    return () => clearTimeout(timer);
  }, [text, onSearch]);
  return (
    <ListBar
      actions={actions}
      search={
        <ListSearch
          label={t('entries.filters.search')}
          maxLength={200}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      }
    >
      <div className={styles.bar}>
        <div className={styles.segment} role="group" aria-label={t('entries.table.status')}>
          {statuses.map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={key === status}
              onClick={() => onStatus(key)}
            >
              {t(`entries.filters.${key}`)} <span>{counts[key] ?? '…'}</span>
            </button>
          ))}
        </div>
        <select
          className={styles.month}
          aria-label={t('entries.filters.month')}
          value={selected?.id ?? (custom ? 'custom' : '')}
          onChange={(e) => {
            const m = months.find((item) => item.id === e.target.value);
            onPeriod({ dateFrom: m?.startDate ?? '', dateTo: m?.endDate ?? '' });
          }}
        >
          <option value="">{t('entries.filters.month')}</option>
          {custom && (
            <option disabled value="custom">
              {t('entries.filters.range')}
            </option>
          )}
          {months.map((m) => (
            <option key={m.id} value={m.id}>
              {format.month(m.startDate)}
            </option>
          ))}
        </select>
        <details className={styles.advanced}>
          <summary title={t('entries.filters.more')} aria-label={t('entries.filters.more')}>
            <SlidersHorizontal aria-hidden="true" size={16} />
          </summary>
          {children}
        </details>
      </div>
    </ListBar>
  );
}
