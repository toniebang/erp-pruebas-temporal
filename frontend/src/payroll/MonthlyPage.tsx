import ui from './Payroll.module.css';
import { Status, Method, Progress } from './PayrollUI';
import { Payments } from './Payments';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { LIST_PAGE_SIZE } from '../api/contract';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { Table, type TableColumn } from '../components/Table';
import { subtractDecimals } from '../format/decimalMath';
import { queryKeys } from '../data/queryKeys';
import { isValidIsoDate } from '../format/today';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import styles from './Employees.module.css';

import { asLanguage } from '../i18n/languages';
import { download, members, monthly, postPayroll, reviewBody, type Slip } from '../api/monthly';
import { Review } from './MonthlyReview';
import { PayrollSettingsPanel } from './PayrollSettingsPanel';

export function MonthlyPage() {
  const company = useCompany();
  const today = useBusinessToday();
  // El mes va en la dirección: los avisos abren el suyo.
  const [params, setParams] = useSearchParams();
  const asked = (params.get('month') ?? '') + '-01';
  // Los mismos años que admite el servidor.
  const valid = isValidIsoDate(asked) && asked >= '2000' && asked < '2101';
  const month = valid ? asked : today.slice(0, 7) + '-01';
  const change = (next: string) => setParams({ month: next.slice(0, 7) }, { replace: true });
  return <Register key={company.id + month} month={month} change={change} />;
}

