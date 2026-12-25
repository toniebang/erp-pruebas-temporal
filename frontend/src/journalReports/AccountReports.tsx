import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import {
  type BalanceQuery,
  type LedgerQuery,
  type TrialBalance,
  fetchLedger,
  fetchTrialBalance,
  searchLedgerAccounts,
} from '../api/accountReports';
import type { BalanceAmounts, ReportPeriod } from '../api/contract';
import { isApiError } from '../api/errors';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { Checkbox } from '../components/Checkbox';
import { Combobox } from '../components/Combobox';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { normalizeText } from '../chartOfAccounts/chart';
import { Icon } from '../components/Icon';
import { ListSearch } from '../components/ListSearch';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { PeriodFilter } from '../components/PeriodFilter';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { SelectField } from '../components/SelectField';
import { Table, type TableColumn } from '../components/Table';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { queryKeys } from '../data/queryKeys';
import { accountLabel } from '../entries/entryForm';
import { useCurrentFiscalYearPeriod } from '../fiscalYears/useCurrentFiscalYearPeriod';
import { isZeroAmount } from '../format/decimalText';
import { isValidIsoDate } from '../format/today';
import { sliceChars, stripControlChars } from '../format/unicodeText';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { ExportCsvButton } from './ExportCsvButton';
import { LedgerTable } from './LedgerTable';
import { ReportHeading } from './ReportHeading';
import { BalanceKpis, LedgerKpis } from './ReportKpis';
import styles from './JournalReports.module.css';

const CODE = /^\d{1,20}$/;
function periodParams(period: ReportPeriod) {
  return { date_from: period.dateFrom, date_to: period.dateTo };
}

function useReportParams() {
  const [params, setParams] = useSearchParams();
  const today = useBusinessToday();
  const dateFrom = params.get('date_from') ?? '';
  const dateTo = params.get('date_to') ?? '';
  const period =
    isValidIsoDate(dateFrom) && isValidIsoDate(dateTo) && dateFrom <= dateTo
      ? { dateFrom, dateTo }
      : { dateFrom: today.slice(0, 4) + '-01-01', dateTo: today };
  return { params, setParams, period };
}

function PriorWarning({ prior, currency }: { prior: string | null; currency: string }) {
  const { t } = useTranslation();
  const format = useFormat();
  if (prior === null || isZeroAmount(prior)) return null;
  return (
    <Notice variant="warning">
      {t('reports.prior', { amount: format.amount(prior, { currency }), currency })}
    </Notice>
  );
}

export function LedgerPage() {
  const { t } = useTranslation();
  const company = useCompany();
  const { params, setParams, period } = useReportParams();
  const raw = params.get('account_code') ?? '';
  const code = CODE.test(raw) ? raw : '';
  const value = params.get('page') ?? '1';
  const page = /^[1-9]\d{0,8}$/.test(value) ? Number(value) : 1;
  return (
    <section className={styles.page}>
      <ListHeader title={t('nav.ledger')} intro={t('reports.ledgerIntro')} />
      <ListBar
        collapsible={false}
        actions={
          <ExportCsvButton spec={code ? { report: 'ledger', period, accountCode: code } : null} />
        }
      >
        <LedgerFilter
          key={[company.id, code, period.dateFrom, period.dateTo].join(':')}
          code={code}
          period={period}
          onApply={(account, range) => setParams({ ...periodParams(range), account_code: account })}
        />
      </ListBar>
      {!code && <Notice variant={raw ? 'error' : 'info'}>{t('reports.choose')}</Notice>}
      {code && (
        <LedgerResult
          filters={{ ...period, code, page }}
          onPage={(n) =>
            setParams({ ...periodParams(period), account_code: code, page: String(n) })
          }
        />
      )}
    </section>
  );
}

