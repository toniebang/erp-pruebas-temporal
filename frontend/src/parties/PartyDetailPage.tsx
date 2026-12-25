import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams, useSearchParams } from 'react-router';
import type { CompanyMembership, Party, ReportPeriod } from '../api/contract';
import { ApiError } from '../api/errors';
import { isPartyId } from '../api/parties';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { PeriodFilter } from '../components/PeriodFilter';
import { QueryBoundary } from '../components/QueryBoundary';
import { type TabItem, Tabs } from '../components/Tabs';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useParty } from '../data/partyQueries';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { EditPartyDialog } from './EditPartyDialog';
import { PARTIES_PATH } from './links';
import { PartyActiveDialog } from './PartyActiveDialog';
import { PartyBalanceTab } from './PartyBalanceTab';
import { PartyData } from './PartyData';
import { PartyLedgerTab } from './PartyLedgerTab';
import styles from './Parties.module.css';

const TAB_IDS = ['ledger', 'balance'] as const;
type TabId = (typeof TAB_IDS)[number];
const TAB_PARAM = 'tab';

/** Ficha de un tercero: datos, y su mayor y su saldo en pestañas. */
export function PartyDetailPage() {
  const company = useCompany();
  const { partyId = '' } = useParams();
  // Un id que no puede existir (texto, ceros a la izquierda...) no se pide al servidor.
  if (!isPartyId(partyId)) return <PartyNotFound />;
  return <PartyDetail key={`${company.id}-${partyId}`} company={company} partyId={partyId} />;
}

/** Ficha de un id no válido: lo mismo que un 404, sin petición y sin «Reintentar». */
function PartyNotFound() {
  const { t } = useTranslation();
  return (
    <section className={styles.page}>
      <Link to={PARTIES_PATH} className={styles.back}>
        {t('parties.detail.back')}
      </Link>
      <PageHeader title={t('parties.detail.title')} />
      <ApiErrorNotice
        error={new ApiError('notFound', { status: 404 })}
        title={t('parties.detail.loadError')}
      />
    </section>
  );
}

type OpenDialog = 'edit' | 'active' | null;

function PartyDetail({ company, partyId }: { company: CompanyMembership; partyId: string }) {
  const { t } = useTranslation();
  const query = useParty(company.id, partyId);
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const [message, setMessage] = useState<string | null>(null);
  const party = query.data;
  const canManage = can(company.role, 'manageParty');

  const open = (which: OpenDialog) => {
    setMessage(null);
    setDialog(which);
  };

  return (
    <section className={styles.page}>
      <Link to={PARTIES_PATH} className={styles.back}>
        {t('parties.detail.back')}
      </Link>
      <PageHeader
        title={party?.name ?? t('parties.detail.title')}
        {...(party ? { intro: t('parties.detail.intro') } : {})}
        actions={
          canManage && party ? (
            <>
              <Button size="header" onClick={() => open('edit')}>
                {t('parties.detail.edit')}
              </Button>
              <Button size="header" onClick={() => open('active')}>
                {party.isActive ? t('parties.detail.deactivate') : t('parties.detail.activate')}
              </Button>
            </>
          ) : undefined
        }
      />
      {message && <Notice variant="success">{message}</Notice>}
      <QueryBoundary
        query={query}
        loadingText={t('parties.detail.loading')}
        errorTitle={t('parties.detail.loadError')}
      >
        {(data) => (
          <>
            <PartyData party={data} />
            <PartyReports companyId={company.id} party={data} />
          </>
        )}
      </QueryBoundary>

      {dialog === 'edit' && party && (
        <EditPartyDialog
          companyId={company.id}
          party={party}
          onClose={() => setDialog(null)}
          onSaved={(saved) => {
            setDialog(null);
            setMessage(t('parties.editDialog.done', { name: saved.name }));
          }}
        />
      )}
      {dialog === 'active' && party && (
        <PartyActiveDialog
          companyId={company.id}
          party={party}
          onClose={() => setDialog(null)}
          onDone={(saved) => {
            setDialog(null);
            setMessage(
              saved.isActive
                ? t('parties.activeDialog.activated', { name: saved.name })
                : t('parties.activeDialog.deactivated', { name: saved.name }),
            );
          }}
        />
      )}
    </section>
  );
}

/** Periodo por defecto: del 1 de enero del año en curso a hoy (en la zona del negocio). */
function useDefaultPeriod(): ReportPeriod {
  const today = useBusinessToday();
  return { dateFrom: `${today.slice(0, 4)}-01-01`, dateTo: today };
}

/** Periodo y pestañas «Mayor» y «Saldo» (la pestaña va en la URL: `?tab=balance`). */
function PartyReports({ companyId, party }: { companyId: string; party: Party }) {
  const { t } = useTranslation();
  const format = useFormat();
  const [params, setParams] = useSearchParams();
  const tab: TabId = TAB_IDS.find((id) => id === params.get(TAB_PARAM)) ?? 'ledger';
  const defaultPeriod = useDefaultPeriod();
  const [period, setPeriod] = useState(defaultPeriod);
  const titleId = useId();
  const tabs: TabItem<TabId>[] = [
    { id: 'ledger', label: t('parties.tabs.ledger') },
    { id: 'balance', label: t('parties.tabs.balance') },
  ];
  const periodKey = `${period.dateFrom}_${period.dateTo}`;

  return (
    <section className={styles.form} aria-labelledby={titleId}>
      <h2 id={titleId}>{t('parties.reports.title')}</h2>
      <PeriodFilter value={period} onApply={setPeriod} />
      <p role="status" className={styles.note}>
        {t('parties.reports.period', {
          from: format.date(period.dateFrom),
          to: format.date(period.dateTo),
        })}
      </p>
      <Tabs
        label={t('parties.tabs.label')}
        tabs={tabs}
        selected={tab}
        onSelect={(id) => {
          setParams(
            (current) => {
              const next = new URLSearchParams(current);
              if (id === 'ledger') next.delete(TAB_PARAM);
              else next.set(TAB_PARAM, id);
              return next;
            },
            { replace: true },
          );
        }}
      >
        {tab === 'ledger' ? (
          <PartyLedgerTab
            key={periodKey}
            companyId={companyId}
            partyId={party.id}
            partyName={party.name}
            period={period}
          />
        ) : (
          <PartyBalanceTab key={periodKey} companyId={companyId} party={party} period={period} />
        )}
      </Tabs>
    </section>
  );
}
