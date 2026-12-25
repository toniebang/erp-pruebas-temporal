import { ClearFiltersButton } from '../components/ClearFiltersButton';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { LIST_PAGE_SIZE } from '../api/contract';
import {
  contractStatuses,
  employees,
  schedules,
  positionLabel,
  type Employee,
} from '../api/payroll';
import { ContractDialog } from './ContractDialog';
import { asLanguage } from '../i18n/languages';
import { useBusinessToday } from '../format/useBusinessToday';
import { isApiError } from '../api/errors';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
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
import { useFormat } from '../format/useFormat';
import { EmployeeDialog } from './EmployeeDialog';
import { RowMenu } from '../components/RowMenu';
import { VoidEmployeeDialog } from './VoidEmployeeDialog';
import { employeePath } from './links';
import styles from './Employees.module.css';

export function EmployeesPage() {
  const company = useCompany();
  return <Directory key={company.id} companyId={company.id} />;
}

function Directory({ companyId }: { companyId: string }) {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const format = useFormat();
  const [term, setTerm] = useState('');
  const [shift, setShift] = useState('');
  const [page, setPage] = useState(1);
  const [saved, setSaved] = useState<'employee' | 'contract' | 'void' | null>(null);
  const [contract, setContract] = useState<Employee | null>(null);
  const [voiding, setVoiding] = useState<Employee | null>(null);
  const company = useCompany();
  const admin = company.role === 'admin';
  const [status, setStatus] = useState('');
  const [department, setDepartment] = useState('');
  const [ordering, setOrdering] = useState('name');
  const descending = ordering.startsWith('-');
  const sortKey = descending ? ordering.slice(1) : ordering;
  const today = useBusinessToday();
  const [selected, setSelected] = useState<Employee | null | undefined>();
  const search = useDebouncedValue(term.trim(), 300);
  const params = new URLSearchParams({
    page: String(page),
    ordering,
    language: asLanguage(i18n.language),
  });
  if (search && term.trim()) params.set('search', search);
  if (department) params.set('department', department);
  if (shift) params.set('schedule', shift);
  if (status) params.set('status', status);
  const queryString = params.toString();
  const query = useQuery({
    queryKey: ['payroll', companyId, 'list', queryString, today],
    queryFn: ({ signal }) => employees(client, queryString, signal),
    gcTime: 0,
    placeholderData: keepPreviousData,
  });
  if (page > 1 && isApiError(query.error) && query.error.kind === 'notFound') setPage(1);
  const open = (row: Employee | null) => {
    setSaved(null);
    setSelected(row);
  };
  const manage = (row: Employee) => {
    setSaved(null);
    setContract(row);
  };
  const columns: TableColumn<Employee>[] = [
    {
      key: 'code',
      header: t('payroll.code'),
      render: (row) => <span className="num ledger-code">{row.code}</span>,
    },
    {
      key: 'name',
      header: t('payroll.name'),
      render: (row) => (
        <Link className={styles.name} to={employeePath(row.employee_id)}>
          {row.name}
        </Link>
      ),
    },
    { key: 'department', header: t('payroll.department'), render: (row) => row.department },
    {
      key: 'position',
      header: t('payroll.position'),
      render: (row) => positionLabel(row, i18n.language),
    },
    {
      key: 'schedule',
      header: t('payroll.schedule'),
      render: (row) => <Tag>{t(`payroll.${row.schedule}`)}</Tag>,
    },
    {
      key: 'contract',
      header: t('payroll.contract.title'),
      render: (row) => (
        <span className={styles.contract}>
          {t(`payroll.contract.${row.contract_status}`)}
          {row.contract_start && (
            <small>
              {row.inactive_from
                ? format.date(row.inactive_from)
                : row.contract_end
                  ? format.date(row.contract_end)
                  : t('payroll.contract.permanent')}
            </small>
          )}
        </span>
      ),
    },
    {
      key: 'salary',
      header: t('payroll.salary'),
      numeric: true,
      render: (row) => <strong className="num">{format.amount(row.base_salary)}</strong>,
    },
    {
      key: 'actions',
      header: t('payroll.actions'),
      render: (row) => (
        <RowMenu
          label={t('payroll.menu', { name: row.name })}
          items={[
            { label: t('payroll.edit'), icon: 'edit', onSelect: () => open(row) },
            {
              label: t(
                row.contract_status === 'active'
                  ? 'payroll.contract.terminate'
                  : 'payroll.contract.title',
              ),
              icon: 'signedFile',
              onSelect: () => manage(row),
            },
            ...(admin && row.voidable
              ? [
                  {
                    label: t('payroll.void.title'),
                    icon: 'delete' as const,
                    danger: true,
                    onSelect: () => {
                      setSaved(null);
                      setVoiding(row);
                    },
                  },
                ]
              : []),
          ]}
        />
      ),
    },
  ];
  return (
    <section className={styles.page}>
      <ListHeader title={t('nav.employees')} intro={t('payroll.intro')} />
      {saved && (
        <Notice variant="success">
          {saved === 'contract'
            ? t('payroll.contract.saved')
            : saved === 'void'
              ? t('payroll.void.saved')
              : t('payroll.saved')}
        </Notice>
      )}
      <ListBar
        search={
          <ListSearch
            label={t('payroll.search')}
            maxLength={100}
            value={term}
            onChange={(e) => {
              setTerm(e.target.value);
              setPage(1);
            }}
          />
        }

        status={
          query.data &&
          (query.isPlaceholderData ? (
            t('payroll.loading')
          ) : (
            <>
              {t('payroll.contract.count', { count: query.data.count })} ·{' '}
              {t('payroll.contract.total')}{' '}
              <strong className="num">
                {format.amount(query.data.total, { currency: 'XAF', withCurrencyCode: true })}
              </strong>
            </>
          ))
        }
        actions={<AddButton label={t('payroll.add')} onClick={() => open(null)} />}
      >
        <SelectField
          label={t('payroll.department')}
          value={department}
          options={[
            { value: '', label: t('payroll.allDepartments') },
            ...(query.data?.departments ?? []).map((value) => ({ value, label: value })),
          ]}
          onChange={(e) => {
            setDepartment(e.target.value);
            setPage(1);
          }}
        />
        <SelectField
          label={t('payroll.schedule')}
          value={shift}
          options={[
            { value: '', label: t('payroll.all') },
            ...schedules.map((value) => ({ value, label: t(`payroll.${value}`) })),
          ]}
          onChange={(e) => {
            setShift(e.target.value);
            setPage(1);
          }}
        />
        <SelectField
          label={t('payroll.contract.status')}
          value={status}
          options={[
            { value: '', label: t('payroll.contract.all') },
            ...contractStatuses.map((value) => ({ value, label: t(`payroll.contract.${value}`) })),
          ]}
          onChange={(e) => {
            setStatus(e.target.value);
            setPage(1);
          }}
        />
        <ClearFiltersButton
          label={t('payroll.clearFilters')}

          disabled={!term && !status && !shift && !department}
          onClick={() => {
            setTerm('');
            setShift('');
            setStatus('');
            setDepartment('');
            setPage(1);
          }}
        />
      </ListBar>
      <QueryBoundary
        query={query}
        loadingText={t('payroll.loading')}
        errorTitle={t('payroll.error')}
      >
        {(data) => (
          <>
            {data.results.length ? (
              <Table
                caption={t('payroll.caption')}
                hideCaption
                columns={columns}
                sort={{
                  key: sortKey,
                  direction: descending ? 'descending' : 'ascending',
                  onSort: (key) => {
                    setOrdering(key === ordering ? '-' + key : key);
                    setPage(1);
                  },
                }}
                rows={data.results}
                rowKey={(row) => row.employee_id}
              />
            ) : (
              <Notice>{t('payroll.empty')}</Notice>
            )}
            <Pager
              label={t('payroll.caption')}
              page={page}
              pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
              busy={query.isPlaceholderData}
              onPage={setPage}
            />
          </>
        )}
      </QueryBoundary>
      {contract && (
        <ContractDialog
          employee={contract}
          companyId={companyId}
          close={() => setContract(null)}
          saved={() => {
            setContract(null);
            setPage(1);
            setSaved('contract');
          }}
        />
      )}
      {voiding && (
        <VoidEmployeeDialog
          employee={voiding}
          companyId={companyId}
          close={() => setVoiding(null)}
          saved={() => {
            setVoiding(null);
            setPage(1);
            setSaved('void');
          }}
        />
      )}
      {selected !== undefined && (
        <EmployeeDialog
          companyId={companyId}
          employee={selected}
          close={() => setSelected(undefined)}
          saved={() => {
            setSelected(undefined);
            setPage(1);
            setSaved('employee');
          }}
        />
      )}
    </section>
  );
}
