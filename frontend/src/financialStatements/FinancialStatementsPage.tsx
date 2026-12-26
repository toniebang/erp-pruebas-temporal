import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import type { FiscalYear } from '../api/contract';
import { isApiError } from '../api/errors';
import { fetchFinancialStatements, type FinancialStatements } from '../api/financialStatements';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { Checkbox } from '../components/Checkbox';
import { ListBar } from '../components/ListBar';
import { Notice } from '../components/Notice';
import { ListHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { SafeText } from '../components/SafeText';
import { SelectField } from '../components/SelectField';
import { type TabItem, Tabs } from '../components/Tabs';
import { Tag } from '../components/Tag';
import { useFiscalYears } from '../data/accountingQueries';
import { queryKeys } from '../data/queryKeys';
import { fiscalYearContaining, lastFiscalYear } from '../fiscalYears/fiscalYears';
import { stripControlChars } from '../format/unicodeText';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { asLanguage } from '../i18n/languages';
import { DownloadStatements } from './DownloadStatements';
import styles from './FinancialStatements.module.css';
import { StatementNotes } from './StatementNotes';
import { StatementChecks } from './StatementChecks';
import { StatementKpis } from './StatementKpis';
import { StatementTable } from './StatementTable';

const TAB_IDS = ['balance', 'income', 'cash', 'notes'] as const;
type TabId = (typeof TAB_IDS)[number];

/** Balance, cuenta de resultados, flujos de tesorería y notas, con el ejercicio anterior al lado. */
export function FinancialStatementsPage() {
  const { t } = useTranslation();
  const company = useCompany();
  const years = useFiscalYears(company.id);
  return (
    <section className={styles.page}>
      <ListHeader title={t('statements.title')} intro={t('statements.intro')} />
      <QueryBoundary
        query={years}
        loadingText={t('fiscal.loading')}
        errorTitle={t('fiscal.loadError')}
      >
        {(rows) =>
          rows.length > 0 ? (
            <Statements key={company.id} years={rows} />
          ) : (
            <p>
              {t('statements.noYears')} <Link to="/periods">{t('nav.periods')}</Link>
            </p>
          )
        }
      </QueryBoundary>
    </section>
  );
}

function Statements({ years }: { years: readonly FiscalYear[] }) {
  const { t, i18n } = useTranslation();
  const format = useFormat();
  const company = useCompany();
  const { client } = useServices();
  const today = useBusinessToday();
  const [params, setParams] = useSearchParams();
  const [showZero, setShowZero] = useState(false);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const tab: TabId = TAB_IDS.find((id) => id === params.get('tab')) ?? 'balance';
  const requested = params.get('fiscal_year');
  const year =
    years.find((row) => row.id === requested) ??
    fiscalYearContaining(years, today) ??
    lastFiscalYear(years);
  const yearId = year?.id ?? '';
  const language = asLanguage(i18n.language);
  const query = useQuery({
    queryKey: queryKeys.financialStatements(company.id, yearId, language),
    enabled: yearId !== '',
    queryFn: ({ signal }) =>
      fetchFinancialStatements(
        client,
        { fiscalYearId: yearId, language, currency: company.currency },
        signal,
      ),
  });
  const setParam = (key: string, value: string | null) => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value === null) next.delete(key);
        else next.set(key, value);
        return next;
      },
      { replace: true },
    );
  };
  const toggle = (ref: string) => {
    setOpen((current) => {
      const next = new Set(current);
      if (!next.delete(ref)) next.add(ref);
      return next;
    });
  };
  const tabs: TabItem<TabId>[] = TAB_IDS.map((id) => ({ id, label: t(`statements.tabs.${id}`) }));
  const ordered = [...years].sort((a, b) => b.startDate.localeCompare(a.startDate));
  const table = { showZero, open, onToggle: toggle };
  const missing = isApiError(query.error) && query.error.kind === 'notFound';

  return (
    <>
      <ListBar
        collapsible={false}
        actions={query.data && <DownloadStatements fiscalYearId={yearId} includeZero={showZero} />}
      >
        <SelectField
          label={t('statements.year')}
          value={yearId}
          onChange={(event) => setParam('fiscal_year', event.target.value)}
          options={ordered.map((row) => ({
            value: row.id,
            label: `${format.date(row.startDate)} – ${format.date(row.endDate)}`,
          }))}
        />
        <Checkbox
          label={t('statements.zero')}
          checked={showZero}
          onChange={(event) => setShowZero(event.target.checked)}
        />
      </ListBar>
      {!query.isError && <StatementKpis report={query.data} />}
      {missing ? (
        <Notice variant="error">{t('statements.notFound')}</Notice>
      ) : (
        <Tabs
          label={t('statements.tabs.label')}
          tabs={tabs}
          selected={tab}
          onSelect={(id) => setParam('tab', id === 'balance' ? null : id)}
        >
          <QueryBoundary
            query={query}
            loadingText={t('statements.loading')}
            errorTitle={t('statements.error')}
          >
            {(report) => (
              <div className={styles.report}>
                <Heading report={report} />
                <StatementChecks report={report} tab={tab} />
                {tab === 'balance' && (
                  <>
                    <StatementTable
                      report={report}
                      name={t('statements.assets')}
                      lines={report.assets}
                      asset
                      {...table}
                    />
                    <StatementTable
                      report={report}
                      name={t('statements.liabilities')}
                      lines={report.liabilities}
                      {...table}
                    />
                  </>
                )}
                {tab === 'income' && (
                  <>
                    <StatementTable
                      report={report}
                      name={t('statements.incomeCaption')}
                      lines={report.income}
                      {...table}
                    />
                    <p className={styles.note}>{t('statements.incomeNote')}</p>
                  </>
                )}
                {tab === 'cash' && (
                  <>
                    <StatementTable
                      report={report}
                      name={t('statements.tabs.cash')}
                      lines={report.cashFlows}
                      {...table}
                    />
                    <p className={styles.note}>{t('statements.cashNote')}</p>
                  </>
                )}
                {tab === 'notes' && <StatementNotes report={report} {...table} />}
              </div>
            )}
          </QueryBoundary>
        </Tabs>
      )}
    </>
  );
}

/** Datos que el SYSCOHADA pide en cada página: empresa, NIF, cierre, duración y moneda. */
function Heading({ report }: { report: FinancialStatements }) {
  const { t } = useTranslation();
  const format = useFormat();
  return (
    <header className={styles.heading}>
      <p className={styles.company}>
        <SafeText text={report.company.name} />
        {report.company.taxId && (
          <span className={styles.taxId}>
            {t('statements.taxId', { value: stripControlChars(report.company.taxId) })}
          </span>
        )}
        {report.provisional && (
          <span title={t('statements.provisionalHint')}>
            <Tag tone="pending">{t('statements.provisional')}</Tag>
          </span>
        )}
      </p>
      <p>
        {t('statements.heading', {
          from: format.date(report.period.dateFrom),
          to: format.date(report.period.dateTo),
          count: report.year.months,
          currency: report.currency,
        })}
      </p>
      <p className={styles.note}>
        {t('journalReports.snapshot', {
          number: report.snapshot.lastPostingNumber,
          at: format.dateTime(report.snapshot.generatedAt),
        })}
      </p>
    </header>
  );
}
