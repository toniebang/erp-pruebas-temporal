import { useTranslation } from 'react-i18next';
import type { DebitCredit, ReportPeriod } from '../api/contract';
import type {
  Centralization,
  CentralizationJournalRow,
  CentralizationMonth,
} from '../api/entryContract';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { Tag } from '../components/Tag';
import { useCentralization } from '../data/entryQueries';
import { useFormat } from '../format/useFormat';
import { ReportHeading } from './ReportHeading';
import styles from './JournalReports.module.css';

export interface CentralizationTabProps {
  companyId: string;
  /** null: el periodo por defecto del servidor. */
  period: ReportPeriod | null;
}

/** Centralización mensual: Debe y Haber por diario y mes, con los totales del servidor. */
export function CentralizationTab({ companyId, period }: CentralizationTabProps) {
  const { t } = useTranslation();
  const query = useCentralization(companyId, period);
  return (
    <div className={styles.report}>
      <QueryBoundary
        query={query}
        loadingText={t('journalReports.centralization.loading')}
        errorTitle={t('journalReports.centralization.loadError')}
      >
        {(report) => (
          <>
            <ReportHeading period={report.period} snapshot={report.snapshot} />
            <CentralizationTables report={report} />
          </>
        )}
      </QueryBoundary>
    </div>
  );
}

type MonthRow =
  | { kind: 'journal'; month: CentralizationMonth; row: CentralizationJournalRow; first: boolean }
  | { kind: 'total'; month: CentralizationMonth };

function monthIso(month: CentralizationMonth): string {
  return `${String(month.year)}-${String(month.month).padStart(2, '0')}-01`;
}

function CentralizationTables({ report }: { report: Centralization }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency: report.currency });
  const range = {
    from: format.date(report.period.dateFrom),
    to: format.date(report.period.dateTo),
  };

  if (report.months.length === 0) {
    return <Notice>{t('journalReports.centralization.empty', range)}</Notice>;
  }

  const journalLabel = (row: CentralizationJournalRow) => (
    <>
      <span className={`${styles.strong} num`}>{row.journalCode}</span>{' '}
      <SafeText text={row.journalName} />{' '}
      {!row.journalIsActive && <Tag>{t('journalReports.centralization.inactive')}</Tag>}
    </>
  );

  const rows: MonthRow[] = report.months.flatMap((month) => [
    ...month.journals.map(
      (row, index) => ({ kind: 'journal', month, row, first: index === 0 }) as const,
    ),
    { kind: 'total', month } as const,
  ]);
  const amounts = (row: MonthRow): DebitCredit =>
    row.kind === 'journal' ? row.row : row.month.totals;

  const monthColumns: TableColumn<MonthRow>[] = [
    {
      key: 'month',
      header: t('journalReports.centralization.month'),
      render: (row) =>
        row.kind === 'journal' && row.first ? (
          <>
            <span className={styles.strong}>{format.month(monthIso(row.month))}</span>
            {row.month.partial && (
              <span className={styles.secondary}>{t('journalReports.centralization.partial')}</span>
            )}
          </>
        ) : row.kind === 'total' ? (
          t('journalReports.centralization.monthTotal', {
            month: format.month(monthIso(row.month)),
          })
        ) : (
          ''
        ),
    },
    {
      key: 'journal',
      header: t('journalReports.centralization.journal'),
      render: (row) => (row.kind === 'journal' ? journalLabel(row.row) : ''),
    },
    {
      key: 'debit',
      header: t('journalReports.centralization.debit'),
      numeric: true,
      render: (row) => amount(amounts(row).debit),
    },
    {
      key: 'credit',
      header: t('journalReports.centralization.credit'),
      numeric: true,
      render: (row) => amount(amounts(row).credit),
    },
  ];

  const journalColumns: TableColumn<CentralizationJournalRow>[] = [
    {
      key: 'journal',
      header: t('journalReports.centralization.journal'),
      render: journalLabel,
    },
    {
      key: 'debit',
      header: t('journalReports.centralization.debit'),
      numeric: true,
      render: (row) => amount(row.debit),
    },
    {
      key: 'credit',
      header: t('journalReports.centralization.credit'),
      numeric: true,
      render: (row) => amount(row.credit),
    },
  ];

  const totals = {
    label: t('journalReports.centralization.totals'),
    values: { debit: amount(report.totals.debit), credit: amount(report.totals.credit) },
  };
  return (
    <>
      <Table
        caption={t('journalReports.centralization.caption', range)}
        columns={monthColumns}
        rows={rows}
        rowKey={(row) =>
          row.kind === 'journal'
            ? `${monthIso(row.month)}-${row.row.journalId}`
            : `${monthIso(row.month)}-total`
        }
        rowClassName={(row) => (row.kind === 'total' ? styles.monthTotal : undefined)}
        totals={totals}
      />
      <Table
        caption={t('journalReports.centralization.journalsCaption', range)}
        columns={journalColumns}
        rows={report.journals}
        rowKey={(row) => row.journalId}
        totals={totals}
      />
      <p className={styles.note}>
        {t('journalReports.centralization.note', { currency: report.currency })}
      </p>
    </>
  );
}
