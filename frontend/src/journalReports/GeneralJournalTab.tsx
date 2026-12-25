import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { ReportPeriod } from '../api/contract';
import {
  type GeneralJournal,
  type GeneralJournalEntry,
  type GeneralJournalLine,
  type GeneralJournalOrder,
} from '../api/entryContract';
import { Notice } from '../components/Notice';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { useGeneralJournal } from '../data/entryQueries';
import { registrationText } from '../entries/entryLabels';
import { entryPath } from '../entries/links';
import { useFiscalYearName } from '../fiscalYears/useFiscalYearName';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';
import { ReportHeading } from './ReportHeading';
import styles from './JournalReports.module.css';

export interface GeneralJournalTabProps {
  companyId: string;
  /** null: el periodo por defecto del servidor. */
  period: ReportPeriod | null;
  /** Orden del libro; lo guarda la pantalla para exportar con el mismo. */
  order: GeneralJournalOrder;
  search: string;
}

/** Libro diario general: asientos del periodo con sus líneas, paginado por asientos. */
export function GeneralJournalTab({ companyId, period, order, search }: GeneralJournalTabProps) {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const query = useGeneralJournal(companyId, { period, order, search, page });
  return (
    <div className={styles.report}>
      <QueryBoundary
        query={query}
        loadingText={t('journalReports.general.loading')}
        errorTitle={t('journalReports.general.loadError')}
      >
        {(report) => (
          <>
            <ReportHeading period={report.period} snapshot={report.snapshot} />
            <JournalTable companyId={companyId} report={report} searching={search !== ''} />
            <Pager
              label={t('journalReports.general.pager')}
              page={report.page.page}
              pages={report.page.numPages}
              busy={query.isPlaceholderData}
              onPage={setPage}
            />
          </>
        )}
      </QueryBoundary>
    </div>
  );
}

/** Fila del libro: la cabecera de un asiento o una de sus líneas. */
type Row =
  | { kind: 'entry'; entry: GeneralJournalEntry }
  | { kind: 'line'; entry: GeneralJournalEntry; line: GeneralJournalLine };

function JournalTable({
  companyId,
  report,
  searching,
}: {
  companyId: string;
  report: GeneralJournal;
  searching: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const fiscalYearName = useFiscalYearName(companyId);
  const amount = (value: string) => format.amount(value, { currency: report.currency });
  /** Debe y Haber a cero se dejan en blanco, como en el libro de papel. */
  const movement = (value: string) => (isZeroAmount(value) ? '' : amount(value));
  const range = {
    from: format.date(report.period.dateFrom),
    to: format.date(report.period.dateTo),
  };

  if (report.page.count === 0 && searching) return <Notice>{t('entries.noResults')}</Notice>;
  if (report.page.count === 0) return <Notice>{t('journalReports.general.empty', range)}</Notice>;

  const rows: Row[] = report.entries.flatMap((entry) => [
    { kind: 'entry', entry } as const,
    ...entry.lines.map((line) => ({ kind: 'line', entry, line }) as const),
  ]);

  const columns: TableColumn<Row>[] = [
    {
      key: 'date',
      header: t('journalReports.general.date'),
      render: (row) =>
        row.kind === 'entry' ? <span className="num">{format.date(row.entry.date)}</span> : '',
    },
    {
      key: 'entry',
      header: t('journalReports.general.entry'),
      render: (row) =>
        row.kind === 'entry' ? (
          <>
            <Link to={entryPath(row.entry.id)} className={`${styles.strong} num`}>
              {row.entry.number}
            </Link>
            <span className={styles.secondary}>
              {registrationText(
                t,
                row.entry.registrationNumber,
                fiscalYearName(row.entry.fiscalYearId),
              )}
            </span>
            {row.entry.reversalOfId && row.entry.reversalOfNumber && (
              <Link to={entryPath(row.entry.reversalOfId)} className={styles.secondary}>
                {t(row.entry.storno ? 'entries.stornoOf' : 'entries.reversalOf', {
                  number: row.entry.reversalOfNumber,
                })}
              </Link>
            )}
          </>
        ) : (
          ''
        ),
    },
    {
      key: 'reference',
      header: t('journalReports.general.reference'),
      render: (row) =>
        row.kind === 'entry' ? <SafeText text={row.entry.documentReference} /> : '',
    },
    {
      key: 'account',
      header: t('journalReports.general.account'),
      render: (row) =>
        row.kind === 'line' ? (
          <>
            <span className={`${styles.strong} num`}>{row.line.accountCode}</span>
            <span className={styles.secondary}>
              <SafeText text={row.line.accountName} />
            </span>
          </>
        ) : (
          ''
        ),
    },
    {
      key: 'description',
      header: t('journalReports.general.description'),
      render: (row) =>
        row.kind === 'entry' ? (
          <span className={styles.strong}>
            <SafeText text={row.entry.description} />
          </span>
        ) : (
          <SafeText text={row.line.description} />
        ),
    },
    {
      key: 'debit',
      header: t('journalReports.general.debit'),
      numeric: true,
      render: (row) => (row.kind === 'line' ? movement(row.line.debit) : ''),
    },
    {
      key: 'credit',
      header: t('journalReports.general.credit'),
      numeric: true,
      render: (row) => (row.kind === 'line' ? movement(row.line.credit) : ''),
    },
  ];

  return (
    <>
      <Table
        caption={t('journalReports.general.caption', range)}
        hideCaption
        columns={columns}
        rows={rows}
        rowKey={(row) =>
          row.kind === 'entry' ? `e${row.entry.id}` : `l${row.entry.id}-${String(row.line.lineNo)}`
        }
        rowClassName={(row) => (row.kind === 'entry' ? styles.entryRow : undefined)}
        totals={
          searching
            ? undefined
            : {
                label: t('journalReports.general.totals'),
                values: {
                  debit: amount(report.totals.debit),
                  credit: amount(report.totals.credit),
                },
              }
        }
      />
      <p className={styles.note}>
        {t('journalReports.general.note', { currency: report.currency })}
      </p>
    </>
  );
}
