import { DateField } from '../components/DateField';
import { isValidIsoDate } from '../format/today';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import {
  positionLabel,
  saveEmployee,
  schedules,
  type Employee,
  type EmployeeInput,
} from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { SelectField } from '../components/SelectField';
import { useBusinessToday } from '../format/useBusinessToday';
import styles from './Employees.module.css';

interface Props {
  companyId: string;
  employee: Employee | null;
  close: () => void;
  saved: () => void;
}

export function EmployeeDialog({ companyId, employee, close, saved }: Props) {
  const inactive =
    employee?.contract_status === 'expired' || employee?.contract_status === 'terminated';
  const { t, i18n } = useTranslation();
  const originalLabel = employee ? positionLabel(employee, i18n.language) : '';
  const { client } = useServices();
  const cache = useQueryClient();
  const today = useBusinessToday();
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
  return (
    <Dialog
      icon="employees"
      title={employee ? t('payroll.edit') + ' · ' + employee.name : t('payroll.add')}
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
        {inactive && <Notice>{t('payroll.inactive')}</Notice>}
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
        <div className={styles.actions}>
          <DialogCancel disabled={save.isPending} type="button" onClick={close}>
            {t('common.cancel')}
          </DialogCancel>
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
