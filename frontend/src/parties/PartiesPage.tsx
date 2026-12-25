import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import {
  type CompanyMembership,
  LIST_PAGE_SIZE,
  type Party,
  PARTY_SEARCH_MAX_LENGTH,
  PARTY_STATUS_FILTERS,
  PARTY_TYPE_FILTERS,
  type PartyListQuery,
  type PartyStatusFilter,
  type PartyTypeFilter,
} from '../api/contract';
import { isApiError } from '../api/errors';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useParties } from '../data/partyQueries';
import { htmlMaxLength } from '../format/unicodeText';
import { CreatePartyDialog, type IdempotencyMemory } from './CreatePartyDialog';
import { partyPath } from './links';
import { EMPTY_PARTY_FORM, type PartyFormValues } from './partyForm';
import { PartiesTable } from './PartiesTable';
import { searchTerm } from './partySearch';
import styles from './Parties.module.css';

/** Espera tras la última tecla antes de buscar en el servidor. */
export const PARTY_SEARCH_DELAY_MS = 300;

/** Pantalla «Terceros» de la empresa de la sesión: lista con búsqueda y filtros, y alta. */
export function PartiesPage() {
  const company = useCompany();
  // `key`: si la sesión pasa a otra empresa (otro usuario en la misma pestaña), se
  // descarta todo el estado de la pantalla: nada de una empresa se ve en otra.
  return <Parties key={company.id} company={company} />;
}

function pick<T extends string>(values: readonly T[], value: string): T | undefined {
  return values.find((item) => item === value);
}

function Parties({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [type, setType] = useState<PartyTypeFilter>('all');
  const [status, setStatus] = useState<PartyStatusFilter>('all');
  const [page, setPage] = useState(1);
  const debouncedSearch = useDebouncedValue(searchTerm(search), PARTY_SEARCH_DELAY_MS);
  const listQuery: PartyListQuery = { search: debouncedSearch, type, status, page };
  const query = useParties(company.id, listQuery);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<PartyFormValues>(EMPTY_PARTY_FORM);
  const [idempotencyKeys] = useState<IdempotencyMemory>(() => new Map());
  const [created, setCreated] = useState<Party | null>(null);
  const canManage = can(company.role, 'manageParty');
  const unfiltered = debouncedSearch === '' && type === 'all' && status === 'all';

  // La página pedida ya no existe (la lista ha encogido): se vuelve a la primera.
  if (page > 1 && isApiError(query.error) && query.error.kind === 'notFound') setPage(1);

  const openCreate = () => {
    setCreated(null);
    setCreating(true);
  };

  return (
    <section className={styles.page}>
      <ListHeader title={t('parties.title')} intro={t('parties.intro')} />
      {created && (
        <Notice variant="success">
          {t('parties.createDialog.done', { name: created.name })}{' '}
          <Link to={partyPath(created.id)}>{t('parties.openCreated')}</Link>
        </Notice>
      )}
      <ListBar
        search={
          <ListSearch
            label={t('parties.search.label')}
            maxLength={htmlMaxLength(PARTY_SEARCH_MAX_LENGTH)}
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(1);
            }}
          />
        }

        status={
          query.data && (query.data.count > 0 || !unfiltered)
            ? query.isPlaceholderData
              ? t('parties.searching')
              : t('parties.count', { count: query.data.count })
            : undefined
        }
        actions={
          canManage ? <AddButton label={t('parties.create')} onClick={openCreate} /> : undefined
        }
      >
        <SelectField
          label={t('parties.filter.type')}
          value={type}
          onChange={(event) => {
            const value = pick(PARTY_TYPE_FILTERS, event.target.value);
            if (value) {
              setType(value);
              setPage(1);
            }
          }}
          options={PARTY_TYPE_FILTERS.map((value) => ({
            value,
            label: t(`parties.filter.types.${value}`),
          }))}
        />
        <SelectField
          label={t('parties.filter.status')}
          value={status}
          onChange={(event) => {
            const value = pick(PARTY_STATUS_FILTERS, event.target.value);
            if (value) {
              setStatus(value);
              setPage(1);
            }
          }}
          options={PARTY_STATUS_FILTERS.map((value) => ({
            value,
            label: t(`parties.filter.statuses.${value}`),
          }))}
        />
      </ListBar>
      <QueryBoundary
        query={query}
        loadingText={t('parties.loading')}
        errorTitle={t('parties.loadError')}
      >
        {(data) => {
          if (data.count === 0 && unfiltered) {
            return (
              <div className={styles.empty}>
                <h2>{t('parties.empty.title')}</h2>
                <p>{canManage ? t('parties.empty.text') : t('parties.empty.readOnly')}</p>
                {canManage && (
                  <Button variant="primary" onClick={openCreate}>
                    {t('parties.create')}
                  </Button>
                )}
              </div>
            );
          }
          // Si el tamaño de página del servidor cambiara, `hasNext` sigue mandando.
          const counted = Math.max(1, Math.ceil(data.count / LIST_PAGE_SIZE));
          const pages = data.hasNext ? Math.max(counted, page + 1) : Math.max(page, counted);
          return (
            <>
              {data.results.length === 0 ? (
                <Notice>{t('parties.noResults')}</Notice>
              ) : (
                <PartiesTable parties={data.results} />
              )}
              <Pager
                label={t('parties.pager')}
                page={page}
                pages={pages}
                busy={query.isPlaceholderData}
                onPage={setPage}
              />
            </>
          );
        }}
      </QueryBoundary>

      {creating && (
        <CreatePartyDialog
          companyId={company.id}
          withContact={can(company.role, 'viewPartyContact')}
          values={draft}
          onChange={setDraft}
          idempotencyKeys={idempotencyKeys}
          onClose={() => setCreating(false)}
          onCreated={(party) => {
            setDraft(EMPTY_PARTY_FORM);
            setCreating(false);
            setCreated(party);
          }}
        />
      )}
    </section>
  );
}