function Register({ month, change }: { month: string; change: (m: string) => void }) {
  const { t, i18n } = useTranslation();
  const fmt = useFormat();
  const company = useCompany();
  const admin = company.role === 'admin';
  const { client } = useServices();
  const cache = useQueryClient();
  const key = ['payroll', company.id, 'monthly', month];
  const [page, setPage] = useState(1);
  const [text, setText] = useState('');
  const search = useDebouncedValue(text.trim(), 300);
  const [access, showAccess] = useState(false);
  const [settings, showSettings] = useState(false);
  const [batch, setBatch] = useState<Slip[]>([]);
  const [selected, select] = useState<Slip>();
  const [confirm, setConfirm] = useState<number>();
  const [recalc, setRecalc] = useState(false);
  const query = useQuery({
    queryKey: [...key, page, search],
    queryFn: ({ signal }) => monthly(client, month, page, signal, search),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === month ? previous : undefined,
    gcTime: 0,
  });
  const save = useMutation({
    mutationKey: key,
    mutationFn: ({ path, body }: { path: string; body: unknown }) =>
      postPayroll(client, path, body),
    gcTime: 0,
    retry: false,
    onSuccess: async (_, action) => {
      if (action.path === 'generate') setPage(1);
      void cache.invalidateQueries({ queryKey: queryKeys.notices(company.id) });
      await cache.invalidateQueries({ queryKey: key });
      select(undefined);
      setConfirm(undefined);
      setRecalc(false);
    },
  });
  const pdf = useMutation({
    mutationKey: key,
    mutationFn: (id: string) => download(client, id, asLanguage(i18n.language), month),
    gcTime: 0,
    retry: false,
  });
  const move = (step: number) => {
    const d = new Date(month + 'T00:00:00Z');
    d.setUTCMonth(d.getUTCMonth() + step);
    change(d.toISOString().slice(0, 10));
  };
  const period = new Intl.DateTimeFormat(i18n.language, {
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(month + 'T00:00:00Z'));
  const close = () => {
    select(undefined);
    setConfirm(undefined);
    setRecalc(false);
    save.reset();
  };
  const error = save.isError && <ApiErrorNotice error={save.error} omitFieldErrors={false} />;
  const columns: TableColumn<Slip>[] = [
    {
      key: 'name',
      header: t('incidents.employee'),
      render: (r) => (
        <div className={styles.contract}>
          <button
            type="button"
            className={styles.name}
            onClick={() => {
              save.reset();
              select(r);
            }}
          >
            {r.name}
          </button>
          <small>{r.code}</small>
        </div>
      ),
    },
    ...(['gross', 'deductions', 'net'] as const).map((k) => ({
      key: k,
      header: t(`monthlyPayroll.${k}`),
      numeric: true,
      render: (r: Slip) => (k === 'net' ? <strong>{fmt.amount(r[k])}</strong> : fmt.amount(r[k])),
    })),
    {
      key: 'method',
      header: t('monthlyPayroll.method'),
      render: (r) => (r.inputs.method ? <Method method={r.inputs.method} /> : '—'),
    },
    {
      key: 'reviewed',
      header: t('monthlyPayroll.reviewed'),
      render: (r) => (
        <div className={styles.contract}>
          <Status
            state={r.reviewed ? 'paid' : 'pending'}
            label={t(r.reviewed ? 'payrollUI.checked' : 'monthlyPayroll.pending')}
          />
          {r.reviewedBy && (
            <small
              className={ui.reviewer}
              title={[r.reviewedBy.email, fmt.dateTime(r.reviewedBy.at)]
                .filter(Boolean)
                .join(' · ')}
            >
              {t(r.reviewedBy.own ? 'payrollUI.byYou' : 'payrollUI.by', {
                name: r.reviewedBy.author,
              })}
            </small>
          )}
        </div>
      ),
    },
    {
      key: 'pdf',
      header: 'PDF',
      render: (r) =>
        r.reviewed ? (
          <button
            type="button"
            className={styles.incidentAction}
            aria-label={t('monthlyPayroll.pdf') + ' · ' + r.name}
            title={t('monthlyPayroll.pdf')}
            disabled={pdf.isPending}
            onClick={() => pdf.mutate(r.id)}
          >
            <Icon name="download" size={17} />
          </button>
        ) : (
          '—'
        ),
    },
  ];
  return (
    <section className={[styles.page, ui.page].join(' ')}>
      <ListHeader
        title={t('nav.monthlyPayroll')}
        intro={t(query.data?.approved ? 'payrollUI.approvedIntro' : 'payrollUI.intro')}
      />
      <ListBar
        search={
          <ListSearch
            label={t('incidents.search')}
            maxLength={100}
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              setPage(1);
            }}
          />
        }
        collapsible={false}
        actions={
          <>
            <Button className={ui.secondary} onClick={() => showSettings(true)}>
              <Icon name="settings" size={16} />
              {t('payrollSettings.title')}
            </Button>
            {admin && (
              <Button className={ui.secondary} onClick={() => showAccess(true)}>
                <Icon name="users" size={16} />
                {t('monthlyPayroll.access')}
              </Button>
            )}
          </>
        }
      >
        <div className={ui.toolbar}>
          <div className={ui.period}>
            <button
              type="button"
              className={styles.incidentAction}
              disabled={save.isPending || month.startsWith('0001-01')}
              aria-label={t('monthlyPayroll.prev')}
              onClick={() => move(-1)}
            >
              <Icon name="chevronLeft" />
            </button>
            <strong>
              <Icon name="calendar" size={16} />
              {period}
            </strong>
            <button
              type="button"
              className={styles.incidentAction}
              disabled={save.isPending || month.startsWith('9999-12')}
              aria-label={t('monthlyPayroll.next')}
              onClick={() => move(1)}
            >
              <Icon name="chevronRight" />
            </button>
          </div>
          {query.isSuccess &&
            (query.data.approved ? (
              <Status state="paid" label={t('monthlyPayroll.approved')} />
            ) : (
              <div className={styles.actions}>
                <Button
                  disabled={save.isPending || query.isFetching}
                  onClick={() => {
                    // La primera vez no hay nada que perder: se calcula sin preguntar.
                    if (!query.data.employees) {
                      save.mutate({ path: 'generate', body: { month } });
                      return;
                    }
                    save.reset();
                    setRecalc(true);
                  }}
                >
                  <Icon name="refresh" size={16} />
                  {t(query.data.employees ? 'monthlyPayroll.recalc' : 'monthlyPayroll.generate')}
                </Button>
                {admin && query.data.employees > 0 && (
                  <Button
                    variant="primary"
                    disabled={
                      save.isPending ||
                      query.isFetching ||
                      query.data.reviewed !== query.data.employees ||
                      query.data.ownReviews > 0
                    }
                    onClick={() => {
                      save.reset();
                      setConfirm(query.data.version);
                    }}
                  >
                    <Icon name="check" size={16} />
                    {t('monthlyPayroll.approve')}
                  </Button>
                )}
              </div>
            ))}
        </div>
      </ListBar>
      {save.isSuccess && <Notice variant="success">{t('monthlyPayroll.saved')}</Notice>}
      {admin && query.isSuccess && !query.data.approved && query.data.ownReviews > 0 && (
        <Notice>{t('monthlyPayroll.ownNotice', { count: query.data.ownReviews })}</Notice>
      )}
      {!selected && !confirm && !recalc && error}
      {pdf.isError && <ApiErrorNotice error={pdf.error} />}
      <QueryBoundary
        query={query}
        loadingText={t('advances.loading')}
        errorTitle={t('monthlyPayroll.error')}
      >
        {(data) => (
          <>
            {data.employees ? (
              <>
                <div className={ui.ledger}>
                  {(['gross', 'deductions', 'net'] as const).map((k) => (
                    <div key={k} data-total={k}>
                      <span>{t(`monthlyPayroll.${k}`)}</span>
                      <strong>
                        {fmt.amount(data.totals[k])} <small>{'XAF'}</small>
                      </strong>
                    </div>
                  ))}
                  {data.approved ? (
                    <div className={ui.settlement}>
                      <div>
                        <span>{t('salaryPayments.paid')}</span>
                        <span>{t('salaryPayments.due')}</span>
                      </div>
                      <div>
                        <strong>{fmt.amount(data.paid)}</strong>
                        <strong>{fmt.amount(subtractDecimals(data.totals.net, data.paid))}</strong>
                      </div>
                      <Progress
                        value={data.paid}
                        total={data.totals.net}
                        label={t('salaryPayments.paid')}
                      />
                    </div>
                  ) : (
                    <div className={ui.settlement}>
                      <span>{t('monthlyPayroll.reviewed')}</span>
                      <strong>
                        {data.reviewed} / {data.employees}
                      </strong>
                      <Progress
                        value={String(data.reviewed)}
                        total={String(data.employees)}
                        label={t('monthlyPayroll.reviewed')}
                      />
                    </div>
                  )}
                </div>
                {data.approved ? (
                  <Payments
                    batch={batch}
                    setBatch={setBatch}
                    month={month}
                    period={period}
                    columns={columns}
                    rows={data.results}
                  />
                ) : (
                  <Table
                    hideCaption
                    className={ui.table}
                    columns={columns}
                    rows={data.results}
                    caption={period}
                    rowKey={(r) => r.id}
                    rowClassName={(r) => (r.reviewed ? ui.reviewedRow : ui.pendingRow)}
                  />
                )}
                <Pager
                  label={t('nav.monthlyPayroll')}
                  page={page}
                  pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
                  busy={query.isFetching}
                  onPage={setPage}
                />
              </>
            ) : (
              <Notice>{t('monthlyPayroll.empty')}</Notice>
            )}
            {selected && (
              <Review
                row={selected}
                period={period}
                locked={data.approved}
                pending={save.isPending}
                close={close}
                submit={(values) =>
                  save.mutate({ path: selected.id + '/review', body: reviewBody(selected, values) })
                }
              >
                {error}
              </Review>
            )}
            {recalc && !data.approved && (
              <Dialog
                icon="refresh"
                className={ui.dialog}
                title={t('monthlyPayroll.recalc') + ' · ' + period}
                busy={save.isPending}
                onClose={close}
              >
                <p>{t('monthlyPayroll.recalcConfirm.text', { period })}</p>
                <ul className={ui.confirmFacts}>
                  {(['changed', 'staff', 'kept', 'nothing'] as const).map((k) => (
                    <li key={k}>{t(`monthlyPayroll.recalcConfirm.${k}`)}</li>
                  ))}
                </ul>
                {data.reviewed > 0 && (
                  <Notice variant="warning">
                    {t('monthlyPayroll.recalcConfirm.reviewed', {
                      reviewed: data.reviewed,
                      total: data.employees,
                    })}
                  </Notice>
                )}
                {error}
                <DialogActions>
                  <Button disabled={save.isPending} onClick={close}>
                    {t('common.cancel')}
                  </Button>
                  <Button
                    variant="primary"
                    disabled={save.isPending}
                    onClick={() => save.mutate({ path: 'generate', body: { month } })}
                  >
                    <Icon name="refresh" size={16} />
                    {t('monthlyPayroll.recalc')}
                  </Button>
                </DialogActions>
              </Dialog>
            )}
            {admin && confirm !== undefined && (
              <Dialog
                icon="confirmed"
                className={ui.dialog}
                title={t('monthlyPayroll.approve') + ' · ' + period}
                busy={save.isPending}
                onClose={close}
              >
                <p>{t('monthlyPayroll.approveConfirm.text', { period })}</p>
                <dl className={ui.confirmTotals}>
                  <div>
                    <dt>{t('monthlyPayroll.approveConfirm.employees')}</dt>
                    <dd>{data.employees}</dd>
                  </div>
                  {(['gross', 'deductions', 'net'] as const).map((k) => (
                    <div key={k}>
                      <dt>{t(`monthlyPayroll.${k}`)}</dt>
                      <dd>
                        {fmt.amount(data.totals[k])} {'XAF'}
                      </dd>
                    </div>
                  ))}
                </dl>
                <ul className={ui.confirmFacts}>
                  {(['locked', 'loans', 'late', 'payments'] as const).map((k) => (
                    <li key={k}>{t(`monthlyPayroll.approveConfirm.${k}`)}</li>
                  ))}
                </ul>
                <strong>{t('monthlyPayroll.approveConfirm.final')}</strong>
                {error}
                <DialogActions>
                  <Button disabled={save.isPending} onClick={close}>
                    {t('common.cancel')}
                  </Button>
                  <Button
                    variant="primary"
                    disabled={save.isPending || data.version !== confirm}
                    onClick={() =>
                      save.mutate({ path: 'approve', body: { month, version: confirm } })
                    }
                  >
                    <Icon name="check" size={16} />
                    {t('monthlyPayroll.approve')}
                  </Button>
                </DialogActions>
              </Dialog>
            )}
          </>
        )}
      </QueryBoundary>
      {admin && access && <Access close={() => showAccess(false)} />}
      {settings && <PayrollSettingsPanel close={() => showSettings(false)} />}
    </section>
  );
}

