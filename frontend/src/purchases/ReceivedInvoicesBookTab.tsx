import { useSearchParams } from 'react-router';
import { isValidIsoDate } from '../format/today';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { ReportPeriod } from '../api/contract';
import type {
  ManualMovement,
  ReceivedInvoiceRow,
  ReceivedInvoicesBook,
} from '../api/purchaseInvoiceContract';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { Notice } from '../components/Notice';
import { Pager } from '../components/Pager';
import { PeriodFilter } from '../components/PeriodFilter';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { useReceivedInvoices } from '../data/purchaseInvoiceQueries';
import { entryPath } from '../entries/links';
import { absDecimal } from '../format/decimalMath';
import { isZeroAmount } from '../format/decimalText';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { DocumentPanelLink } from '../components/DocumentPanelLink';
import styles from '../entries/Entries.module.css';

/** Libro de facturas recibidas: periodo, totales del servidor y control de cuadre. */
export function ReceivedInvoicesBookTab({ companyId }: { companyId: string }) {
  const { t } = useTranslation();
  const today = useBusinessToday();
  // null: el periodo por defecto del servidor (1 de enero a hoy).
  const [params] = useSearchParams();
  const [period, setPeriod] = useState<ReportPeriod | null>(() => {
    const dateFrom = params.get('date_from') ?? '';
    const dateTo = params.get('date_to') ?? '';
    return isValidIsoDate(dateFrom) && isValidIsoDate(dateTo) && dateFrom <= dateTo
      ? { dateFrom, dateTo }
      : null;
  });
  const [page, setPage] = useState(1);
  const [text, setText] = useState('');
  const search = useDebouncedValue(text.trim(), 300);
  const query = useReceivedInvoices(companyId, { period, search, page });
  return (
    <div className={styles.page}>
      <ListBar
        search={
          <ListSearch
            label={t('purchases.filters.search')}
            maxLength={200}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setPage(1);
            }}
          />
        }
      >
        <PeriodFilter
          value={period ?? { dateFrom: `${today.slice(0, 4)}-01-01`, dateTo: today }}
          onApply={(next) => {
            setPeriod(next);
            setPage(1);
          }}
        />
      </ListBar>
      <Notice variant="warning">{t('purchases.book.notice')}</Notice>
      <QueryBoundary
        query={query}
        loadingText={t('purchases.book.loading')}
        errorTitle={t('purchases.book.loadError')}
      >
        {(book) => (
          <>
            <BookBody book={book} searching={search !== ''} />
            <Pager
              label={t('purchases.book.pager')}
              page={book.page.page}
              pages={Math.max(1, book.page.numPages)}
              busy={query.isPlaceholderData}
              onPage={setPage}
            />
          </>
        )}
      </QueryBoundary>
    </div>
  );
}

