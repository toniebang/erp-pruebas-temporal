import { useVacationBalance } from './useVacationBalance';
import { DateField } from '../components/DateField';
import { DatePair } from '../components/DatePair';
import { isValidIsoDate } from '../format/today';
import { ClearFiltersButton } from '../components/ClearFiltersButton';
import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  incidents,
  kinds,
  statuses,
  unit,
  saveIncident,
  type Incident,
  type Kind,
  type Decision,
} from '../api/incidents';
import { EmployeePicker } from './EmployeePicker';
import { LIST_PAGE_SIZE } from '../api/contract';
import { useCompany } from '../company/useCompany';
import { useServices } from '../app/servicesContext';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Field } from '../components/Field';
import { Icon, type IconName } from '../components/Icon';
import { useLeave } from '../components/leaveGuard';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { ListSearch } from '../components/ListSearch';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { Table, type TableColumn } from '../components/Table';
import { Tag } from '../components/Tag';
import { useDebouncedValue } from '../components/useDebouncedValue';
import styles from './Employees.module.css';

function useLabels() {
  const { t } = useTranslation();
  const fmt = useFormat();
  const dates = (r: Incident) =>
    fmt.date(r.start) + (r.start === r.end ? '' : ' – ' + fmt.date(r.end));
  const value = (r: Incident) =>
    r.amount
      ? fmt.amount(r.amount) + ' XAF'
      : r.hours
        ? new Intl.NumberFormat(fmt.locale).format(Number(r.hours)) + ' h'
        : '—';
  const types = kinds.map((value) => ({ value, label: t(`incidents.${value}`) }));
  const tag = (r: Incident) => (
    <Tag
      tone={r.status === 'approved' ? 'positive' : r.status === 'pending' ? 'pending' : 'neutral'}
    >
      {t(`incidents.${r.status}`)}
    </Tag>
  );
  return { t, fmt, dates, value, types, tag };
}

