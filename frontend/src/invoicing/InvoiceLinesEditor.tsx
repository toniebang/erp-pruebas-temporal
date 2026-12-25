import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { Account } from '../api/contract';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Kbd } from '../components/Kbd';
import { Table, type TableColumn } from '../components/Table';
import { AmountField } from '../entries/AmountField';
import { htmlMaxLength } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { InvoiceAccountPicker, type InvoiceFormTexts } from './InvoiceAccountPicker';
import {
  accountText,
  DISCOUNT_DECIMALS,
  type InvoiceLineField,
  type InvoiceLineValues,
  liveLineAmount,
  PRICE_DECIMALS,
  QUANTITY_DECIMALS,
} from './invoiceLineForm';
import styles from '../entries/Entries.module.css';

export interface InvoiceLinesEditorProps {
  /** Textos de compras (cuenta de gasto) o de ventas (cuenta de ingresos). */
  texts: InvoiceFormTexts;
  maxLines: number;
  descriptionMaxLength: number;
  currency: string;
  decimals: number;
  lines: readonly InvoiceLineValues[];
  onChange: (lines: InvoiceLineValues[]) => void;
  onAddLine: () => void;
  accounts: readonly Account[];
  accountsLoading: boolean;
  accountsFailed: boolean;
  defaultAccountCode: string | null;
  errors: Record<number, Partial<Record<InvoiceLineField, string>>>;
  /** Suma en vivo de las líneas que se pueden calcular. */
  linesTotal: string;
}

type Row = { line: InvoiceLineValues; index: number };

/**
 * Líneas del borrador de una factura: cuenta, descripción, cantidad, precio, descuento e
 * importe en vivo, con la suma debajo y los atajos visibles.
 */
export function InvoiceLinesEditor({
  texts,
  maxLines,
  descriptionMaxLength,
  currency,
  decimals,
  lines,
  onChange,
  onAddLine,
  accounts,
  accountsLoading,
  accountsFailed,
  defaultAccountCode,
  errors,
  linesTotal,
}: InvoiceLinesEditorProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const titleId = useId();
  const update = (index: number, partial: Partial<InvoiceLineValues>) =>
    onChange(lines.map((line, i) => (i === index ? { ...line, ...partial } : line)));
  const number = (
    row: Row,
    field: 'quantity' | 'unitPrice' | 'discountPercent',
    max: number,
    label: 'quantityOf' | 'unitPriceOf' | 'discountOf',
  ) => (
    <div className={styles.amountCell}>
      <AmountField
        label={t(`${texts}.${label}`, { number: row.index + 1 })}
        value={row.line[field]}
        locale={format.locale}
        decimals={max}
        currency=""
        error={errors[row.index]?.[field]}
        invalid={errors[row.index]?.[field] !== undefined}
        onChange={(stored) => update(row.index, { [field]: stored })}
      />
    </div>
  );

  const columns: TableColumn<Row>[] = [
    {
      key: 'no',
      header: t(`${texts}.lineNo`),
      render: (row) => (
        <>
          <span className={styles.lineNo}>{String(row.index + 1)}</span>
          <span className={styles.lineError}>{errors[row.index]?.line}</span>
        </>
      ),
    },
    {
      key: 'account',
      header: t(`${texts}.account`),
      render: (row) => (
        <div className={styles.accountCell} data-line-key={row.line.key}>
          <InvoiceAccountPicker
            texts={texts}
            lineNumber={row.index + 1}
            accounts={accounts}
            loading={accountsLoading}
            failed={accountsFailed}
            text={row.line.accountText}
            defaultCode={defaultAccountCode}
            error={errors[row.index]?.account}
            onType={(text) => update(row.index, { accountText: text, accountId: '' })}
            onChoose={(account) =>
              update(row.index, { accountId: account.id, accountText: accountText(account) })
            }
          />
        </div>
      ),
    },
    {
      key: 'description',
      header: t(`${texts}.description`),
      render: (row) => (
        <div className={styles.descriptionCell}>
          <Field
            label={t(`${texts}.descriptionOf`, { number: row.index + 1 })}
            hideLabel
            maxLength={htmlMaxLength(descriptionMaxLength)}
            value={row.line.description}
            error={errors[row.index]?.description}
            aria-invalid={errors[row.index]?.description !== undefined || undefined}
            onChange={(event) => update(row.index, { description: event.target.value })}
          />
        </div>
      ),
    },
    {
      key: 'quantity',
      header: t(`${texts}.quantity`),
      numeric: true,
      render: (row) => number(row, 'quantity', QUANTITY_DECIMALS, 'quantityOf'),
    },
    {
      key: 'unitPrice',
      header: t(`${texts}.unitPrice`),
      numeric: true,
      render: (row) => number(row, 'unitPrice', PRICE_DECIMALS, 'unitPriceOf'),
    },
    {
      key: 'discountPercent',
      header: t(`${texts}.discount`),
      numeric: true,
      render: (row) => number(row, 'discountPercent', DISCOUNT_DECIMALS, 'discountOf'),
    },
    {
      key: 'amount',
      header: t(`${texts}.amount`),
      numeric: true,
      render: (row) => {
        const amount = liveLineAmount(row.line, format.locale, decimals);
        return amount === null ? '' : format.amount(amount, { currency });
      },
    },
    {
      key: 'remove',
      header: '',
      render: (row) => (
        <Button
          aria-label={t(`${texts}.removeLabel`, { number: row.index + 1 })}
          disabled={lines.length <= 1}
          onClick={() => onChange(lines.filter((_, i) => i !== row.index))}
        >
          {t(`${texts}.remove`)}
        </Button>
      ),
    },
  ];

  return (
    <section className={styles.lines} aria-labelledby={titleId}>
      <h2 id={titleId}>{t(`${texts}.linesTitle`)}</h2>
      <Table
        caption={t(`${texts}.linesTitle`)}
        hideCaption
        columns={columns}
        rows={lines.map((line, index) => ({ line, index }))}
        rowKey={(row) => row.line.key}
        totals={{
          label: t(`${texts}.linesTotal`),
          values: { amount: format.amount(linesTotal, { currency }) },
        }}
      />
      <p className={styles.note}>{t(`${texts}.linesTotalNote`)}</p>
      <div className={styles.lineActions}>
        <Button onClick={onAddLine} disabled={lines.length >= maxLines}>
          {t(`${texts}.addLine`)}
        </Button>
        <ul className={styles.shortcuts} aria-label={t(`${texts}.shortcuts`)}>
          <li>
            <Kbd keys={[t('keys.enter')]} /> {t(`${texts}.shortcutNext`)}
          </li>
          <li>
            <Kbd keys={[t('keys.ctrl'), t('keys.enter')]} /> {t(`${texts}.shortcutAddLine`)}
          </li>
          <li>
            <Kbd keys={[t('keys.ctrl'), t('keys.s')]} /> {t(`${texts}.shortcutSave`)}
          </li>
        </ul>
      </div>
    </section>
  );
}