function BookBody({ book, searching }: { book: ReceivedInvoicesBook; searching: boolean }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency: book.currency });
  const date = (value: string) => <span className="num">{format.date(value)}</span>;
  const range = { from: format.date(book.period.dateFrom), to: format.date(book.period.dateTo) };
  const check = book.ledgerCheck;

  const columns: TableColumn<ReceivedInvoiceRow>[] = [
    {
      key: 'number',
      header: t('purchases.fields.number'),
      render: (row) => (
        <>
          <DocumentPanelLink invoiceId={row.id} className={`${styles.strong} num`}>
            {row.number}
          </DocumentPanelLink>
          {row.outOfDateOrder && (
            <span className={styles.secondary}>{t('purchases.book.outOfOrderMark')}</span>
          )}
        </>
      ),
    },
    {
      key: 'registrationDate',
      header: t('purchases.fields.registrationDate'),
      render: (row) => date(row.registrationDate),
    },
    {
      key: 'supplierNumber',
      header: t('purchases.fields.supplierNumber'),
      render: (row) => <SafeText text={row.supplierInvoiceNumber} />,
    },
    {
      key: 'supplierDate',
      header: t('purchases.fields.supplierDate'),
      render: (row) => date(row.supplierInvoiceDate),
    },
    {
      key: 'supplier',
      header: t('purchases.fields.supplier'),
      render: (row) => (
        <>
          <SafeText text={row.supplierName} />
          {row.supplierTaxId && (
            <span className={styles.secondary}>
              <SafeText text={row.supplierTaxId} />
            </span>
          )}
        </>
      ),
    },
    { key: 'dueDate', header: t('purchases.fields.dueDate'), render: (row) => date(row.dueDate) },
    {
      key: 'entry',
      header: t('purchases.fields.entry'),
      render: (row) => (
        <Link to={entryPath(row.journalEntryId)} className="num">
          {row.journalEntryNumber}
        </Link>
      ),
    },
    {
      key: 'base',
      header: t('purchases.fields.base'),
      numeric: true,
      render: (row) => amount(row.base),
    },
    {
      key: 'total',
      header: t('purchases.fields.total'),
      numeric: true,
      render: (row) => amount(row.total),
    },
  ];

  return (
    <>
      <div>
        <p role="status">{t('purchases.book.period', range)}</p>
        <p className={styles.note}>
          {t('purchases.book.snapshot', {
            number: book.lastPostingNumber,
            at: format.dateTime(book.generatedAt),
          })}
        </p>
      </div>
      {book.outOfDateOrder.count > 0 && (
        <Notice variant="warning">
          {t('purchases.book.outOfOrder', { count: book.outOfDateOrder.count })}
        </Notice>
      )}
      {book.totals.count === 0 ? (
        <Notice>{t('purchases.book.empty', range)}</Notice>
      ) : searching && book.rows.length === 0 ? (
        <Notice>{t('purchases.noResults')}</Notice>
      ) : (
        <Table
          caption={t('purchases.book.caption', range)}
          hideCaption
          columns={columns}
          rows={book.rows}
          rowKey={(row) => row.id}
          totals={
            searching
              ? undefined
              : {
                  label: t('purchases.book.totals', { count: book.totals.count }),
                  values: { base: amount(book.totals.base), total: amount(book.totals.total) },
                }
          }
        />
      )}
      <section className={styles.document} aria-labelledby="received-book-check">
        <h2 id="received-book-check">{t('purchases.book.checkTitle')}</h2>
        <dl className={styles.dataList}>
          <div className={styles.dataItem}>
            <dt>{t('purchases.book.bookTotal')}</dt>
            <dd className="num">{amount(check.bookTotal)}</dd>
          </div>
          <div className={styles.dataItem}>
            <dt>
              {t('purchases.book.entriesCredit', {
                journal: check.journalCode ?? t('purchases.notSet'),
              })}
            </dt>
            <dd className="num">{amount(check.invoiceEntriesCredit)}</dd>
          </div>
          <div className={styles.dataItem}>
            <dt>{t('purchases.book.difference')}</dt>
            <dd className="num">{amount(check.difference)}</dd>
          </div>
        </dl>
        <p role="status" className={check.balanced ? styles.balanced : styles.unbalanced}>
          {check.balanced
            ? t('purchases.book.balanced')
            : t('purchases.book.unbalanced', {
                amount: amount(absDecimal(check.difference)),
                currency: book.currency,
              })}
        </p>
        <ManualMovements book={book} />
        <p className={styles.note}>{t('purchases.book.checkLimits')}</p>
      </section>
    </>
  );
}

function ManualMovements({ book }: { book: ReceivedInvoicesBook }) {
  const { t } = useTranslation();
  const format = useFormat();
  const manual = book.ledgerCheck.manual;
  const amount = (value: string) =>
    isZeroAmount(value) ? '' : format.amount(value, { currency: book.currency });
  if (manual.count === 0) return <p>{t('purchases.book.noManual')}</p>;
  const columns: TableColumn<ManualMovement & { index: number }>[] = [
    {
      key: 'entry',
      header: t('purchases.fields.entry'),
      render: (row) => (
        <Link to={entryPath(row.entryId)} className="num">
          {row.entryNumber}
        </Link>
      ),
    },
    {
      key: 'date',
      header: t('purchases.book.date'),
      render: (row) => <span className="num">{format.date(row.date)}</span>,
    },
    {
      key: 'reference',
      header: t('purchases.book.reference'),
      render: (row) => <SafeText text={row.documentReference} />,
    },
    { key: 'account', header: t('purchases.register.account'), render: (row) => row.accountCode },
    {
      key: 'party',
      header: t('purchases.register.party'),
      render: (row) => (row.partyName ? <SafeText text={row.partyName} /> : ''),
    },
    {
      key: 'debit',
      header: t('purchases.register.debit'),
      numeric: true,
      render: (row) => amount(row.debit),
    },
    {
      key: 'credit',
      header: t('purchases.register.credit'),
      numeric: true,
      render: (row) => amount(row.credit),
    },
  ];
  return (
    <>
      <Notice variant="warning">
        {t('purchases.book.manual', {
          count: manual.count,
          journals: manual.journalCodes.join(', '),
          net: format.amount(manual.net, { currency: book.currency }),
          currency: book.currency,
        })}
      </Notice>
      <Table
        caption={t('purchases.book.manualCaption')}
        columns={columns}
        rows={manual.results.map((row, index) => ({ ...row, index }))}
        rowKey={(row) => String(row.index)}
        totals={{
          label: t('purchases.book.manualTotals'),
          values: {
            debit: format.amount(manual.debitTotal, { currency: book.currency }),
            credit: format.amount(manual.creditTotal, { currency: book.currency }),
          },
        }}
      />
      {manual.truncated && <p className={styles.note}>{t('purchases.book.manualTruncated')}</p>}
    </>
  );
}