export function IncidentsPage() {
  const company = useCompany();
  return <Register key={company.id} company={company.id} />;
}
const empty = { search: '', kind: '', status: '', since: '', until: '' };
function Register({ company }: { company: string }) {
  const { t, dates, value, types, tag } = useLabels();
  const { client } = useServices();
  const [filters, setFilters] = useState(empty);
  const [page, setPage] = useState(1);
  const [selected, select] = useState<Incident | null | undefined>();
  const [saved, setSaved] = useState(false);
  const search = useDebouncedValue(filters.search.trim(), 300);
  const filter = (key: keyof typeof empty, v: string) => {
    setFilters({ ...filters, [key]: v });
    setPage(1);
    setSaved(false);
  };
  const params = new URLSearchParams({ page: String(page) });
  for (const [key, val] of Object.entries({ ...filters, search })) if (val) params.set(key, val);
  const queryString = params.toString();
  const incomplete = [filters.since, filters.until].some(
    (date) => date !== '' && !isValidIsoDate(date),
  );
  const invalid = !!filters.until && filters.since > filters.until;
  const query = useQuery({
    queryKey: ['payroll', company, 'incidents', queryString],
    queryFn: ({ signal }) => incidents(client, queryString, signal),
    gcTime: 0,
    enabled: !incomplete && !invalid,
  });
  const open = (row: Incident | null) => {
    setSaved(false);
    select(row);
  };
  const columns: TableColumn<Incident>[] = [
    {
      key: 'employee',
      header: t('incidents.employee'),
      render: (r) => (
        <div className={styles.contract}>
          <button type="button" className={styles.name} onClick={() => open(r)}>
            {r.name}
          </button>
          <small>{r.code}</small>
        </div>
      ),
    },
    { key: 'kind', header: t('incidents.kind'), render: (r) => t(`incidents.${r.kind}`) },
    { key: 'dates', header: t('incidents.dates'), render: dates },
    { key: 'value', header: t('incidents.value'), numeric: true, render: value },
    { key: 'status', header: t('incidents.status'), render: tag },
  ];
  return (
    <section className={styles.page}>
      <ListHeader title={t('nav.incidents')} intro={t('incidents.intro')} />
      {saved && <Notice variant="success">{t('incidents.saved')}</Notice>}
      <ListBar
        search={
          <ListSearch
            label={t('incidents.search')}
            maxLength={100}
            value={filters.search}
            onChange={(e) => filter('search', e.target.value)}
          />
        }

        status={t('incidents.count', { count: query.data?.count ?? 0 })}
        actions={<AddButton label={t('incidents.add')} onClick={() => open(null)} />}
      >
        <SelectField
          label={t('incidents.kind')}
          value={filters.kind}
          options={[{ value: '', label: t('incidents.allKinds') }, ...types]}
          onChange={(e) => filter('kind', e.target.value)}
        />
        <SelectField
          label={t('incidents.status')}
          value={filters.status}
          options={[
            { value: '', label: t('incidents.allStatuses') },
            ...statuses.map((value) => ({ value, label: t(`incidents.${value}`) })),
          ]}
          onChange={(e) => filter('status', e.target.value)}
        />
        <DatePair>
          <DateField
            label={t('incidents.since')}
            value={filters.since}
            onChange={(date) => filter('since', date)}
          />
          <DateField
            label={t('incidents.until')}
            min={isValidIsoDate(filters.since) ? filters.since : undefined}
            value={filters.until}
            onChange={(date) => filter('until', date)}
          />
        </DatePair>
        <ClearFiltersButton
          disabled={!Object.values(filters).some(Boolean)}
          label={t('payroll.clearFilters')}
          onClick={() => {
            setPage(1);
            setFilters(empty);
          }}
        />
      </ListBar>
      {incomplete ? null : invalid ? (
        <Notice variant="warning">{t('incidents.invalid')}</Notice>
      ) : (
        <QueryBoundary
          query={query}
          loadingText={t('incidents.loading')}
          errorTitle={t('incidents.error')}
        >
          {(data) => (
            <>
              {data.results.length ? (
                <Table
                  caption={t('nav.incidents')}
                  hideCaption
                  columns={columns}
                  rows={data.results}
                  rowKey={(r) => r.id}
                />
              ) : (
                <Notice>{t('incidents.empty')}</Notice>
              )}
              <Pager
                label={t('nav.incidents')}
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
        <IncidentDialog
          company={company}
          row={selected}
          close={() => select(undefined)}
          saved={() => {
            if (selected === null) setFilters(empty);
            select(undefined);
            setPage(1);
            setSaved(true);
          }}
        />
      )}
    </section>
  );
}

function History({ company, id }: { company: string; id: string }) {
  const { t, fmt, dates, value, tag } = useLabels();
  const { client } = useServices();
  const [page, setPage] = useState(1);
  const query = useQuery({
    queryKey: ['payroll', company, 'incidentHistory', id, page],
    queryFn: ({ signal }) => incidents(client, 'page=' + String(page), signal, id),
    gcTime: 0,
  });
  return (
    <details className={styles.history}>
      <summary>{t('payroll.history')}</summary>
      <QueryBoundary
        query={query}
        loadingText={t('incidents.loading')}
        errorTitle={t('incidents.error')}
      >
        {(data) => (
          <>
            {data.results.map((r) => (
              <div key={r.version} className={styles.revision}>
                <strong>
                  {fmt.dateTime(r.created)} · {r.author}
                </strong>
                {tag(r)}
                <span>
                  {t(`incidents.${r.kind}`)} · {dates(r)} · {value(r)}
                </span>
                {r.note && <span>{r.note}</span>}
                {r.reason && (
                  <span>
                    {t('incidents.reason')} · {r.reason}
                  </span>
                )}
              </div>
            ))}
            <Pager
              label={t('payroll.history')}
              page={page}
              pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
              busy={query.isFetching}
              onPage={setPage}
            />
          </>
        )}
      </QueryBoundary>
    </details>
  );
}

const actionIcons = {
  edit: 'edit',
  cancelled: 'cancelEvent',
  rejected: 'reject',
  approved: 'confirmed',
} as const;

function IncidentAction({
  label,
  icon,
  onClick,
  disabled = false,
}: {
  label: string;
  icon: IconName;
  onClick: () => void;
  disabled?: boolean;
}) {
  const leave = useLeave();
  return (
    <button
      type="button"
      className={styles.incidentAction}
      data-icon={icon}
      title={label}
      aria-label={label}
      onClick={() => leave(onClick)}
      disabled={disabled}
    >
      <Icon name={icon} size={19} />
    </button>
  );
}

function IncidentDialog({
  company,
  row,
  close,
  saved,
}: {
  company: string;
  row: Incident | null;
  close: () => void;
  saved: () => void;
}) {
  const { t, types, dates, value, tag } = useLabels();
  const today = useBusinessToday();
  const { client } = useServices();
  const cache = useQueryClient();
  const [employee, choose] = useState(row?.employee ?? '');
  const [kind, setKind] = useState<Kind>(row?.kind ?? 'day_overtime');
  const [start, setStart] = useState(row?.start ?? today);
  const [end, setEnd] = useState(row?.end ?? today);
  const [qty, setQty] = useState(row?.hours ?? row?.amount ?? '');
  const [note, setNote] = useState(row?.note ?? '');
  const [reason, setReason] = useState('');
  const [mode, setMode] = useState<'view' | 'edit' | Decision>(row ? 'view' : 'edit');
  const [days, setDays] = useState('');
  const approving = mode === 'approved' && row?.kind === 'vacation';
  const balance = useVacationBalance(company, employee, 1, approving);
  const maxDays = approving
    ? Math.min(
        9999,
        (Date.parse(row.end) - Date.parse(row.start)) / 86400000 + 1,
        balance.data?.balance ?? 0,
      )
    : 0;
  const validDays =
    !approving ||
    (!balance.isError &&
      !balance.isFetching &&
      Number.isInteger(Number(days)) &&
      Number(days) > 0 &&
      Number(days) <= maxDays);
  const measure = unit(kind);
  const edit = mode === 'edit';
  const datesValid =
    !edit ||
    (isValidIsoDate(start) && (measure !== 'dates' || (isValidIsoDate(end) && end >= start)));
  const save = useMutation({
    retry: false,
    gcTime: 0,
    mutationFn: async () => {
      if (mode === 'view') return;
      return saveIncident(
        client,
        row,
        employee,
        mode === 'edit'
          ? {
              kind,
              start,
              end: measure === 'dates' ? end : start,
              note,
              ...(measure === 'hours'
                ? { hours: qty }
                : measure === 'amount'
                  ? { amount: qty }
                  : {}),
            }
          : { status: mode, reason, ...(approving ? { days: Number(days) } : {}) },
      );
    },
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: ['payroll', company, 'incidents'] });
      saved();
    },
    onError: () => {
      void cache.invalidateQueries({ queryKey: ['payroll', company] });
    },
  });
  const change = (action: typeof mode) => {
    if (action === 'edit' && row) {
      setKind(row.kind);
      setStart(row.start);
      setEnd(row.end);
      setQty(row.hours ?? row.amount ?? '');
      setNote(row.note);
    }
    save.reset();
    setReason('');
    setDays('');
    setMode(action);
  };
  const pending = row?.status === 'pending';
  const needsReason = mode === 'rejected' || mode === 'cancelled';
  return (
    <Dialog
      icon="calendar"
      wide
      title={row ? row.name + ' · ' + row.code : t('incidents.add')}
      onClose={close}
      busy={save.isPending}
    >
      <form
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          if (mode !== 'view' && validDays && datesValid && !save.isPending && employee)
            save.mutate();
        }}
      >
        {save.isError && <ApiErrorNotice error={save.error} omitFieldErrors={false} />}
        {!row && (
          <EmployeePicker
            disabled={save.isPending}
            company={company}
            employee={employee}
            choose={choose}
          />
        )}
        {edit ? (
          <fieldset className={styles.grid} disabled={save.isPending}>
            <SelectField
              label={t('incidents.kind')}
              options={types}
              value={kind}
              onChange={(e) => {
                const next = kinds.find((k) => k === e.target.value);
                if (next) {
                  setKind(next);
                  setQty('');
                }
              }}
            />
            <DateField
              label={t('incidents.since')}
              required
              value={start}
              onChange={(date) => {
                setStart(date);
                if (isValidIsoDate(date) && isValidIsoDate(end) && end < date) setEnd(date);
              }}
            />
            {measure === 'dates' ? (
              <DateField
                required
                label={t('incidents.until')}
                min={isValidIsoDate(start) ? start : undefined}
                value={end}
                onChange={setEnd}
              />
            ) : (
              <Field
                required
                type="number"
                label={t(`incidents.${measure}`)}
                min={measure === 'hours' ? '0.01' : '1'}
                step={measure === 'hours' ? '0.01' : '1'}
                max={measure === 'hours' ? '24' : '99999999999999'}
                value={qty}
                onChange={(e) => setQty(e.target.value)}
              />
            )}
            <Field
              label={t('incidents.note')}
              maxLength={250}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </fieldset>
        ) : (
          row && (
            <>
              <div className={styles.summary}>
                <strong>{t(`incidents.${row.kind}`)}</strong>
                {tag(row)}
                <span>{dates(row)}</span>
                <strong>{value(row)}</strong>
              </div>
              {row.note && <p>{row.note}</p>}
              {row.reason && (
                <p>
                  {t('incidents.reason')} · {row.reason}
                </p>
              )}
              {approving && (
                <QueryBoundary
                  query={balance}
                  loadingText={t('vacations.loading')}
                  errorTitle={t('vacations.error')}
                >
                  {(data) => (
                    <>
                      <strong>{t('vacations.available', { count: data.balance })}</strong>
                      {maxDays > 0 ? (
                        <Field
                          label={t('vacations.confirm')}
                          type="number"
                          required
                          min={1}
                          step={1}
                          max={maxDays}
                          value={days}
                          onChange={(e) => setDays(e.target.value)}
                          hint={
                            validDays
                              ? t('vacations.after', { count: data.balance - Number(days) })
                              : t('vacations.limit', { count: maxDays })
                          }
                        />
                      ) : (
                        <Notice variant="warning">{t('vacations.initial')}</Notice>
                      )}
                    </>
                  )}
                </QueryBoundary>
              )}
              {mode !== 'view' && (
                <Field
                  label={t('incidents.reason')}
                  required={needsReason}
                  maxLength={250}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              )}
            </>
          )
        )}
        {mode === 'view' && row?.own && pending && <Notice>{t('incidents.ownNotice')}</Notice>}
        {row && <History company={company} id={row.id} />}
        <div className={styles.incidentActions}>
          <IncidentAction
            icon="close"
            label={t(mode === 'view' ? 'common.close' : 'common.cancel')}
            disabled={save.isPending}
            onClick={() => (row && mode !== 'view' ? change('view') : close())}
          />
          {mode === 'view' ? (
            <>
              {pending && (
                <IncidentAction
                  icon={actionIcons.edit}
                  label={t('incidents.edit')}
                  onClick={() => change('edit')}
                />
              )}
              {(pending || row?.status === 'approved') && (
                <IncidentAction
                  icon={actionIcons.cancelled}
                  label={t('incidents.cancelledAction')}
                  onClick={() => change('cancelled')}
                />
              )}
              {pending && (
                <>
                  <IncidentAction
                    icon={actionIcons.rejected}
                    label={t('incidents.rejectedAction')}
                    onClick={() => change('rejected')}
                  />
                  {!row.own && (
                    <IncidentAction
                      icon={actionIcons.approved}
                      label={t('incidents.approvedAction')}
                      onClick={() => change('approved')}
                    />
                  )}
                </>
              )}
            </>
          ) : (
            <Button
              type="submit"
              variant="primary"
              disabled={
                !validDays ||
                !datesValid ||
                !employee ||
                save.isPending ||
                (needsReason && !reason.trim())
              }
            >
              <Icon name={mode === 'edit' ? 'save' : actionIcons[mode]} size={16} />
              {mode === 'edit'
                ? t(row ? 'payroll.save' : 'incidents.create')
                : t(`incidents.${mode}Confirm`)}
            </Button>
          )}
        </div>
      </form>
    </Dialog>
  );
}
