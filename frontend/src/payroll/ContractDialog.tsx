import { DateField } from '../components/DateField';
import { isValidIsoDate } from '../format/today';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import { changeContract, positionLabel, type Employee, type ContractChange } from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { SelectField } from '../components/SelectField';
import { Tag } from '../components/Tag';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { History } from './EmployeeHistory';
import styles from './Employees.module.css';

export function ContractBadge({ employee }: { employee: Employee }) {
  const { t } = useTranslation();
  const status = employee.contract_status;
  return (
    <Tag
      tone={status === 'active' ? 'positive' : status === 'unregistered' ? 'pending' : 'neutral'}
    >
      {t(`payroll.contract.${status}`)}
    </Tag>
  );
}

interface Props {
  employee: Employee;
  companyId: string;
  close: () => void;
  saved: () => void;
}
function nextDay(date: string) {
  const day = new Date(date + 'T00:00:00Z');
  day.setUTCDate(day.getUTCDate() + 1);
  return day.toISOString().slice(0, 10);
}

export function ContractDialog({ employee, companyId, close, saved }: Props) {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const cache = useQueryClient();
  const today = useBusinessToday();
  const format = useFormat();
  const active = employee.contract_status === 'active';
  const rehire =
    employee.contract_status === 'expired' || employee.contract_status === 'terminated';
  const [operation, setOperation] = useState<ContractChange['operation'] | null>(
    active ? null : 'register',
  );
  const [fixed, setFixed] = useState(true);
  const [start, setStart] = useState(rehire ? today : '');
  const [end, setEnd] = useState('');
  const [reason, setReason] = useState('');
  const terminate = operation === 'terminate';
  const minStart = terminate
    ? employee.effective_from
    : (employee.inactive_from ??
      (employee.contract_end ? nextDay(employee.contract_end) : undefined));
  const minEnd =
    operation === 'renew' && employee.contract_end
      ? nextDay(employee.contract_end)
      : isValidIsoDate(start) && start > employee.effective_from
        ? start
        : employee.effective_from;
  const datesValid =
    (operation === 'renew' ||
      (isValidIsoDate(start) && start <= today && (!minStart || start >= minStart))) &&
    (terminate || !fixed || (isValidIsoDate(end) && end >= minEnd));
  const save = useMutation({
    mutationFn: (change: ContractChange) => changeContract(client, employee, change),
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
  const error = isApiError(save.error) ? save.error : null;
  const stale = error && isRecord(error.body) && error.body['code'] === 'version_conflict';
  const label = terminate
    ? 'confirm'
    : operation === 'renew'
      ? 'renew'
      : rehire
        ? 'rehire'
        : 'register';
  return (
    <Dialog
      icon="signedFile"
      title={t('payroll.contract.title') + ' · ' + employee.name}
      wide
      busy={save.isPending}
      onClose={close}
    >
      <form
        className={styles.form}
        autoComplete="off"
        onSubmit={(e) => {
          e.preventDefault();
          if (!operation || !datesValid || save.isPending || stale) return;
          if (operation === 'terminate') save.mutate({ operation, start, reason });
          else if (operation === 'renew') save.mutate({ operation, end: fixed ? end : null });
          else save.mutate({ operation, start, end: fixed ? end : null });
        }}
      >
        <div className={styles.contractInfo}>
          <div className={styles.summary}>
            <strong>
              {employee.code} · {positionLabel(employee, i18n.language)}
            </strong>
            <ContractBadge employee={employee} />
          </div>
          <div className={styles.summary}>
            <span>
              {employee.department} · {t(`payroll.${employee.schedule}`)}
            </span>
            <strong>
              {format.amount(employee.base_salary, { currency: 'XAF', withCurrencyCode: true })}
            </strong>
          </div>
          {employee.contract_start && (
            <div>
              {format.date(employee.contract_start)} –{' '}
              {employee.contract_end
                ? format.date(employee.contract_end)
                : t('payroll.contract.permanent')}
            </div>
          )}
          {employee.inactive_from && (
            <div>
              {t('payroll.contract.terminated')} · {format.date(employee.inactive_from)} ·{' '}
              {employee.exit_reason}
            </div>
          )}
        </div>
        {save.isError &&
          (stale ? (
            <Notice variant="warning">{t('payroll.stale')}</Notice>
          ) : error?.kind === 'validation' ? (
            <Notice variant="error">{t('payroll.contract.dates')}</Notice>
          ) : (
            <ApiErrorNotice error={save.error} />
          ))}
        {active && !operation && (
          <div className={styles.actions}>
            <Button
              onClick={() => {
                setStart(today);
                setOperation('terminate');
              }}
            >
              {t('payroll.contract.terminate')}
            </Button>
            {employee.contract_end && (
              <Button variant="primary" onClick={() => setOperation('renew')}>
                {t('payroll.contract.renew')}
              </Button>
            )}
          </div>
        )}
        {operation && (
          <>
            {terminate && <Notice variant="warning">{t('payroll.contract.warning')}</Notice>}
            {rehire && <Notice>{t('payroll.contract.carry')}</Notice>}
            <fieldset className={styles.grid} disabled={save.isPending || !!stale}>
              {operation !== 'renew' && (
                <DateField
                  label={t(terminate ? 'payroll.contract.inactive' : 'payroll.contract.start')}
                  value={start}
                  min={minStart}
                  max={today}
                  required
                  onChange={setStart}
                />
              )}
              {terminate ? (
                <Field
                  required
                  maxLength={200}
                  label={t('payroll.contract.reason')}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              ) : (
                <>
                  <SelectField
                    label={t('payroll.contract.type')}
                    value={fixed ? 'fixed' : 'permanent'}
                    onChange={(e) => setFixed(e.target.value === 'fixed')}
                    options={(['fixed', 'permanent'] as const).map((value) => ({
                      value,
                      label: t(`payroll.contract.${value}`),
                    }))}
                  />
                  {fixed && (
                    <DateField
                      required

                      label={t('payroll.contract.end')}
                      min={minEnd}
                      value={end}
                      hint={operation === 'renew' ? t('payroll.contract.extend') : undefined}
                      onChange={setEnd}
                    />
                  )}
                </>
              )}
            </fieldset>
          </>
        )}
        <History employee={employee} companyId={companyId} />
        <DialogActions>
          <DialogCancel disabled={save.isPending} onClick={close}>
            {t(operation ? 'common.cancel' : 'common.close')}
          </DialogCancel>
          {operation && (
            <Button
              type="submit"
              variant="primary"
              disabled={!datesValid || save.isPending || !!stale || (terminate && !reason.trim())}
            >
              {t(`payroll.contract.${label}`)}
            </Button>
          )}
        </DialogActions>
      </form>
    </Dialog>
  );
}
