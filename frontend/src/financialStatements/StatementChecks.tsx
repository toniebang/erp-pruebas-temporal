import { Fragment } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import {
  type FinancialStatements,
  type StatementEntry,
  type UnassignedAccount,
  lineByRef,
} from '../api/financialStatements';
import { Notice } from '../components/Notice';
import { isZeroAmount } from '../format/decimalText';
import { stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { ledgerPath } from './links';
import styles from './FinancialStatements.module.css';

/**
 * Avisos sobre las cifras: qué se ha quedado fuera o conviene revisar, y cómo. Los que solo
 * tocan un estado salen solo en su pestaña.
 */
export function StatementChecks({
  report,
  tab,
}: {
  report: FinancialStatements;
  tab: 'balance' | 'income' | 'cash' | 'notes';
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) =>
    format.amount(value, { currency: report.currency, withCurrencyCode: true });
  const { checks, unassigned, sharedAccounts, mixedEntries, closingEntries, cashEntries } = report;
  const balance = tab === 'balance';
  const line = (statement: 'assets' | 'liabilities', ref: string) =>
    lineByRef(report[statement], ref).label;
  const describe = (account: UnassignedAccount) => {
    const reason = t(
      account.reason === 'no_line' ? 'statements.checks.noLine' : 'statements.checks.wrongSide',
    );
    // Si este ejercicio ya está arreglado, solo queda en la columna del anterior.
    return isZeroAmount(account.balance)
      ? t('statements.checks.previousOnly', { amount: amount(account.previous ?? '0'), reason })
      : `${amount(account.balance)} (${reason})`;
  };
  return (
    <>
      {unassigned.length > 0 && (
        <Notice variant="warning">
          <div>
            <p>{t('statements.checks.unassigned')}</p>
            <ul className={styles.unassigned}>
              {unassigned.map((account) => (
                <li key={account.id + account.reason}>
                  <Link to={ledgerPath(account.code, report.period)}>
                    <span className="num">{account.code}</span>{' '}
                    <bdi>{stripControlChars(account.name)}</bdi>
                  </Link>
                  : {describe(account)}
                </li>
              ))}
            </ul>
          </div>
        </Notice>
      )}
      {mixedEntries.length > 0 && (
        <Notice variant="warning">
          <p>
            {t('statements.checks.mixed')} <EntryLinks entries={mixedEntries} />
          </p>
        </Notice>
      )}
      {tab === 'income' && closingEntries.length > 0 && (
        <Notice>
          <p>
            {t('statements.checks.closing')} <EntryLinks entries={closingEntries} />
          </p>
        </Notice>
      )}
      {tab === 'cash' && !isZeroAmount(checks.cashDifference) && (
        <Notice variant="warning">
          {t('statements.checks.cashDifference', { amount: amount(checks.cashDifference) })}
        </Notice>
      )}
      {tab === 'cash' && cashEntries.length > 0 && (
        <Notice variant="warning">
          <p>
            {t('statements.checks.cash')} <EntryLinks entries={cashEntries} />
          </p>
        </Notice>
      )}
      {balance && !isZeroAmount(checks.pendingResult) && (
        <Notice>
          {t('statements.checks.pending', {
            line: line('liabilities', 'CH'),
            amount: amount(checks.pendingResult),
          })}
        </Notice>
      )}
      {balance && !isZeroAmount(checks.customersInCredit) && (
        <Notice>
          {t('statements.checks.customers', {
            line: line('assets', 'BI'),
            amount: amount(checks.customersInCredit),
          })}
        </Notice>
      )}
      {balance && !isZeroAmount(checks.suppliersInDebit) && (
        <Notice>
          {t('statements.checks.suppliers', {
            line: line('liabilities', 'DJ'),
            amount: amount(checks.suppliersInDebit),
          })}
        </Notice>
      )}
      {balance && sharedAccounts.length > 0 && (
        <Notice>{t('statements.checks.shared', { codes: sharedAccounts.join(', ') })}</Notice>
      )}
    </>
  );
}

function EntryLinks({ entries }: { entries: readonly StatementEntry[] }) {
  return entries.map((entry, index) => (
    <Fragment key={entry.id}>
      {index > 0 && ', '}
      <Link to={`/entries/${entry.id}`}>{stripControlChars(entry.number)}</Link>
    </Fragment>
  ));
}
