import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { Account } from '../api/contract';
import {
  DESCRIPTION_MAX_LENGTH,
  type EntryLineField,
  MAX_ENTRY_LINES,
  MIN_ENTRY_LINES,
} from '../api/entryContract';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Kbd } from '../components/Kbd';
import { Table, type TableColumn } from '../components/Table';
import { useFormat } from '../format/useFormat';
import { htmlMaxLength } from '../format/unicodeText';
import { AccountPicker } from './AccountPicker';
import { AmountField } from './AmountField';
import {
  absoluteDifference,
  accountLabel,
  type EntryLineValues,
  type EntryTotals,
} from './entryForm';
import { partyLabel } from './entryLabels';
import { PartyPicker } from './PartyPicker';
import styles from './Entries.module.css';

export interface EntryLinesEditorProps {
  companyId: string;
  currency: string;
  decimals: number;
  lines: readonly EntryLineValues[];
  onChange: (lines: EntryLineValues[]) => void;
  onAddLine: () => void;
  accounts: readonly Account[];
  accountsById: ReadonlyMap<string, Account>;
  accountsLoading: boolean;
  accountsFailed: boolean;
  errors: Record<number, Partial<Record<EntryLineField, string>>>;
  totals: EntryTotals;
}

interface Row {
  line: EntryLineValues;
  index: number;
}

/**
 * Líneas del asiento en una tabla de libro (Cuenta, Tercero, Debe, Haber), con los
 * totales en vivo y el cuadre escrito: «Debe y Haber cuadran» o el descuadre exacto.
 */
export function EntryLinesEditor({
  companyId,
  currency,
  decimals,
  lines,
  onChange,
  onAddLine,
  accounts,
  accountsById,
  accountsLoading,
  accountsFailed,
  errors,
  totals,
}: EntryLinesEditorProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const titleId = useId();
  const amount = (value: string) => format.amount(value, { currency });

  const update = (index: number, change: Partial<EntryLineValues>) => {
    onChange(lines.map((line, i) => (i === index ? { ...line, ...change } : line)));
  };

  const amountField = (row: Row, side: 'debit' | 'credit') => (
    <AmountField
      label={t(side === 'debit' ? 'entries.form.debitOf' : 'entries.form.creditOf', {
        number: row.index + 1,
      })}
      value={row.line[side]}
      locale={format.locale}
      decimals={decimals}
      currency={currency}
      // El error de importe va una sola vez, bajo el Debe; el Haber solo se marca.
      error={side === 'debit' ? errors[row.index]?.amount : undefined}
      invalid={errors[row.index]?.amount !== undefined}
      onChange={(stored) => update(row.index, { [side]: stored })}
    />
  );

  const columns: TableColumn<Row>[] = [
    {
      key: 'lineNo',
      header: t('entries.lines.lineNo'),
      render: (row) => (
        <>
          <span className={styles.lineNo}>{String(row.index + 1)}</span>
          {errors[row.index]?.line && (
            <span className={styles.lineError}>{errors[row.index]?.line}</span>
          )}
        </>
      ),
    },
    {
      key: 'account',
      header: t('entries.form.account'),
      render: (row) => (
        <div className={styles.accountCell} data-line-key={row.line.key}>
          <AccountPicker
            lineNumber={row.index + 1}
            accounts={accounts}
            loading={accountsLoading}
            failed={accountsFailed}
            text={row.line.accountText}
            error={errors[row.index]?.account}
            onType={(text) =>
              update(row.index, {
                accountText: text,
                accountId: '',
                partyId: '',
                partyText: '',
              })
            }
            onChoose={(account) => {
              const keepParty =
                account.requiresParty &&
                accountsById.get(row.line.accountId)?.requiresParty === true;
              update(row.index, {
                accountId: account.id,
                accountText: accountLabel(account),
                ...(keepParty ? {} : { partyId: '', partyText: '' }),
              });
            }}
          />
        </div>
      ),
    },
    {
      key: 'party',
      header: t('entries.form.party'),
      render: (row) => {
        const account = accountsById.get(row.line.accountId);
        if (!account?.requiresParty) {
          return <span className={styles.partyNotNeeded}>{t('entries.form.partyNotNeeded')}</span>;
        }
        return (
          <div className={styles.partyCell}>
            <PartyPicker
              companyId={companyId}
              lineNumber={row.index + 1}
              text={row.line.partyText}
              error={errors[row.index]?.party}
              onType={(text) => update(row.index, { partyText: text, partyId: '' })}
              onChoose={(party) =>
                update(row.index, { partyId: party.id, partyText: partyLabel(party) })
              }
            />
          </div>
        );
      },
    },
    {
      key: 'description',
      header: t('entries.form.description'),
      render: (row) => (
        <div className={styles.descriptionCell}>
          <Field
            label={t('entries.form.descriptionOf', { number: row.index + 1 })}
            hideLabel
            maxLength={htmlMaxLength(DESCRIPTION_MAX_LENGTH)}
            value={row.line.description}
            error={errors[row.index]?.description}
            onChange={(event) => update(row.index, { description: event.target.value })}
          />
        </div>
      ),
    },
    {
      key: 'debit',
      header: t('entries.form.debit'),
      numeric: true,
      render: (row) => <div className={styles.amountCell}>{amountField(row, 'debit')}</div>,
    },
    {
      key: 'credit',
      header: t('entries.form.credit'),
      numeric: true,
      render: (row) => <div className={styles.amountCell}>{amountField(row, 'credit')}</div>,
    },
    {
      key: 'remove',
      header: '',
      render: (row) => (
        <Button
          aria-label={t('entries.form.removeLabel', { number: row.index + 1 })}
          disabled={lines.length <= MIN_ENTRY_LINES}
          onClick={() => onChange(lines.filter((_, i) => i !== row.index))}
        >
          {t('entries.form.remove')}
        </Button>
      ),
    },
  ];

  const rows = lines.map((line, index) => ({ line, index }));
  return (
    <section className={styles.lines} aria-labelledby={titleId}>
      <h2 id={titleId}>{t('entries.form.linesTitle')}</h2>
      <Table
        caption={t('entries.form.linesCaption')}
        hideCaption
        columns={columns}
        rows={rows}
        rowKey={(row) => row.line.key}
        totals={{
          label: t('entries.form.totals'),
          values: { debit: amount(totals.debit), credit: amount(totals.credit) },
        }}
      />
      <p
        role="status"
        className={
          totals.empty ? styles.status : totals.balanced ? styles.balanced : styles.unbalanced
        }
      >
        {totals.empty
          ? t('entries.form.noAmounts')
          : totals.balanced
            ? t('entries.form.balanced')
            : t('entries.form.unbalanced', {
                amount: amount(absoluteDifference(totals)),
                currency,
                debit: amount(totals.debit),
                credit: amount(totals.credit),
              })}
      </p>
      <div className={styles.lineActions}>
        <Button onClick={onAddLine} disabled={lines.length >= MAX_ENTRY_LINES}>
          {t('entries.form.addLine')}
        </Button>
        <ul className={styles.shortcuts} aria-label={t('entries.form.shortcuts')}>
          <li>
            <Kbd keys={[t('keys.enter')]} /> {t('entries.form.shortcutNext')}
          </li>
          <li>
            <Kbd keys={[t('keys.ctrl'), t('keys.enter')]} /> {t('entries.form.shortcutAddLine')}
          </li>
          <li>
            <Kbd keys={[t('keys.ctrl'), t('keys.s')]} /> {t('entries.form.shortcutPost')}
          </li>
        </ul>
      </div>
    </section>
  );
}
