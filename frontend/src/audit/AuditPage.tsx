import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  AUDIT_AREAS,
  type AuditQuery,
  type AuditRecord,
  fetchAuditLog,
  fetchAuditPeople,
  SYSTEM_PERSON,
} from '../api/audit';
import { LIST_PAGE_SIZE } from '../api/contract';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ClearFiltersButton } from '../components/ClearFiltersButton';
import { DateField } from '../components/DateField';
import { DatePair } from '../components/DatePair';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { Table, type TableColumn } from '../components/Table';
import { useDebouncedValue } from '../components/useDebouncedValue';
import { queryKeys } from '../data/queryKeys';
import { isValidIsoDate } from '../format/today';
import { useFormat } from '../format/useFormat';
import styles from './Audit.module.css';
import { splitChanges } from './auditChanges';
import { AuditDetail } from './AuditDetail';
import { useAuditText } from './useAuditText';

type Filters = Omit<AuditQuery, 'page'>;
const EMPTY: Filters = { area: '', person: '', dateFrom: '', dateTo: '', search: '' };
/** Campos que se nombran en la lista; el resto se ve al abrir el registro. */
const SHOWN_FIELDS = 3;

/**
 * «Auditoría» (D-269, solo administradores): quién hizo qué y cuándo en toda la empresa.
 * Solo lectura: los registros no se pueden cambiar ni borrar.
 */
export function AuditPage() {
  const company = useCompany();
  return <AuditLog key={company.id} companyId={company.id} />;
}

function AuditLog({ companyId }: { companyId: string }) {
  const { t } = useTranslation();
  const format = useFormat();
  const text = useAuditText();
  const { client } = useServices();
  const [filters, setFilters] = useState(EMPTY);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<AuditRecord | null>(null);

  const change = (next: Partial<Filters>) => {
    setFilters({ ...filters, ...next });
    setPage(1);
  };
  const incomplete = [filters.dateFrom, filters.dateTo].some(
    (date) => date !== '' && !isValidIsoDate(date),
  );
  const reversed = filters.dateTo !== '' && filters.dateFrom > filters.dateTo;
  const search = useDebouncedValue(filters.search.trim(), 300);
  const query: AuditQuery = { ...filters, search, page };
  const log = useQuery({
    queryKey: queryKeys.auditLog(companyId, query),
    queryFn: ({ signal }) => fetchAuditLog(client, query, signal),
    // Datos de personas y nóminas: no se guardan al salir, y al volver se pide lo último.
    gcTime: 0,
    enabled: !incomplete && !reversed,
  });
  const people = useQuery({
    queryKey: queryKeys.auditPeople(companyId),
    queryFn: ({ signal }) => fetchAuditPeople(client, signal),
    gcTime: 0,
  });

  const changedFields = (record: AuditRecord) => {
    const names = splitChanges(record, text.known).changed.map((item) => text.field(item.key));
    if (names.length === 0) return <span className={styles.muted}>—</span>;
    const more = names.length - SHOWN_FIELDS;
    return (
      names.slice(0, SHOWN_FIELDS).join(', ') + (more > 0 ? ` ${t('audit.more', { n: more })}` : '')
    );
  };

  const columns: TableColumn<AuditRecord>[] = [
    {
      key: 'date',
      header: t('audit.date'),
      render: (record) => (
        <time className={styles.date} dateTime={record.createdAt}>
          {format.dateTime(record.createdAt)}
        </time>
      ),
    },
    {
      key: 'person',
      header: t('audit.person'),
      render: (record) => (
        <bdi className={record.user ? undefined : styles.muted}>{text.person(record)}</bdi>
      ),
    },
    {
      key: 'movement',
      header: t('audit.movement'),
      render: (record) => (
        <div className={styles.movement}>
          <button
            type="button"
            aria-haspopup="dialog"
            aria-label={[text.kind(record), text.reference(record), text.action(record)]
              .filter(Boolean)
              .join(', ')}
            onClick={() => setSelected(record)}
          >
            {text.kind(record)}
          </button>
          <small data-action={record.action}>{text.action(record)}</small>
        </div>
      ),
    },
    {
      key: 'reference',
      header: t('audit.reference'),
      render: (record) => {
        const reference = text.reference(record);
        return reference ? <bdi>{reference}</bdi> : <span className={styles.muted}>—</span>;
      },
    },
    { key: 'changes', header: t('audit.changed'), render: changedFields },
  ];

  const filtered = Object.values(filters).some(Boolean);
  return (
    <section className={styles.page} data-wide-page="">
      <ListHeader title={t('nav.audit')} intro={t('audit.intro')} />
      <ListBar
        search={
          <ListSearch
            label={t('audit.search')}
            maxLength={200}
            value={filters.search}
            onChange={(event) => change({ search: event.target.value })}
          />
        }
        status={log.data && t('audit.count', { count: log.data.count })}
      >
        <SelectField
          label={t('audit.area')}
          value={filters.area}
          options={[
            { value: '', label: t('audit.allAreas') },
            ...AUDIT_AREAS.map((value) => ({ value, label: text.area(value) })),
          ]}
          onChange={(event) => change({ area: event.target.value as Filters['area'] })}
        />
        <SelectField
          label={t('audit.person')}
          value={filters.person}
          error={people.isError ? t('audit.peopleError') : undefined}
          options={[
            { value: '', label: t('audit.everyone') },
            ...(people.data ?? []).map((person) => ({
              value: person.id,
              label: text.personName(person),
            })),
            { value: SYSTEM_PERSON, label: t('audit.system') },
          ]}
          onChange={(event) => change({ person: event.target.value })}
        />
        <DatePair>
          <DateField
            label={t('audit.since')}
            value={filters.dateFrom}
            onChange={(dateFrom) => change({ dateFrom })}
          />
          <DateField
            label={t('audit.until')}
            min={isValidIsoDate(filters.dateFrom) ? filters.dateFrom : undefined}
            value={filters.dateTo}
            onChange={(dateTo) => change({ dateTo })}
          />
        </DatePair>
        <ClearFiltersButton
          disabled={!filtered}
          label={t('payroll.clearFilters')}
          onClick={() => change(EMPTY)}
        />
      </ListBar>
      {incomplete ? null : reversed ? (
        <Notice variant="warning">{t('audit.invalid')}</Notice>
      ) : (
        <QueryBoundary query={log} loadingText={t('audit.loading')} errorTitle={t('audit.error')}>
          {(data) => (
            <>
              {data.results.length > 0 ? (
                <Table
                  caption={t('nav.audit')}
                  hideCaption
                  columns={columns}
                  rows={data.results}
                  rowKey={(record) => record.id}
                />
              ) : (
                <Notice>{filtered ? t('audit.noMatches') : t('audit.empty')}</Notice>
              )}
              <Pager
                label={t('audit.pager')}
                page={page}
                pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
                busy={log.isFetching}
                onPage={setPage}
              />
            </>
          )}
        </QueryBoundary>
      )}
      {selected && <AuditDetail record={selected} onClose={() => setSelected(null)} />}
    </section>
  );
}
