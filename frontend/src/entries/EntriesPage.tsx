import { skipToken, useQuery } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router';
import { type CompanyMembership, LIST_PAGE_SIZE } from '../api/contract';
import { ENTRY_ORDERS, type EntryListQuery, type EntryOrder } from '../api/entryContract';
import { isApiError } from '../api/errors';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { PeriodFilter } from '../components/PeriodFilter';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useEntries } from '../data/entryQueries';
import { queryKeys } from '../data/queryKeys';
import { SafeText } from '../components/SafeText';
import { LedgerStatus } from '../components/LedgerStatus';
import { EntryFilters, type EntryStatus } from './EntryFilters';
import type { EntryDraft } from './useEntryDraft';
import { EntriesTable } from './EntriesTable';
import { NEW_ENTRY_PATH } from './links';
import styles from './Entries.module.css';

/** Pantalla «Asientos»: lista paginada con filtro de fechas y orden. */
export function EntriesPage() {
  const company = useCompany();
  // `key`: si la sesión pasa a otra empresa, se descarta todo el estado de la pantalla.
  return <Entries key={company.id} company={company} />;
}

function Entries({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [period, setPeriod] = useState({ dateFrom: '', dateTo: '' });
  const [order, setOrder] = useState<EntryOrder>('number');
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<EntryStatus>('all');
  const [search, setSearch] = useState('');
  const applySearch = useCallback(
    (value: string) => {
      if (value !== search) {
        setSearch(value);
        setPage(1);
      }
    },
    [search],
  );
  const query: EntryListQuery = { ...period, order, page, search };
  const { data: saved } = useQuery<EntryDraft>({
    queryKey: queryKeys.entryDraft(company.id),
    queryFn: skipToken,
    gcTime: Infinity,
  });
  const draft = saved?.values;
  const result = useEntries(company.id, query);
  const canPost = can(company.role, 'postEntry');
  const matchesDraft =
    canPost &&
    draft &&
    Boolean(
      draft.journalId ||
      draft.description ||
      draft.documentReference ||
      draft.documentDate ||
      draft.lines.some(
        (line) =>
          line.accountId ||
          line.accountText ||
          line.partyText ||
          line.partyId ||
          line.description ||
          line.debit ||
          line.credit,
      ),
    ) &&
    (!period.dateFrom || draft.date >= period.dateFrom) &&
    (!period.dateTo || draft.date <= period.dateTo) &&
    [draft.description, draft.documentReference].some((text) =>
      text.toLowerCase().includes(search.toLowerCase()),
    );
  const draftCount = matchesDraft ? 1 : 0;
  const draftOnly = status === 'draft';
  const unfiltered = !search && period.dateFrom === '' && period.dateTo === '';
  const changePeriod = (next: typeof period) => {
    setPeriod(next);
    setPage(1);
  };

  // La página pedida ya no existe (la lista ha encogido): se vuelve a la primera.
  if (page > 1 && isApiError(result.error) && result.error.kind === 'notFound') setPage(1);

  const create = () => void navigate(NEW_ENTRY_PATH);

  return (
    <section className={styles.page}>
      <ListHeader title={t('entries.title')} intro={t('entries.intro')} />
      <EntryFilters
        actions={canPost ? <AddButton label={t('entries.create')} onClick={create} /> : undefined}
        companyId={company.id}
        status={status}
        onStatus={(next) => {
          setStatus(next);
          setPage(1);
        }}
        period={period}
        onPeriod={changePeriod}
        onSearch={applySearch}
        confirmed={result.isPlaceholderData ? undefined : result.data?.count}
        draft={draftCount}
      >
        <div className={styles.toolbar}>
          <PeriodFilter
            key={period.dateFrom + '|' + period.dateTo}
            value={period}
            optional
            onApply={changePeriod}
          />
          <SelectField
            label={t('entries.order.label')}
            value={order}
            onChange={(event) => {
              const value = ENTRY_ORDERS.find((item) => item === event.target.value);
              if (value) {
                setOrder(value);
                setPage(1);
              }
            }}
            options={ENTRY_ORDERS.map((value) => ({ value, label: t(`entries.order.${value}`) }))}
          />
        </div>
      </EntryFilters>
      {matchesDraft && status !== 'confirmed' && page === 1 && (
        <Link className={styles.draftRow} to={NEW_ENTRY_PATH}>
          <LedgerStatus state="draft">{t('entries.filters.draft')}</LedgerStatus>
          <strong>{t('entries.filters.resume')}</strong>
          <SafeText text={draft.description} />
          <SafeText text={draft.documentReference} />
        </Link>
      )}
      {draftOnly ? (
        !matchesDraft && <Notice>{t('entries.filters.noDraft')}</Notice>
      ) : (
        <QueryBoundary
          query={result}
          loadingText={t('entries.loading')}
          errorTitle={t('entries.loadError')}
        >
          {(data) => {
            if (data.count === 0 && matchesDraft && status === 'all') return <></>;
            if (data.count === 0 && unfiltered && status === 'all') {
              return (
                <div className={styles.empty}>
                  <h2>{t('entries.empty.title')}</h2>
                  <p>{canPost ? t('entries.empty.text') : t('entries.empty.readOnly')}</p>
                  {canPost && (
                    <Button variant="primary" onClick={create}>
                      {t('entries.create')}
                    </Button>
                  )}
                </div>
              );
            }
            const counted = Math.max(1, Math.ceil(data.count / LIST_PAGE_SIZE));
            const pages = data.hasNext ? Math.max(counted, page + 1) : Math.max(page, counted);
            return (
              <>
                <p role="status" className="visually-hidden">
                  {result.isPlaceholderData
                    ? t('entries.searching')
                    : t('entries.count', {
                        count: data.count + (status === 'all' ? draftCount : 0),
                      })}
                </p>
                {data.results.length === 0 ? (
                  <Notice>{t('entries.noResults')}</Notice>
                ) : (
                  <EntriesTable entries={data.results} />
                )}
                <Pager
                  label={t('entries.pager')}
                  page={page}
                  pages={pages}
                  busy={result.isPlaceholderData}
                  onPage={setPage}
                />
              </>
            );
          }}
        </QueryBoundary>
      )}
      <p className={styles.note}>{t('entries.filters.note')}</p>
    </section>
  );
}
