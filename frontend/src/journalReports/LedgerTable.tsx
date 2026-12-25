import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { isNegativeDecimal, type LedgerLine, type PartyLedger } from '../api/contract';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { entryPath } from '../entries/links';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';
import styles from './JournalReports.module.css';

/** Fila compartida por el mayor general y el de terceros: el saldo anterior (solo en la primera página) o una línea. */
type LedgerRow = { kind: 'opening'; balance: string } | { kind: 'line'; line: LedgerLine };

export function LedgerTable({
  ledger,
  name,
  account = false,
}: {
  ledger: Omit<PartyLedger, 'party'>;
  name: string;
  account?: boolean;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency: ledger.currency });
  /** Debe y Haber a cero se dejan en blanco, como en el libro de papel. */
  const movement = (value: string) => (isZeroAmount(value) ? '' : amount(value));
  const range = {
    from: format.date(ledger.period.dateFrom),
    to: format.date(ledger.period.dateTo),
  };

  if (ledger.page.count === 0 && isZeroAmount(ledger.openingBalance)) {
    return (
      <Notice>
        {account ? t('reports.emptyLedger', range) : t('parties.ledger.empty', range)}
      </Notice>
    );
  }

  const rows: LedgerRow[] = [
    ...(ledger.page.page === 1
      ? [{ kind: 'opening', balance: ledger.openingBalance } as const]
      : []),
    ...ledger.lines.map((line) => ({ kind: 'line', line }) as const),
  ];

  const columns: TableColumn<LedgerRow>[] = [
    {
      key: 'date',
      header: t('parties.ledger.date'),
      render: (row) => (
        <span className="num">
          {format.date(row.kind === 'line' ? row.line.date : ledger.period.dateFrom)}
        </span>
      ),
    },
    {
      key: 'journal',
      header: t('parties.ledger.journal'),
      render: (row) => (row.kind === 'line' ? <SafeText text={row.line.journalCode} /> : ''),
    },
    {
      key: 'entry',
      header: t('parties.ledger.entry'),
      render: (row) =>
        row.kind === 'line' ? (
          <>
            <Link className="num" to={entryPath(row.line.entryId)}>
              <SafeText text={row.line.entryNumber} />
            </Link>
            {row.line.reversalOfNumber && (
              <span className={styles.secondary}>
                {t(
                  // Storno: la línea de la corrección lleva el importe en negativo (0021).
                  isNegativeDecimal(row.line.debit) || isNegativeDecimal(row.line.credit)
                    ? 'entries.stornoOf'
                    : 'parties.ledger.reversalOf',
                  { number: row.line.reversalOfNumber },
                )}
              </span>
            )}
          </>
        ) : (
          ''
        ),
    },
    {
      key: 'reference',
      header: t('parties.ledger.reference'),
      render: (row) => (row.kind === 'line' ? <SafeText text={row.line.documentReference} /> : ''),
    },
    {
      key: 'concept',
      header: t('parties.ledger.concept'),
      render: (row) =>
        row.kind === 'line' ? (
          <SafeText text={row.line.description || row.line.entryDescription} />
        ) : (
          <span className={styles.strong}>{t('parties.ledger.opening')}</span>
        ),
    },
    {
      key: 'account',
      header: t('parties.ledger.account'),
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
      key: 'debit',
      header: t('parties.ledger.debit'),
      numeric: true,
      render: (row) => (row.kind === 'line' ? movement(row.line.debit) : ''),
    },
    {
      key: 'credit',
      header: t('parties.ledger.credit'),
      numeric: true,
      render: (row) => (row.kind === 'line' ? movement(row.line.credit) : ''),
    },
    {
      key: 'balance',
      header: t('parties.ledger.balance'),
      numeric: true,
      render: (row) => amount(row.kind === 'line' ? row.line.balance : row.balance),
    },
  ];

  return (
    <>
      <Table
        caption={
          account
            ? t('reports.ledgerCaption', { name, ...range })
            : t('parties.ledger.caption', { name, ...range })
        }
        hideCaption={account}
        columns={columns}
        rows={rows}
        rowKey={(row) =>
          row.kind === 'line' ? `${row.line.entryId}-${String(row.line.lineNo)}` : 'opening'
        }
        totals={{
          label: t('parties.ledger.totals'),
          values: {
            debit: amount(ledger.totals.debit),
            credit: amount(ledger.totals.credit),
            balance: amount(ledger.closingBalance),
          },
        }}
      />
      <p className={styles.note}>{t('parties.ledger.note', { currency: ledger.currency })}</p>
    </>
  );
}
