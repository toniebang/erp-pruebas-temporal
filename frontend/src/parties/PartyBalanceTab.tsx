import { useTranslation } from 'react-i18next';
import type { BalanceAmounts, Party, PartyBalanceAccount, ReportPeriod } from '../api/contract';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { Table, type TableColumn } from '../components/Table';
import { usePartyBalance } from '../data/partyQueries';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';
import styles from './Parties.module.css';

export interface PartyBalanceTabProps {
  companyId: string;
  party: Party;
  period: ReportPeriod;
}

const AMOUNT_COLUMNS: readonly (keyof BalanceAmounts)[] = [
  'openingDebit',
  'openingCredit',
  'periodDebit',
  'periodCredit',
  'closingDebit',
  'closingCredit',
];

/**
 * Saldo del tercero por cuenta (balance auxiliar, Balance des tiers): saldo inicial y
 * final netos por cuenta en su columna deudora o acreedora, movimientos del periodo en
 * bruto, y el total del tercero calculado por el servidor (sin compensar cuentas, D-063).
 */
export function PartyBalanceTab({ companyId, party, period }: PartyBalanceTabProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const query = usePartyBalance(companyId, party, period);
  return (
    <QueryBoundary
      query={query}
      loadingText={t('parties.balance.loading')}
      errorTitle={t('parties.balance.loadError')}
    >
      {(result) => {
        if (result.status === 'tooMany') {
          return <Notice variant="warning">{t('parties.balance.tooMany')}</Notice>;
        }
        if (result.status === 'unstable') {
          return (
            <Notice variant="warning">
              {t('parties.balance.unstable')}{' '}
              <Button onClick={() => void query.refetch()} disabled={query.isFetching}>
                {t('errors.retry')}
              </Button>
            </Notice>
          );
        }
        const range = {
          from: format.date(result.period.dateFrom),
          to: format.date(result.period.dateTo),
        };
        if (result.status === 'none') {
          return <Notice>{t('parties.balance.empty', range)}</Notice>;
        }
        const amount = (value: string) =>
          isZeroAmount(value) ? '' : format.amount(value, { currency: result.currency });
        const columns: TableColumn<PartyBalanceAccount>[] = [
          {
            key: 'account',
            header: t('parties.balance.account'),
            render: (row) => (
              <>
                <span className={`${styles.strong} num`}>{row.code}</span>
                <span className={styles.secondary}>{row.name}</span>
              </>
            ),
          },
          ...AMOUNT_COLUMNS.map((column) => ({
            key: column,
            header: t(`parties.balance.${column}`),
            numeric: true,
            render: (row: PartyBalanceAccount) => amount(row.amounts[column]),
          })),
        ];
        const totals = Object.fromEntries(
          AMOUNT_COLUMNS.map((column) => [
            column,
            format.amount(result.row.totals[column], { currency: result.currency }),
          ]),
        );
        return (
          <>
            <Table
              caption={t('parties.balance.caption', { name: party.name, ...range })}
              columns={columns}
              rows={result.row.accounts}
              rowKey={(row) => row.accountId}
              totals={{ label: t('parties.balance.totals'), values: totals }}
            />
            <p className={styles.note}>
              {t('parties.balance.note', { currency: result.currency })}
            </p>
          </>
        );
      }}
    </QueryBoundary>
  );
}