function Access({ close }: { close: () => void }) {
  const { t } = useTranslation();
  const { client } = useServices();
  const company = useCompany();
  const [page, setPage] = useState(1);
  const [target, choose] = useState<string>();
  const key = ['payroll', company.id, 'access', page];
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => members(client, page, signal),
    gcTime: 0,
  });
  const save = useMutation({
    mutationKey: key,
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      postPayroll(client, id + '/delegate', { enabled: !enabled }),
    gcTime: 0,
    retry: false,
    onSuccess: async () => {
      choose(undefined);
      await query.refetch();
    },
  });
  return (
    <Dialog
      icon="security"
      className={ui.dialog}
      title={t('monthlyPayroll.access')}
      busy={save.isPending}
      onClose={close}
    >
      <Notice variant="warning">{t('monthlyPayroll.warning')}</Notice>
      {save.isError && <ApiErrorNotice error={save.error} />}
      {save.isSuccess && <Notice variant="success">{t('monthlyPayroll.saved')}</Notice>}
      <QueryBoundary
        query={query}
        loadingText={t('advances.loading')}
        errorTitle={t('monthlyPayroll.error')}
      >
        {(data) => (
          <>
            {!data.count && <p>{t('monthlyPayroll.nobody')}</p>}
            {data.results.map((m) => (
              <div key={m.id} className={styles.revision}>
                <span>
                  {m.name}
                  {m.name !== m.email && ' · ' + m.email}
                </span>
                {target === m.id ? (
                  <div className={styles.actions}>
                    <Button disabled={save.isPending} onClick={() => choose(undefined)}>
                      {t('common.cancel')}
                    </Button>
                    <Button
                      variant="primary"
                      disabled={save.isPending}
                      onClick={() => save.mutate(m)}
                    >
                      <Icon name="check" size={16} />
                      {t(m.enabled ? 'monthlyPayroll.revoke' : 'monthlyPayroll.grant')}
                    </Button>
                  </div>
                ) : (
                  <Button
                    disabled={save.isPending}
                    onClick={() => {
                      save.reset();
                      choose(m.id);
                    }}
                  >
                    {t(m.enabled ? 'monthlyPayroll.revoke' : 'monthlyPayroll.grant')}
                  </Button>
                )}
              </div>
            ))}
            <Pager
              label={t('monthlyPayroll.access')}
              page={page}
              pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
              busy={query.isFetching}
              onPage={setPage}
            />
          </>
        )}
      </QueryBoundary>
    </Dialog>
  );
}
