import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { LIST_PAGE_SIZE } from '../api/contract';
import { useVacationBalance } from './useVacationBalance';
import { adjustBalance } from '../api/vacations';
import type { Employee } from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { useFormat } from '../format/useFormat';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Notice } from '../components/Notice';
import { QueryBoundary } from '../components/QueryBoundary';
import { Pager } from '../components/Pager';
import styles from './Employees.module.css';

export function VacationDialog({
  company,
  employee,
  close,
}: {
  company: string;
  employee: Employee;
  close: () => void;
}) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const { client } = useServices();
  const cache = useQueryClient();
  const [page, setPage] = useState(1);
  const [days, setDays] = useState('');
  const [reason, setReason] = useState('');
  const id = employee.employee_id;
  const query = useVacationBalance(company, id, page);
  const refresh = () =>
    cache.invalidateQueries({ queryKey: ['payroll', company, 'vacations', id] });
  const save = useMutation({
    mutationFn: (version: number) =>
      adjustBalance(client, id, version, Number(days), reason.trim()),
    gcTime: 0,
    retry: false,
    onSuccess: async () => {
      setDays('');
      setReason('');
      setPage(1);
      await refresh();
    },
    onError: async () => {
      await refresh();
    },
  });
  return (
    <Dialog
      icon="calendar"
      wide
      busy={save.isPending}
      onClose={close}
      title={t('vacations.title') + ' · ' + employee.name + ' · ' + employee.code}
    >
      <QueryBoundary
        query={query}
        loadingText={t('vacations.loading')}
        errorTitle={t('vacations.error')}
      >
        {(data) => {
          const valid =
            Number.isInteger(Number(days)) &&
            Number(days) !== 0 &&
            data.balance + Number(days) >= 0 &&
            !!reason.trim() &&
            !save.isPending &&
            !query.isFetching;
          return (
            <form
              className={styles.form}
              onSubmit={(e) => {
                e.preventDefault();
                if (valid) save.mutate(data.version);
              }}
            >
              <div className={styles.contractInfo}>
                <strong>{t('vacations.available', { count: data.balance })}</strong>
                {days && Number.isInteger(Number(days)) && (
                  <span>{t('vacations.after', { count: data.balance + Number(days) })}</span>
                )}
              </div>
              {save.isError && <ApiErrorNotice error={save.error} omitFieldErrors={false} />}
              {save.isSuccess && !days && !reason && (
                <Notice variant="success">{t('vacations.saved')}</Notice>
              )}
              <fieldset className={styles.grid} disabled={save.isPending}>
                <Field
                  required
                  type="number"
                  min={Math.max(-9999, -data.balance)}
                  max={9999}
                  step={1}
                  label={t('vacations.adjust')}
                  hint={t('vacations.hint')}
                  value={days}
                  onChange={(e) => setDays(e.target.value)}
                />
                <Field
                  required
                  maxLength={250}
                  label={t('incidents.reason')}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </fieldset>
              <DialogActions>
                <DialogCancel onClick={close} disabled={save.isPending}>
                  {t('common.close')}
                </DialogCancel>
                <Button type="submit" variant="primary" disabled={!valid}>
                  <Icon name="save" size={16} />
                  {t('vacations.save')}
                </Button>
              </DialogActions>
              <div>
                <strong>{t('payroll.history')}</strong>
                {!data.count && <p>{t('vacations.initial')}</p>}
                {data.results.map((r) => (
                  <div key={r.id} className={styles.revision}>
                    <span>
                      {t(`vacations.${r.kind}`)} {r.incident && '#' + r.incident} ·{' '}
                      {fmt.dateTime(r.created)} · {r.author}
                    </span>
                    <strong>
                      {r.days > 0 ? '+' : ''}
                      {r.days}
                    </strong>
                    {r.reason && <span>{r.reason}</span>}
                  </div>
                ))}
                <Pager
                  label={t('payroll.history')}
                  page={page}
                  pages={Math.ceil(data.count / LIST_PAGE_SIZE)}
                  onPage={setPage}
                  busy={save.isPending}
                />
              </div>
            </form>
          );
        }}
      </QueryBoundary>
    </Dialog>
  );
}
