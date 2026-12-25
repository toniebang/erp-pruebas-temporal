import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { EntrySummary } from '../api/entryContract';
import { useCompany } from '../company/useCompany';
import { useFiscalYearName } from '../fiscalYears/useFiscalYearName';
import { LedgerStatus } from '../components/LedgerStatus';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { useFormat } from '../format/useFormat';
import { registrationText } from './entryLabels';
import { ReversalLinks } from './ReversalLinks';
import { entryPath } from './links';
import styles from './Entries.module.css';

/** Tabla de la lista de asientos. Totales en moneda base proporcionados por el servidor. */
export function EntriesTable({ entries }: { entries: readonly EntrySummary[] }) {
  const { t } = useTranslation();
  const format = useFormat();
  const { currency, id: companyId } = useCompany();
  const fiscalYearName = useFiscalYearName(companyId);
  const columns: TableColumn<EntrySummary>[] = [
    {
      key: 'number',
      header: t('entries.table.number'),
      render: (entry) => (
        <div className={styles.entryNumber}>
          <Link to={entryPath(entry.id)} className="num">
            {entry.number}
          </Link>
          <small>
            {entry.journalCode} ·{' '}
            {registrationText(t, entry.registrationNumber, fiscalYearName(entry.fiscalYearId))}
          </small>
        </div>
      ),
    },
    {
      key: 'date',
      header: t('entries.table.date'),
      render: (entry) => (
        <div className={styles.entryNumber}>
          <span className="num">{format.date(entry.date)}</span>
          {entry.operationDate && (
            <small>
              {t('lateEntry.operation')} · {format.date(entry.operationDate)}
            </small>
          )}
        </div>
      ),
    },
    {
      key: 'description',
      header: t('entries.table.description'),
      render: (entry) => <SafeText text={entry.description} />,
    },
    {
      key: 'reference',
      header: t('entries.table.reference'),
      render: (entry) => <SafeText text={entry.documentReference} />,
    },
    {
      key: 'lines',
      header: t('entries.table.lines'),
      numeric: true,
      render: (entry) => String(entry.lineCount),
    },
    {
      // parseEntrySummary garantiza que Debe y Haber coinciden.
      key: 'total',
      header: t('entries.table.total', { currency }),
      numeric: true,
      render: (entry) => (
        <span className={styles.amount}>
          {entry.totals ? format.amount(entry.totals.debit, { currency }) : '—'}
        </span>
      ),
    },
    {
      key: 'status',
      header: t('entries.table.status'),
      render: (entry) =>
        entry.reversalOfId || entry.reversedById ? (
          <ReversalLinks entry={entry} />
        ) : (
          <LedgerStatus state={entry.hasPartials ? 'reversal' : 'confirmed'}>
            {t(entry.hasPartials ? 'storno.partial' : 'entries.table.confirmed')}
          </LedgerStatus>
        ),
    },
  ];
  return (
    <Table
      caption={t('entries.table.caption')}
      hideCaption
      columns={columns}
      rows={entries}
      rowKey={(entry) => entry.id}
    />
  );
}
