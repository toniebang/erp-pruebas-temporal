import { VacationDialog } from './VacationDialog';
import { DateField } from '../components/DateField';
import { isValidIsoDate } from '../format/today';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { LIST_PAGE_SIZE, isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import {
  history,
  positionLabel,
  saveEmployee,
  schedules,
  type Employee,
  type EmployeeInput,
} from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { Pager } from '../components/Pager';
import { QueryBoundary } from '../components/QueryBoundary';
import { SelectField } from '../components/SelectField';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import styles from './Employees.module.css';

interface Props {
  companyId: string;
  employee: Employee | null;
  close: () => void;
  saved: () => void;
  manage: (row: Employee) => void;
}

const events = {
  conditions: 'conditions',
  register: 'registered',
  renew: 'renewed',
  terminate: 'ended',
  rehire: 'rehired',
} as const;
export function History({ employee, companyId }: { employee: Employee; companyId: string }) {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const format = useFormat();
  const [page, setPage] = useState(1);
  const query = useQuery({
    queryKey: ['payroll', companyId, 'history', employee.employee_id, page],
    queryFn: ({ signal }) => history(client, employee, page, signal),
    gcTime: 0,
  });
  return (
    <details className={styles.history}>
      <summary>{t('payroll.history')}</summary>
      <QueryBoundary
        query={query}
        loadingText={t('payroll.loading')}
        errorTitle={t('payroll.error')}
      >
        {(data) => (
          <>
            {data.results.map((row) => (
              <div className={styles.revision} key={row.version}>
                <span>
                  {format.date(row.effective_from)} · {t(`payroll.contract.${events[row.event]}`)}
                  {row.contract_start && (
                    <>
                      <br />
                      {format.date(row.contract_start)} –{' '}
                      {row.contract_end
                        ? format.date(row.contract_end)
                        : t('payroll.contract.permanent')}
                    </>
                  )}
                  {row.inactive_from && (
                    <>
                      <br />
                      {t('payroll.contract.terminated')} · {format.date(row.inactive_from)} ·{' '}
                      {row.exit_reason}
                    </>
                  )}
                </span>
                <span>
                  {row.name} · {positionLabel(row, i18n.language)}
                  <br />
                  {row.department} · {t(`payroll.${row.schedule}`)}
                </span>
                <strong className="num">
                  {format.amount(row.base_salary, { currency: 'XAF', withCurrencyCode: true })}
                </strong>
              </div>
            ))}
            <Pager
              label={t('payroll.history')}
              page={page}
              pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
              onPage={setPage}
            />
          </>
        )}
      </QueryBoundary>
    </details>
  );
}

export function EmployeeDialog({ companyId, employee, close, saved, manage }: Props) {
  const format = useFormat();
  const inactive =
    employee?.contract_status === 'expired' || employee?.contract_status === 'terminated';
  const { t, i18n } = useTranslation();
  const originalLabel = employee ? positionLabel(employee, i18n.language) : '';
  const { client } = useServices();
  const cache = useQueryClient();
  const today = useBusinessToday();
  const [vacations, setVacations] = useState(false);
  const [draft, setDraft] = useState<EmployeeInput>({
    code: employee?.code ?? '',
    name: employee?.name ?? '',
    position: employee?.position ?? '',
    department: employee?.department ?? '',
    schedule: employee?.schedule ?? 'day',
    base_salary: employee?.base_salary ?? '',
    effective_from: today,
  });
  const save = useMutation({
    mutationFn: () => saveEmployee(client, draft, employee),
    retry: false,
    gcTime: 0,
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: ['payroll', companyId] });
      saved();
    },
    onError: () => {
      void cache.invalidateQueries({ queryKey: ['payroll', companyId] });
    },
  });
  const errors = isApiError(save.error) && isRecord(save.error.body) ? save.error.body : null;
  const stale = errors?.['code'] === 'version_conflict';
  const dateValid =
    isValidIsoDate(draft.effective_from) &&
    draft.effective_from <= today &&
    (!employee || draft.effective_from >= employee.effective_from);
  const unchanged =
    employee !== null &&
    (Object.keys(draft) as (keyof EmployeeInput)[]).every(
      (key) => key === 'effective_from' || draft[key] === employee[key],
    );
  const bind = (key: keyof EmployeeInput) => ({
    value: draft[key],
    onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
      setDraft({ ...draft, [key]: e.target.value }),
  });
  if (vacations && employee)
    return (
      <VacationDialog company={companyId} employee={employee} close={() => setVacations(false)} />
    );
  return (
    <Dialog
      icon="employees"
      title={employee ? t('payroll.detail') : t('payroll.add')}
      wide
      onClose={close}
      busy={save.isPending}
    >
      <form
        autoComplete="off"
        className={styles.form}
        onSubmit={(e) => {
          e.preventDefault();
          if (dateValid && !inactive && !save.isPending && !stale && !unchanged) save.mutate();
        }}
      >
        {save.isError &&
          (stale ? (
            <Notice variant="warning">{t('payroll.stale')}</Notice>
          ) : errors?.['code'] ? (
            <Notice variant="error">{t('payroll.duplicate')}</Notice>
          ) : (
            <ApiErrorNotice error={save.error} />
          ))}
        {employee && (
          <div className={styles.summary}>
            <span>
              {t(`payroll.contract.${employee.contract_status}`)} · {t('payroll.date')}{' '}
              {format.date(employee.effective_from)}
            </span>
            <Button disabled={!unchanged || save.isPending} onClick={() => setVacations(true)}>
              {t('vacations.title')}
            </Button>
            <Button disabled={!unchanged || save.isPending} onClick={() => manage(employee)}>
              {t('payroll.contract.title')}
            </Button>
          </div>
        )}
        <fieldset disabled={inactive || save.isPending} className={styles.grid}>
          <Field required label={t('payroll.name')} maxLength={150} {...bind('name')} />
          <Field
            required
            label={t('payroll.code')}
            maxLength={20}
            readOnly={!!employee}
            pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]{0,19}"
            hint={employee ? undefined : t('payroll.hint')}
            {...bind('code')}
          />
          <Field
            required
            label={t('payroll.position')}
            maxLength={120}
            value={
              employee && draft.position === employee.position ? originalLabel : draft.position
            }
            onChange={(e) => {
              const value = e.target.value;
              setDraft({
                ...draft,
                position: employee && value === originalLabel ? employee.position : value,
              });
            }}
          />
          <Field required label={t('payroll.department')} maxLength={100} {...bind('department')} />
          <SelectField
            label={t('payroll.schedule')}
            value={draft.schedule}
            options={schedules.map((value) => ({ value, label: t(`payroll.${value}`) }))}
            onChange={(e) => {
              const schedule = schedules.find((s) => s === e.target.value);
              if (schedule) setDraft({ ...draft, schedule });
            }}
          />
          <Field
            required
            label={t('payroll.salary')}
            inputMode="numeric"
            pattern="[0-9]+"
            maxLength={14}
            {...bind('base_salary')}
          />
          <DateField
            required
            label={t('payroll.date')}

            min={employee?.effective_from}
            max={today}
            value={draft.effective_from}
            onChange={(effective_from) => setDraft({ ...draft, effective_from })}
            disabled={inactive || save.isPending}
          />
        </fieldset>
        {employee && <History employee={employee} companyId={companyId} />}
        <div className={styles.actions}>
          <Button disabled={save.isPending} type="button" onClick={close}>
            {t('common.cancel')}
          </Button>
          <Button
            type="submit"
            variant="primary"
            disabled={!dateValid || inactive || save.isPending || stale || unchanged}
          >
            {employee ? t('payroll.save') : t('payroll.create')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
