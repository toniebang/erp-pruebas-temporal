import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import type { CompanyMembership, ReportPeriod } from '../api/contract';
import { GENERAL_JOURNAL_ORDERS, type GeneralJournalOrder } from '../api/entryContract';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { SelectField } from '../components/SelectField';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { ListHeader } from '../components/PageHeader';
import { PeriodFilter } from '../components/PeriodFilter';
import { type TabItem, Tabs } from '../components/Tabs';
import { useCompany } from '../company/useCompany';
import { useCurrentFiscalYearPeriod } from '../fiscalYears/useCurrentFiscalYearPeriod';
import { useBusinessToday } from '../format/useBusinessToday';
import { CentralizationTab } from './CentralizationTab';
import { ExportCsvButton } from './ExportCsvButton';
import { GeneralJournalTab } from './GeneralJournalTab';
import styles from './JournalReports.module.css';

const TAB_IDS = ['general', 'centralization'] as const;
type TabId = (typeof TAB_IDS)[number];
const TAB_PARAM = 'tab';

/** Pantalla «Libro diario»: libro diario general y centralización mensual por diario. */
export function JournalReportsPage() {
  const company = useCompany();
  return <JournalReports key={company.id} company={company} />;
}

function JournalReports({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const tab: TabId = TAB_IDS.find((id) => id === params.get(TAB_PARAM)) ?? 'general';
  const today = useBusinessToday();
  const fiscalYear = useCurrentFiscalYearPeriod(company.id);
  // null: el periodo por defecto del servidor (1 de enero a hoy en Malabo). Los campos
  // del filtro muestran ese mismo periodo calculado aquí.
  const [period, setPeriod] = useState<ReportPeriod | null>(null);
  const [text, setText] = useState('');
  const search = useDebouncedValue(text.trim(), 300);
  const [order, setOrder] = useState<GeneralJournalOrder>('date');
  const tabs: TabItem<TabId>[] = [
    { id: 'general', label: t('journalReports.tabs.general') },
    { id: 'centralization', label: t('journalReports.tabs.centralization') },
  ];
  const periodKey = period ? `${period.dateFrom}_${period.dateTo}` : 'default';

  return (
    <section className={styles.page}>
      <ListHeader title={t('journalReports.title')} intro={t('journalReports.intro')} />
      <ListBar
        search={
          tab === 'general' ? (
            <ListSearch
              label={t('entries.filters.search')}
              maxLength={200}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          ) : undefined
        }
        actions={
          tab === 'general' ? (
            <ExportCsvButton spec={{ report: 'generalJournal', period, order }} />
          ) : undefined
        }
      >
        <PeriodFilter
          key={periodKey}
          value={period ?? { dateFrom: `${today.slice(0, 4)}-01-01`, dateTo: today }}
          onApply={setPeriod}
          presets={{ fiscalYear }}
        />
        {tab === 'general' && (
          <SelectField
            label={t('journalReports.general.order')}
            value={order}
            onChange={(event) => {
              const value = GENERAL_JOURNAL_ORDERS.find((item) => item === event.target.value);
              if (value) {
                setOrder(value);
              }
            }}
            options={GENERAL_JOURNAL_ORDERS.map((value) => ({
              value,
              label: t(`journalReports.general.orders.${value}`),
            }))}
          />
        )}
      </ListBar>
      <Tabs
        label={t('journalReports.tabs.label')}
        tabs={tabs}
        selected={tab}
        onSelect={(id) => {
          setParams(
            (current) => {
              const next = new URLSearchParams(current);
              if (id === 'general') next.delete(TAB_PARAM);
              else next.set(TAB_PARAM, id);
              return next;
            },
            { replace: true },
          );
        }}
      >
        {tab === 'general' ? (
          <GeneralJournalTab
            key={`${periodKey}|${order}|${search}`}
            companyId={company.id}
            period={period}
            order={order}
            search={search}
          />
        ) : (
          <CentralizationTab key={periodKey} companyId={company.id} period={period} />
        )}
      </Tabs>
    </section>
  );
}
