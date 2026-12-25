import { useTranslation } from 'react-i18next';
import type { EntryDetail, EntryLine } from '../api/entryContract';
import { SafeText } from '../components/SafeText';
import { Table, type TableColumn } from '../components/Table';
import { Notice } from '../components/Notice';
import { absDecimal, compareDecimals, subtractDecimals, sumDecimals } from '../format/decimalMath';
import { isZeroAmount } from '../format/decimalText';
import { useFormat } from '../format/useFormat';
import styles from './Entries.module.css';

/**
 * Líneas de un asiento con sus totales. El detalle del servidor no trae totales: se
 * suman las líneas con aritmética decimal exacta (`decimalMath`, sin `number`).
 * Las líneas en moneda extranjera muestran su moneda, su importe y el tipo tal como se
 * registraron, sin ninguna regla sobre ellos (coherencia y redondeo POR VERIFICAR).
 */
export function EntryLinesTable({ entry, currency }: { entry: EntryDetail; currency: string }) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency });
  /** Debe y Haber a cero se dejan en blanco, como en el libro de papel. */
  const movement = (value: string) => (isZeroAmount(value) ? '' : amount(value));
  const hasForeign = entry.lines.some((line) => line.foreign !== null);
  const totalDebit = sumDecimals(entry.lines.map((line) => line.debit));
  const totalCredit = sumDecimals(entry.lines.map((line) => line.credit));

  const columns: TableColumn<EntryLine>[] = [
    {
      key: 'lineNo',
      header: t('entries.lines.lineNo'),
      numeric: true,
      render: (line) =>
        line.originalLineNo ? (
          <>
            {line.lineNo}
            <small className={styles.secondary}>
              {t('storno.source', { n: line.originalLineNo })}
            </small>
          </>
        ) : (
          String(line.lineNo)
        ),
    },
    {
      key: 'account',
      header: t('entries.lines.account'),
      render: (line) => (
        <>
          <span className={`${styles.strong} num`}>{line.accountCode}</span>
          <span className={styles.secondary}>
            <SafeText text={line.accountName} />
          </span>
        </>
      ),
    },
    {
      key: 'party',
      header: t('entries.lines.party'),
      render: (line) =>
        line.party ? (
          <>
            {line.party.code && (
              <span className={`${styles.strong} num`}>
                <SafeText text={line.party.code} />
              </span>
            )}
            <span className={line.party.code ? styles.secondary : undefined}>
              <SafeText text={line.party.name} />
            </span>
          </>
        ) : (
          ''
        ),
    },
    {
      key: 'description',
      header: t('entries.lines.description'),
      render: (line) => <SafeText text={line.description} />,
    },
    {
      key: 'debit',
      header: t('entries.lines.debit'),
      numeric: true,
      render: (line) => movement(line.debit),
    },
    {
      key: 'credit',
      header: t('entries.lines.credit'),
      numeric: true,
      render: (line) => movement(line.credit),
    },
  ];
  if (entry.hasPartials)
    columns.push({
      key: 'remaining',
      header: t('storno.available'),
      numeric: true,
      render: (line) => (line.remaining === undefined ? '' : amount(line.remaining)),
    });
  if (hasForeign) {
    columns.push({
      key: 'foreign',
      header: t('entries.lines.foreign'),
      numeric: true,
      render: (line) =>
        line.foreign
          ? t('entries.lines.foreignValue', {
              amount: format.amount(line.foreign.amount, { currency: line.foreign.currency }),
              currency: line.foreign.currency,
              rate: format.amount(line.foreign.exchangeRate),
            })
          : '',
    });
  }

  const balanced = compareDecimals(totalDebit, totalCredit) === 0;
  return (
    <>
      <Table
        caption={t('entries.lines.caption', { number: entry.number })}
        columns={columns}
        rows={entry.lines}
        rowKey={(line) => String(line.lineNo)}
        totals={{
          label: t('entries.lines.totals'),
          values: { debit: amount(totalDebit), credit: amount(totalCredit) },
        }}
      />
      {balanced ? (
        <p className={styles.balanced}>{t('entries.lines.balanced')}</p>
      ) : (
        // El servidor no debería devolver nunca un asiento descuadrado; si pasa, se dice.
        <Notice variant="warning">
          {t('entries.lines.unbalanced', {
            difference: amount(absDecimal(subtractDecimals(totalDebit, totalCredit))),
            currency,
          })}
        </Notice>
      )}
      <p className={styles.note}>
        {t('entries.lines.amountsIn', { currency })}{' '}
        {hasForeign && t('entries.lines.foreignNote', { base: currency })}
      </p>
    </>
  );
}
