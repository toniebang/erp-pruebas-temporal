import ui from './Payroll.module.css';
import { Status, Method } from './PayrollUI';
import type { Payment } from '../api/monthly';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { LIST_PAGE_SIZE } from '../api/contract';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { Table, type TableColumn } from '../components/Table';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { SlipChanges } from './SlipChanges';
import styles from './Employees.module.css';

import { asLanguage } from '../i18n/languages';
import { download, paymentHistory, postPayroll, type Slip } from '../api/monthly';
import { DateField } from '../components/DateField';
import { newIdempotencyKey } from '../parties/partyForm';
import { compareDecimals, subtractDecimals, sumDecimals } from '../format/decimalMath';
import { isValidIsoDate } from '../format/today';

function due(row: Slip) {
  return subtractDecimals(row.net, row.paid);
}
function status(row: Slip): 'paid' | 'pending' | 'zero' | 'partial' {
  if (row.net === '0') return 'zero';
  if (due(row) === '0') return 'paid';
  return row.paid === '0' ? 'pending' : 'partial';
}

type Props = {
  month: string;
  period: string;
  columns: TableColumn<Slip>[];
  rows: Slip[];
  batch: Slip[];
  setBatch: (rows: Slip[]) => void;
};
export function Payments({ month, period, columns, rows, batch, setBatch }: Props) {
  const { t } = useTranslation();
  const admin = useCompany().role === 'admin';
  const fmt = useFormat();
  const [history, show] = useState<Slip>();
  const [pay, open] = useState<Slip[]>();
  const [saved, success] = useState(false);
  const list = columns.filter((c) => c.key !== 'reviewed' && c.key !== 'pdf');
  if (admin)
    list.unshift({
      key: 'select',
      header: '',
      render: (r) => {
        const selected = batch.some((item) => item.id === r.id);
        return (
          due(r) !== '0' && (
            <input
              type="checkbox"
              aria-label={t('salaryPayments.select') + ' ' + r.name}
              checked={selected}
              disabled={
                !selected &&
                (batch.length >= 100 ||
                  (!!batch.length && batch[0]?.inputs.method !== r.inputs.method))
              }
              onChange={() => {
                success(false);
                setBatch(selected ? batch.filter((item) => item.id !== r.id) : [...batch, r]);
              }}
            />
          )
        );
      },
    });
  list.push({
    key: 'payments',
    header: t('salaryPayments.title'),
    render: (r) => (
      <div className={styles.contract}>
        <button
          type="button"
          className={ui.historyLink}
          title={t('salaryPayments.history')}
          onClick={() => show(r)}
        >
          <Status state={status(r)} label={t(`salaryPayments.${status(r)}`)} />
          <Icon name="history" size={14} />
        </button>
        {status(r) === 'partial' && (
          <small>
            {t('salaryPayments.due')} · {fmt.amount(due(r))}
          </small>
        )}
      </div>
    ),
  });
  const pdf = columns.find((c) => c.key === 'pdf');
  list.push({
    key: 'actions',
    header: t('payrollUI.actions'),
    render: (r) => (
      <div className={[ui.tools, ui.tableTools].join(' ')}>
        {pdf?.render(r)}
        {admin && due(r) !== '0' && (
          <button
            type="button"
            className={ui.tool}
            data-tone="ok"
            title={t('salaryPayments.record')}
            aria-label={t('salaryPayments.record') + ' · ' + r.name}
            onClick={() => {
              success(false);
              open([r]);
            }}
          >
            <Icon name="wallet" size={18} />
          </button>
        )}
      </div>
    ),
  });
  return (
    <>
      {admin && (
        <div className={ui.batch}>
          {batch.length ? (
            <>
              <Button
                className={ui.tool}
                onClick={() => setBatch([])}
                aria-label={t('salaryPayments.clear')}
                title={t('salaryPayments.clear')}
              >
                <Icon name="close" size={16} />
              </Button>
              <Method method={batch[0]?.inputs.method ?? ''} />
              <strong>
                {fmt.amount(sumDecimals(batch.map(due)))} {'XAF'}
              </strong>
              <Button variant="primary" onClick={() => open(batch)}>
                <Icon name="advances" size={16} />
                {t('salaryPayments.batch')} ({batch.length})
              </Button>
            </>
          ) : (
            <>
              <Icon name="closing" size={16} />
              <small>{t('salaryPayments.hint')}</small>
            </>
          )}
        </div>
      )}
      {saved && <Notice variant="success">{t('salaryPayments.success')}</Notice>}
      <Table
        className={ui.table}
        hideCaption
        columns={list}
        rows={rows}
        caption={period}
        rowKey={(r) => r.id}
      />
      {history && (
        <History
          row={history}
          close={() => show(undefined)}
          onReversed={() => {
            success(false);
            setBatch([]);
          }}
        />
      )}
      {admin && pay && (
        <PaymentForm
          rows={pay}
          month={month}
          period={period}
          close={() => open(undefined)}
          done={() => {
            setBatch([]);
            open(undefined);
            success(true);
          }}
        />
      )}
    </>
  );
}

