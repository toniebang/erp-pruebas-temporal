import ui from './Payroll.module.css';
import { Status, Progress } from './PayrollUI';
import { useSearchParams } from 'react-router';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { type Advance, type Action, advances, history, saveAdvance, states } from '../api/advances';
import { LIST_PAGE_SIZE } from '../api/contract';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { ClearFiltersButton } from '../components/ClearFiltersButton';
import { DateField } from '../components/DateField';
import { DatePair } from '../components/DatePair';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { Table, type TableColumn } from '../components/Table';

import { useDebouncedValue } from '../components/useDebouncedValue';
import { compareDecimals, subtractDecimals, sumDecimals } from '../format/decimalMath';
import { isValidIsoDate } from '../format/today';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { newIdempotencyKey } from '../parties/partyForm';
import { EmployeePicker } from './EmployeePicker';
import styles from './Employees.module.css';

const initial = { search: '', since: '', until: '', status: '' };
export function AdvancesPage() {
  const company = useCompany();
  const [params, setParams] = useSearchParams();
  const loan = params.get('view') === 'loans';
  return (
    <Register
      key={company.id + String(loan)}
      company={company.id}
      loan={loan}
      toggle={() => setParams(loan ? {} : { view: 'loans' })}
    />
  );
}
function Register({
  company,
  loan,
  toggle,
}: {
  company: string;
  loan: boolean;
  toggle: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const fmt = useFormat();
  const [selected, select] = useState<Advance | null | undefined>();
  const [saved, setSaved] = useState(false);
  const [page, setPage] = useState(1);
  const [filters, set] = useState(initial);
  const filter = (key: keyof typeof initial, value: string) => {
    set({ ...filters, [key]: value });
    setPage(1);
    setSaved(false);
  };
  const search = useDebouncedValue(filters.search.trim(), 300);
  const params = new URLSearchParams({ page: String(page) });
  for (const [key, value] of Object.entries({ ...filters, search }))
    if (value) params.set(key, value);
  const qs = params.toString();
  const invalid =
    [filters.since, filters.until].some((d) => d !== '' && !isValidIsoDate(d)) ||
    (!!filters.until && filters.since > filters.until);
  const query = useQuery({
    queryKey: ['payroll', company, 'advances', loan, qs],
    queryFn: ({ signal }) => advances(client, qs, signal, loan),
    enabled: !invalid,
    gcTime: 0,
  });
  const open = (row: Advance | null) => {
    setSaved(false);
    select(row);
  };
  const columns: TableColumn<Advance>[] = [
    {
      key: 'name',
      header: t('incidents.employee'),
      render: (r) => (
        <div className={styles.contract}>
          <button type="button" className={styles.name} onClick={() => open(r)}>
            {r.name}
          </button>
          <small>
            {r.code} · #{r.id}
          </small>
        </div>
      ),
    },
    { key: 'date', header: t('advances.date'), render: (r) => fmt.date(r.date) },
    ...(['amount', 'repaid', 'remaining'] as const).map((key) => ({
      key,
      header: t(`advances.${key}`) + ' (XAF)',
      numeric: true,
      render: (r: Advance) =>
        key === 'remaining' ? (
          <strong>{fmt.amount(r.remaining)}</strong>
        ) : key === 'repaid' ? (
          <div className={ui.repaid}>
            {fmt.amount(r.paid)}
            {r.status !== 'cancelled' && (
              <Progress value={r.paid} total={r.amount} label={t('advances.repaid')} />
            )}
          </div>
        ) : (
          fmt.amount(r.amount)
        ),
    })),
    {
      key: 'status',
      header: t('incidents.status'),
      render: (r) => (
        <Status
          state={r.status === 'open' && r.paid !== '0' ? 'partial' : r.status}
          label={
            r.status === 'open' && r.paid !== '0'
              ? t('salaryPayments.partial')
              : t(`advances.${r.status}`)
          }
        />
      ),
    },
  ];
  if (loan)
    columns.splice(3, 0, {
      key: 'installment',
      header: t('loans.installment'),
      numeric: true,
      render: (r) => fmt.amount(r.installment ?? '0'),
    });
  return (
    <section className={[styles.page, ui.page].join(' ')}>
      <ListHeader title={t('nav.advances')} intro={t(loan ? 'loans.intro' : 'advances.intro')} />
      <div className={ui.tabs}>
        <button
          type="button"
          aria-pressed={!loan}
          onClick={() => {
            if (loan) toggle();
          }}
        >
          <Icon name="advances" size={17} />
          {t('loans.advances')}
        </button>
        <button
          type="button"
          aria-pressed={loan}
          onClick={() => {
            if (!loan) toggle();
          }}
        >
          <Icon name="journal" size={17} />
          {t('loans.title')}
        </button>
      </div>
      {saved && <Notice variant="success">{t('advances.saved')}</Notice>}
      <ListBar
        search={
          <ListSearch
            label={t('incidents.search')}
            value={filters.search}
            maxLength={100}
            onChange={(e) => filter('search', e.target.value)}
          />
        }

        actions={
          <AddButton label={t(loan ? 'loans.add' : 'advances.add')} onClick={() => open(null)} />
        }
      >
        <SelectField
          label={t('incidents.status')}
          options={[
            { value: '', label: t('incidents.allStatuses') },
            ...states.map((value) => ({ value, label: t(`advances.${value}`) })),
          ]}
          value={filters.status}
          onChange={(e) => filter('status', e.target.value)}
        />
        <DatePair>
          <DateField
            label={t('incidents.since')}
            value={filters.since}
            onChange={(d) => filter('since', d)}
          />
          <DateField
            label={t('incidents.until')}
            min={isValidIsoDate(filters.since) ? filters.since : undefined}
            value={filters.until}
            onChange={(d) => filter('until', d)}
          />
        </DatePair>
        <ClearFiltersButton
          label={t('payroll.clearFilters')}
          disabled={!Object.values(filters).some(Boolean)}
          onClick={() => {
            set(initial);
            setPage(1);
          }}
        />
      </ListBar>
      {!invalid && (
        <QueryBoundary
          query={query}
          loadingText={t(loan ? 'loans.loading' : 'advances.loading')}
          errorTitle={t(loan ? 'loans.error' : 'advances.error')}
        >
          {(data) => (
            <>
              {data.count ? (
                <Table
                  className={ui.table}
                  hideCaption
                  columns={columns}
                  rows={data.results}
                  caption={t(loan ? 'loans.title' : 'loans.advances')}
                  rowKey={(r) => r.id}
                />
              ) : (
                <Notice>{t(loan ? 'loans.empty' : 'advances.empty')}</Notice>
              )}
              <Pager
                label={t(loan ? 'loans.title' : 'loans.advances')}
                page={page}
                pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
                busy={query.isFetching}
                onPage={setPage}
              />
            </>
          )}
        </QueryBoundary>
      )}
      {selected !== undefined && (
        <AdvanceDialog
          loan={loan}
          company={company}
          row={selected}
          close={() => select(undefined)}
          saved={() => {
            if (!selected) set(initial);
            setPage(1);
            select(undefined);
            setSaved(true);
          }}
        />
      )}
    </section>
  );
}

const icons = { repay: 'advances', correct: 'edit', cancel: 'cancelEvent' } as const;
function AdvanceDialog({
  company,
  loan,
  row,
  close,
  saved,
}: {
  company: string;
  row: Advance | null;
  loan: boolean;
  close: () => void;
  saved: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const cache = useQueryClient();
  const today = useBusinessToday();
  const fmt = useFormat();
  const money = (v: string) => fmt.amount(v, { currency: 'XAF', withCurrencyCode: true });
  const [employee, choose] = useState('');
  const [page, setPage] = useState(1);
  const [key] = useState(newIdempotencyKey);
  const [operation, setOperation] = useState<Action | null>(null);
  const [date, setDate] = useState(today);
  const [amount, setAmount] = useState('');
  const [first, setFirst] = useState(today);
  const [installment, setInstallment] = useState('');
  const validTerms =
    /^[1-9][0-9]{0,13}$/.test(installment) &&
    /^[1-9][0-9]{0,13}$/.test(amount) &&
    compareDecimals(installment, amount) <= 0;
  const firstMonth = first.slice(0, 7) + '-01';
  const [note, setNote] = useState('');
  const query = useQuery({
    queryKey: ['payroll', company, 'advance', row?.id, page],
    queryFn: ({ signal }) => history(client, row?.id ?? '', page, signal, loan),
    enabled: !!row,
    gcTime: 0,
  });
  const stale = !!row && !!query.data && query.data.advance.version !== row.version;
  const editing = !row || !!operation;
  const cancel = operation === 'cancel';
  const reason = cancel || operation === 'correct';
  const max = row ? (operation === 'correct' ? row.manual : row.remaining) : '99999999999999';
  const validAmount = /^[1-9][0-9]{0,13}$/.test(amount) && compareDecimals(amount, max) <= 0;
  const ready =
    editing &&
    (!loan ||
      !!row ||
      (validTerms && isValidIsoDate(first) && firstMonth >= date.slice(0, 7) + '-01')) &&
    isValidIsoDate(date) &&
    date <= today &&
    (row ? !!query.data && !query.isError && !stale && date >= row.last : !!employee) &&
    (cancel || validAmount) &&
    (!reason || !!note.trim());
  const refresh = () => cache.invalidateQueries({ queryKey: ['payroll', company, 'advances'] });
  const dismiss = () => {
    if (stale) void refresh();
    close();
  };
  const save = useMutation({
    gcTime: 0,
    retry: false,
    mutationFn: () => {
      if (row && operation)
        return saveAdvance(
          client,
          row.id,
          {
            kind: operation,
            date,
            note,
            version: row.version,
            ...(cancel ? {} : { amount }),
          },
          loan,
        );
      if (row) throw new Error('Operación inválida');
      return saveAdvance(
        client,
        undefined,
        {
          employee_id: Number(employee),
          date,
          note,
          amount,
          request_key: key,
          ...(loan ? { installment, first_month: firstMonth } : {}),
        },
        loan,
      );
    },
    onSuccess: async () => {
      await refresh();
      saved();
    },
    onError: () => {
      void refresh();
      if (row) void query.refetch();
    },
  });
  const change = (next: Action | null) => {
    setOperation(next);
    setNote('');
    setAmount('');
    setDate(today);
    save.reset();
  };
  return (
    <Dialog
      icon="advances"
      className={ui.dialog}
      wide
      title={
        row ? row.name + ' · ' + row.code + ' · #' + row.id : t(loan ? 'loans.add' : 'advances.add')
      }
      busy={save.isPending}
      onClose={dismiss}
    >
      <form
        className={styles.form}
        autoComplete="off"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready && !save.isPending) save.mutate();
        }}
      >
        {row ? (
          <>
            <div className={ui.panel}>
              <div className={styles.summary}>
                <span>
                  {fmt.date(row.date)} · {row.author}
                </span>
                <Status state={row.status} label={t(`advances.${row.status}`)} />
              </div>
              <div className={ui.values}>
                {(['amount', 'repaid', 'remaining'] as const).map((k) => (
                  <span key={k}>
                    {t(`advances.${k}`)}
                    <strong>{money(row[k === 'repaid' ? 'paid' : k])}</strong>
                  </span>
                ))}
              </div>
              {row.status !== 'cancelled' && (
                <Progress value={row.paid} total={row.amount} label={t('advances.repaid')} />
              )}
              {row.installment && row.first && (
                <div className={styles.summary}>
                  <span>
                    {t('loans.first')}
                    <strong>{row.first.slice(0, 7)}</strong>
                  </span>
                  <span>
                    {t('loans.installment')}
                    <strong>{money(row.installment)}</strong>
                  </span>
                  <LoanPlan principal={row.remaining} installment={row.installment} />
                </div>
              )}
              {row.note && <span>{row.note}</span>}
            </div>
            {stale && <Notice variant="warning">{t('payroll.stale')}</Notice>}
            <QueryBoundary
              query={query}
              loadingText={t(loan ? 'loans.loading' : 'advances.loading')}
              errorTitle={t(loan ? 'loans.error' : 'advances.error')}
            >
              {(data) =>
                data.count ? (
                  <details className={styles.history}>
                    <summary>{t('payroll.history')}</summary>
                    {data.results.map((m) => (
                      <div key={m.id} className={styles.revision}>
                        <span>
                          {fmt.date(m.date)} · {t(`advances.${m.kind}History`)}{' '}
                          {m.month?.slice(0, 7)} · {m.author}
                        </span>
                        <strong>{money(m.amount)}</strong>
                        {m.note && <span>{m.note}</span>}
                      </div>
                    ))}
                    <Pager
                      label={t('payroll.history')}
                      page={page}
                      pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
                      onPage={setPage}
                    />
                  </details>
                ) : (
                  <></>
                )
              }
            </QueryBoundary>
          </>
        ) : (
          <EmployeePicker
            company={company}
            employee={employee}
            choose={choose}
            disabled={save.isPending}
          />
        )}
        {save.isError && <ApiErrorNotice error={save.error} omitFieldErrors={false} />}
        {editing && (
          <>
            {operation && (
              <strong>
                {t(loan && operation === 'cancel' ? 'loans.cancel' : `advances.${operation}`)}
              </strong>
            )}
            <fieldset className={[styles.grid, ui.loanFields].join(' ')} disabled={save.isPending}>
              <DateField
                label={t(row ? 'advances.movementDate' : 'advances.date')}
                required
                value={date}
                min={row?.last}
                max={today}
                onChange={setDate}
              />
              {!cancel && (
                <Field
                  label={t('incidents.amount')}
                  required
                  inputMode="numeric"
                  maxLength={14}
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  hint={row ? t('advances.maximum', { amount: money(max) }) : undefined}
                />
              )}
              {loan && !row && (
                <>
                  <Field
                    label={t('loans.installment')}
                    required
                    inputMode="numeric"
                    maxLength={14}
                    value={installment}
                    onChange={(e) => setInstallment(e.target.value)}
                    error={!!amount && !!installment && !validTerms ? t('loans.invalid') : null}
                  />
                  <div>
                    <DateField
                      label={t('loans.first')}
                      required
                      value={first}
                      min={isValidIsoDate(date) ? date.slice(0, 7) + '-01' : undefined}
                      onChange={setFirst}
                    />
                    <small>{t('loans.hint')}</small>
                  </div>
                </>
              )}
              <div className={ui.full}>
                <Field
                  label={t(reason ? 'incidents.reason' : 'incidents.note')}
                  required={reason}
                  maxLength={250}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                />
              </div>
            </fieldset>
            {loan && !row && validTerms && (
              <div className={ui.plan}>
                <Icon name="calculate" size={18} />
                <LoanPlan principal={amount} installment={installment} />
              </div>
            )}
            {row && validAmount && !cancel && (
              <Notice>
                {t('advances.after', {
                  amount: money(
                    operation === 'correct'
                      ? sumDecimals([row.remaining, amount])
                      : subtractDecimals(row.remaining, amount),
                  ),
                })}
              </Notice>
            )}
          </>
        )}
        <DialogActions>
          <DialogCancel
            onClick={() => (operation ? change(null) : dismiss())}
            disabled={save.isPending}
          >
            {t(editing ? 'common.cancel' : 'common.close')}
          </DialogCancel>
          {editing ? (
            <Button type="submit" variant="primary" disabled={!ready || save.isPending}>
              <Icon name="save" size={16} />
              {operation
                ? t(`advances.${operation}Confirm`)
                : t(loan ? 'loans.create' : 'advances.create')}
            </Button>
          ) : (
            row.status !== 'cancelled' &&
            (['cancel', 'correct', 'repay'] as const).map((action) => {
              if (
                action === 'cancel'
                  ? row.paid !== '0'
                  : action === 'correct'
                    ? row.manual === '0'
                    : row.remaining === '0'
              )
                return null;
              return (
                <Button
                  key={action}
                  aria-label={t(
                    loan && action === 'cancel' ? 'loans.cancel' : `advances.${action}`,
                  )}
                  title={t(loan && action === 'cancel' ? 'loans.cancel' : `advances.${action}`)}
                  className={action === 'repay' ? undefined : ui.tool}
                  data-tone={action === 'cancel' ? 'danger' : 'primary'}
                  variant={action === 'repay' ? 'primary' : 'secondary'}
                  disabled={!query.data || query.isError || stale}
                  onClick={() => change(action)}
                >
                  <Icon name={icons[action]} size={16} />
                  {action === 'repay' && t('advances.repay')}
                </Button>
              );
            })
          )}
        </DialogActions>
      </form>
    </Dialog>
  );
}

function LoanPlan({ principal, installment }: { principal: string; installment: string }) {
  const { t } = useTranslation();
  const fmt = useFormat();
  if (principal === '0' || !Number(installment)) return null;
  const count = Math.ceil(Number(principal) / Number(installment));
  const last = Number(principal) % Number(installment) || Number(installment);
  return (
    <>
      <span>
        {t('loans.remaining')}
        <strong>{count}</strong>
      </span>
      <span>
        {t('loans.last')}
        <strong>
          {fmt.amount(String(last))} {'XAF'}
        </strong>
      </span>
    </>
  );
}