function LedgerFilter({
  code,
  period,
  onApply,
}: {
  code: string;
  period: ReportPeriod;
  onApply: (account: string, range: ReportPeriod) => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const company = useCompany();
  const [text, setText] = useState(code);
  const [selected, setSelected] = useState(code);
  const [invalid, setInvalid] = useState(false);
  const term = selected ? '' : sliceChars(stripControlChars(text).trim(), 200);
  const search = useDebouncedValue(term, 300);
  const query = useQuery({
    queryKey: [...queryKeys.accounts(company.id), 'ledger-search', search],
    enabled: !!search && search === term,
    queryFn: ({ signal }) => searchLedgerAccounts(client, search, signal),
  });
  const options =
    term && term === search
      ? (query.data ?? []).map((a) => ({
          label: accountLabel(a),
          value: a.code,
          detail: !a.isActive ? t('chart.status.inactive') : undefined,
        }))
      : [];
  const fiscalYear = useCurrentFiscalYearPeriod(company.id);
  return (
    <PeriodFilter
      value={period}
      presets={{ fiscalYear }}
      onApply={(range) => {
        const account = selected || text.trim();
        if (!CODE.test(account)) {
          setInvalid(true);
          return;
        }
        onApply(account, range);
      }}
    >
      <div className={styles.accountPicker} data-list-search="">
        <Icon name="search" size={16} />
        <Combobox
          label={t('reports.account')}
          inputValue={text}
          options={options}
          onInputChange={(value) => {
            setText(value);
            setSelected('');
            setInvalid(false);
          }}
          onSelect={(item) => {
            setText(item.label);
            setSelected(item.value);
            setInvalid(false);
            // Elegir la cuenta ya la abre, con el periodo aplicado.
            onApply(item.value, period);
          }}
          loading={!!term && (search !== term || query.isFetching)}
          loadingText={t('parties.searching')}
          emptyText={
            !term
              ? t('reports.choose')
              : query.isError
                ? t('reports.searchError')
                : t('reports.searchEmpty')
          }
          error={invalid ? t('reports.choose') : undefined}
        />
      </div>
    </PeriodFilter>
  );
}

function LedgerResult({
  filters,
  onPage,
}: {
  filters: LedgerQuery;
  onPage: (page: number) => void;
}) {
  const { t } = useTranslation();
  const company = useCompany();
  const { client } = useServices();
  const query = useQuery({
    queryKey: [...queryKeys.journalReports(company.id), 'ledger', filters],
    queryFn: ({ signal }) => fetchLedger(client, filters, company.currency, signal),
  });
  if (isApiError(query.error) && query.error.kind === 'notFound')
    return <Notice variant="error">{t('reports.notFound')}</Notice>;
  return (
    <>
      {showKpis(query) && <LedgerKpis ledger={query.data} />}
      <QueryBoundary
        query={query}
        loadingText={t('reports.ledgerLoading')}
        errorTitle={t('reports.ledgerError')}
      >
        {(ledger) => (
          <div className={styles.report}>
            <ReportHeading period={ledger.period} snapshot={ledger.snapshot} />
            <PriorWarning prior={ledger.prior} currency={ledger.currency} />
            <h2>
              <SafeText text={accountLabel(ledger.account)} />
            </h2>
            {(!ledger.account.leaf || !ledger.account.active) && (
              <p className={styles.note}>
                {!ledger.account.active && t('chart.status.inactive')}{' '}
                {!ledger.account.leaf && t('reports.group')}
              </p>
            )}
            <LedgerTable ledger={ledger} account name={accountLabel(ledger.account)} />
            <Pager
              label={t('nav.ledger')}
              page={ledger.page.page}
              pages={ledger.page.numPages}
              busy={query.isFetching}
              onPage={onPage}
            />
          </div>
        )}
      </QueryBoundary>
    </>
  );
}

/** Las tarjetas se ven al cargar (con guion) y con datos; con un error, solo el error. */
function showKpis(query: { isPending: boolean; isError: boolean; data: unknown }) {
  return query.isPending || (query.data !== undefined && !query.isError);
}

export function TrialBalancePage() {
  const { t } = useTranslation();
  const company = useCompany();
  const { client } = useServices();
  const { params, setParams, period } = useReportParams();
  const [text, setText] = useState('');
  const focus = Object.entries(accountPatterns).find(([key]) => key === params.get('kpi'));
  const level = params.get('max_level') ?? '';
  const filters: BalanceQuery = {
    ...period,
    maxLevel: /^([1-9]|1\d|20)$/.test(level) ? Number(level) : null,
    includeZero: params.get('include_zero') === 'true',
  };
  const query = useQuery({
    queryKey: [...queryKeys.journalReports(company.id), 'trial-balance', filters],
    queryFn: ({ signal }) => fetchTrialBalance(client, filters, company.currency, signal),
  });
  return (
    <section className={styles.page}>
      <ListHeader title={t('nav.trialBalance')} intro={t('reports.balanceIntro')} />
      <ListBar
        search={
          <ListSearch
            label={t('chart.search.label')}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        }
        actions={
          <ExportCsvButton
            spec={{
              report: 'trialBalance',
              period: { dateFrom: filters.dateFrom, dateTo: filters.dateTo },
              includeZero: filters.includeZero,
              maxLevel: filters.maxLevel,
            }}
          />
        }
      >
        <BalanceFilter
          key={company.id + JSON.stringify(filters)}
          filters={filters}
          onApply={setParams}
        />
      </ListBar>
      {showKpis(query) && <BalanceKpis report={query.data} />}
      <QueryBoundary
        query={query}
        loadingText={t('reports.balanceLoading')}
        errorTitle={t('reports.balanceError')}
      >
        {(report) => (
          <div className={styles.report}>
            <ReportHeading period={report.period} snapshot={report.snapshot} />
            <PriorWarning prior={report.prior} currency={report.currency} />
            {report.rows.length === 0 && <Notice>{t('reports.emptyBalance')}</Notice>}
            {focus && (
              <Notice>
                {t('dashboard.range.highlight', {
                  name: t(`dashboard.kpi.${focus[0] as keyof typeof accountPatterns}`),
                })}
              </Notice>
            )}
            <BalanceTable report={report} focus={focus?.[1]} search={text.trim()} />
          </div>
        )}
      </QueryBoundary>
    </section>
  );
}

function BalanceFilter({
  filters,
  onApply,
}: {
  filters: BalanceQuery;
  onApply: (params: URLSearchParams) => void;
}) {
  const { t } = useTranslation();
  const fiscalYear = useCurrentFiscalYearPeriod(useCompany().id);
  const [level, setLevel] = useState(String(filters.maxLevel ?? ''));
  const [zero, setZero] = useState(filters.includeZero);
  const options = Array.from({ length: 20 }, (_, i) => ({
    label: String(i + 1),
    value: String(i + 1),
  }));
  return (
    <PeriodFilter
      value={filters}
      presets={{ fiscalYear }}
      onApply={(range) => {
        const params = new URLSearchParams(periodParams(range));
        if (level) params.set('max_level', level);
        if (zero) params.set('include_zero', 'true');
        onApply(params);
      }}
    >
      <SelectField
        label={t('reports.level')}
        value={level}
        options={[{ label: t('reports.all'), value: '' }, ...options]}
        onChange={(event) => setLevel(event.target.value)}
      />
      <div className={styles.zero}>
        <Checkbox
          label={t('reports.zero')}
          checked={zero}
          onChange={(event) => setZero(event.target.checked)}
        />
      </div>
    </PeriodFilter>
  );
}

type BalanceRow = TrialBalance['rows'][number];
const columns: readonly (keyof BalanceAmounts)[] = [
  'openingDebit',
  'openingCredit',
  'periodDebit',
  'periodCredit',
  'closingDebit',
  'closingCredit',
];

const accountPatterns = {
  result: /^[678]/,
  revenue: /^7/,
  expenses: /^6/,
  receivables: /^41(?!9)/,
  payables: /^40(?!9)/,
  // Las cuentas de tesorería del balance (``TREASURY`` en el servidor).
  treasury: /^(5[0-57]|58[12]|59[0-4])/,
};
function BalanceTable({
  report,
  focus,
  search,
}: {
  report: TrialBalance;
  focus: RegExp | undefined;
  search: string;
}) {
  const { t } = useTranslation();
  const format = useFormat();
  const amount = (value: string) => format.amount(value, { currency: report.currency });
  const fields: TableColumn<BalanceRow>[] = [
    {
      key: 'account',
      header: t('parties.balance.account'),
      render: (row) => (
        <div
          className={styles.account}
          data-focused={(row.leaf && focus?.test(row.code)) || undefined}
          data-depth={Math.min(row.depth, 5)}
        >
          <Link
            to={
              '/ledger?' +
              new URLSearchParams({
                ...periodParams(report.period),
                account_code: row.code,
              }).toString()
            }
          >
            <span className="num">{row.code}</span> <SafeText text={row.name} />
          </Link>
          {(!row.active || !row.leaf) && (
            <span className={styles.secondary}>
              {!row.leaf && t('reports.subtotal')} {!row.active && t('chart.status.inactive')}
            </span>
          )}
        </div>
      ),
    },
    ...columns.map((key) => ({
      key,
      header: t(`parties.balance.${key}`),
      numeric: true,
      render: (row: BalanceRow) => (isZeroAmount(row.amounts[key]) ? '' : amount(row.amounts[key])),
    })),
  ];
  // El balance llega entero: se busca aquí mismo. Los totales son los del balance completo.
  const needle = normalizeText(search);
  const rows = report.rows.filter(
    (row) => row.code.startsWith(needle) || normalizeText(row.name).includes(needle),
  );
  if (rows.length === 0 && report.rows.length > 0) return <Notice>{t('chart.noResults')}</Notice>;
  return (
    <div className={styles.balance}>
      <Table
        caption={t('reports.balanceCaption', { currency: report.currency })}
        hideCaption
        columns={fields}
        rows={rows}
        rowKey={(row) => row.id}
        rowClassName={(row) => (row.leaf ? undefined : styles.subtotal)}
        totals={
          search
            ? undefined
            : {
                label: t('reports.totals'),
                values: Object.fromEntries(columns.map((key) => [key, amount(report.totals[key])])),
              }
        }
      />
      <p className={styles.note}>{t('reports.note')}</p>
    </div>
  );
}