function PaymentForm({
  rows,
  month,
  period,
  close,
  done,
}: {
  rows: Slip[];
  month: string;
  period: string;
  close: () => void;
  done: () => void;
}) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const today = useBusinessToday();
  const [date, setDate] = useState(today);
  const [reference, setReference] = useState('');
  const [key] = useState(newIdempotencyKey);
  const [amounts, setAmounts] = useState<Record<string, string>>(() =>
    Object.fromEntries(rows.map((r) => [r.id, due(r)])),
  );
  const [confirm, review] = useState(false);
  const { client } = useServices();
  const company = useCompany();
  const cache = useQueryClient();
  const method = rows[0]?.inputs.method;
  // En un mes aprobado el servidor solo informa de cuentas cambiadas después (D-281).
  const changed = method === 'cash' ? [] : rows.filter((r) => r.changes.length > 0);
  const valid = (r: Slip) =>
    /^[1-9][0-9]{0,19}$/.test(amounts[r.id] ?? '') &&
    compareDecimals(amounts[r.id] ?? '0', due(r)) <= 0;
  const ready =
    rows.every(valid) &&
    isValidIsoDate(date) &&
    date >= month &&
    date <= today &&
    !!reference.trim();
  const queryKey = ['payroll', company.id, 'monthly'];
  const save = useMutation({
    mutationKey: queryKey,
    gcTime: 0,
    retry: false,
    mutationFn: () =>
      postPayroll(client, 'pay', {
        month,
        date,
        reference: reference.trim(),
        method,
        request_key: key,
        lines: rows.map((r) => ({
          id: Number(r.id),
          version: r.paymentVersion,
          amount: amounts[r.id],
        })),
      }),
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey });
      done();
    },
    onError: () => {
      void cache.invalidateQueries({ queryKey });
    },
  });
  return (
    <Dialog
      icon="wallet"
      className={ui.dialog}
      title={t(rows.length > 1 ? 'salaryPayments.batch' : 'salaryPayments.record') + ' · ' + period}
      busy={save.isPending}
      // El paso de confirmación quita los campos: el cuadro no puede compararlos.
      dirty={reference !== '' || rows.some((r) => amounts[r.id] !== due(r))}
      onClose={close}
      wide
    >
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          if (!ready || save.isPending) return;
          if (!confirm) review(true);
          else save.mutate();
        }}
      >
        <div className={ui.paymentTotal}>
          <Method method={method ?? ''} />
          {rows.every(valid) && (
            <span>
              {t('salaryPayments.total')}
              <strong>
                {fmt.amount(sumDecimals(Object.values(amounts)))} {'XAF'}
              </strong>
            </span>
          )}
        </div>
        {confirm ? (
          <>
            <Notice variant="warning">{t('salaryPayments.warning')}</Notice>
            <strong>
              {fmt.date(date)} · {reference}
            </strong>
          </>
        ) : (
          <div className={styles.grid}>
            <DateField
              label={t('salaryPayments.date')}
              min={month}
              max={today}
              value={date}
              onChange={setDate}
            />
            <Field
              required
              maxLength={80}
              label={t(method === 'cash' ? 'salaryPayments.cash' : 'salaryPayments.transfer')}
              value={reference}
              onChange={(e) => setReference(e.target.value)}
            />
          </div>
        )}
        {changed.map((r) => (
          <Notice key={r.id} variant="warning">
            <strong>{t('salaryPayments.accountChanged', { name: r.name })}</strong>
            <SlipChanges changes={r.changes} />
          </Notice>
        ))}
        {rows.map((r) => (
          <div key={r.id} className={ui.recipient}>
            <div>
              <strong>
                {r.name} · {r.code}
              </strong>
              <p>
                {t('salaryPayments.due')} · {fmt.amount(due(r))} {'XAF'}
              </p>
            </div>
            {confirm ? (
              <strong>
                {fmt.amount(amounts[r.id] ?? '0')} {'XAF'}
              </strong>
            ) : (
              <Field
                label={t('salaryPayments.amount') + ' · ' + r.code}
                required
                inputMode="numeric"
                maxLength={20}
                value={amounts[r.id] ?? ''}
                suffix="XAF"
                onChange={(e) => setAmounts({ ...amounts, [r.id]: e.target.value })}
              />
            )}
          </div>
        ))}
        {!confirm && <small>{t('salaryPayments.check')}</small>}
        {save.isError && <ApiErrorNotice error={save.error} omitFieldErrors={false} />}
        <DialogActions>
          {confirm ? (
            // Vuelve a los campos, con lo escrito: no se pierde nada.
            <Button
              disabled={save.isPending}
              onClick={() => {
                review(false);
                save.reset();
              }}
            >
              {t('common.cancel')}
            </Button>
          ) : (
            <DialogCancel onClick={close}>{t('common.cancel')}</DialogCancel>
          )}
          <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
            <Icon name="check" size={16} />
            {t(confirm ? 'salaryPayments.confirm' : 'salaryPayments.record')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

function History({
  row,
  close,
  onReversed,
}: {
  row: Slip;
  close: () => void;
  onReversed: () => void;
}) {
  const { t, i18n } = useTranslation();
  const company = useCompany();
  const fmt = useFormat();
  const { client } = useServices();
  const [page, setPage] = useState(1);
  const key = ['payroll', company.id, 'monthly', 'history', row.id, page];
  const cache = useQueryClient();
  const [target, select] = useState<Payment>();
  const [reason, setReason] = useState('');
  const refresh = () => cache.invalidateQueries({ queryKey: ['payroll', company.id, 'monthly'] });
  const reverse = useMutation({
    mutationKey: key,
    retry: false,
    gcTime: 0,
    mutationFn: (id: string) => postPayroll(client, id + '/reverse', { reason: reason.trim() }),
    onSuccess: async () => {
      onReversed();
      await refresh();
      select(undefined);
      setReason('');
    },
    onError: () => {
      void refresh();
    },
  });
  const cancel = () => {
    select(undefined);
    setReason('');
    reverse.reset();
  };
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => paymentHistory(client, row.id, page, signal),
    gcTime: 0,
  });
  const pdf = useMutation({
    mutationKey: key,
    mutationFn: ({ id, month }: { id: string; month: string }) =>
      download(client, id, asLanguage(i18n.language), month, 'voucher'),
    retry: false,
    gcTime: 0,
  });
  return (
    <Dialog
      icon={target ? 'reversal' : 'history'}
      tone={target ? 'warning' : 'primary'}
      className={ui.dialog}
      wide
      title={t(target ? 'salaryPayments.reverse' : 'salaryPayments.history') + ' · ' + row.name}
      busy={reverse.isPending}
      onClose={target ? cancel : close}
    >
      {target && company.role === 'admin' ? (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim() && !reverse.isPending) reverse.mutate(target.id);
          }}
        >
          <div className={ui.panel}>
            <div className={styles.summary}>
              <Method method={target.method} />
              <strong>
                {row.code} · {target.month.slice(0, 7)}
              </strong>
            </div>
            <div className={ui.reverseAmount}>
              <span>
                {fmt.date(target.date)} · {target.reference}
              </span>
              <strong>
                −{fmt.amount(target.amount)} {'XAF'}
              </strong>
            </div>
          </div>
          <Notice variant="warning">{t('salaryPayments.reverseWarning')}</Notice>
          <Field
            required
            label={t('salaryPayments.reason')}
            maxLength={250}
            value={reason}
            disabled={reverse.isPending}
            onChange={(e) => setReason(e.target.value)}
          />
          {reverse.isError && <ApiErrorNotice error={reverse.error} omitFieldErrors={false} />}
          <DialogActions>
            <DialogCancel onClick={cancel} disabled={reverse.isPending}>
              {t('common.cancel')}
            </DialogCancel>
            <Button
              className={ui.destructive}
              type="submit"
              disabled={!reason.trim() || reverse.isPending}
            >
              <Icon name="reversal" size={16} />
              {t('salaryPayments.confirmReverse')}
            </Button>
          </DialogActions>
        </form>
      ) : (
        <>
          {reverse.isSuccess && (
            <Notice variant="success">{t('salaryPayments.reversedSuccess')}</Notice>
          )}
          <div className={ui.historyHeading}>
            <Icon name="history" size={17} />
            {t('salaryPayments.all')} · {row.code}
            <button
              className={ui.tool}
              type="button"
              aria-label={t('common.close')}
              title={t('common.close')}
              onClick={close}
            >
              <Icon name="close" size={18} />
            </button>
          </div>
          {pdf.isError && <ApiErrorNotice error={pdf.error} />}
          <QueryBoundary
            query={query}
            loadingText={t('advances.loading')}
            errorTitle={t('monthlyPayroll.error')}
          >
            {(data) => (
              <>
                {!data.count && <Notice>{t('salaryPayments.empty')}</Notice>}
                {data.results.map((item) => (
                  <div key={item.id} className={ui.movement}>
                    <div className={ui.movementInfo}>
                      <strong>
                        {fmt.date(item.date)}
                        <small>
                          {t('payrollUI.period')} · {item.month.slice(0, 7)}
                        </small>
                      </strong>
                      <p>
                        <Method method={item.method} /> · {item.reference}
                      </p>
                      <small>{item.author}</small>
                      {item.reversal && (
                        <div className={styles.reversal}>
                          <strong>
                            <Icon name="reversal" size={15} /> {t('salaryPayments.reversed')} · −
                            {fmt.amount(item.amount)} {'XAF'}
                          </strong>
                          <small>
                            {t('salaryPayments.reversedBy')} {item.reversal.author} ·{' '}
                            {fmt.dateTime(item.reversal.created)}
                          </small>
                          <span>{item.reversal.reason}</span>
                        </div>
                      )}
                    </div>
                    <strong className={ui.movementAmount}>
                      {fmt.amount(item.amount)} {'XAF'}
                    </strong>
                    <div className={ui.tools}>
                      {company.role === 'admin' && !item.reversal && (
                        <Button
                          className={ui.tool}
                          data-tone="danger"
                          title={t('salaryPayments.reverse')}
                          onClick={() => {
                            reverse.reset();
                            select(item);
                          }}
                          aria-label={t('salaryPayments.reverse') + ' · ' + item.reference}
                        >
                          <Icon name="reversal" size={16} />
                        </Button>
                      )}
                      <Button
                        className={ui.tool}
                        title={t('salaryPayments.pdf')}
                        aria-label={t('salaryPayments.pdf') + ' · ' + item.reference}
                        disabled={pdf.isPending}
                        onClick={() => pdf.mutate(item)}
                      >
                        <Icon name="download" size={16} />
                      </Button>
                    </div>
                  </div>
                ))}
                <Pager
                  label={t('salaryPayments.history')}
                  page={page}
                  pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
                  busy={query.isFetching}
                  onPage={setPage}
                />
              </>
            )}
          </QueryBoundary>
        </>
      )}
    </Dialog>
  );
}
