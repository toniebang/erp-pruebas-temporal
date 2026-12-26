import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import { voidEmployee, type Employee } from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Icon } from '../components/Icon';
import { Notice } from '../components/Notice';
import styles from './Employees.module.css';

/** Anula un empleado creado por error (D-237): no se borra; deja de aparecer y su código
 * queda reservado. Solo el administrador y solo sin historial (lo vuelve a exigir la API). */
export function VoidEmployeeDialog({
  employee,
  companyId,
  close,
  saved,
}: {
  employee: Employee;
  companyId: string;
  close: () => void;
  saved: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const cache = useQueryClient();
  const [reason, setReason] = useState('');
  const save = useMutation({
    mutationFn: () => voidEmployee(client, employee, reason.trim()),
    retry: false,
    gcTime: 0,
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: ['payroll', companyId] });
      saved();
    },
    onError: () => void cache.invalidateQueries({ queryKey: ['payroll', companyId] }),
  });
  const code = isApiError(save.error) && isRecord(save.error.body) ? save.error.body['code'] : null;
  const blocked = code === 'employee_has_history' || code === 'version_conflict';
  return (
    <Dialog
      icon="removeUser"
      tone="danger"
      title={t('payroll.void.title') + ' · ' + employee.name}
      busy={save.isPending}
      onClose={close}
    >
      <form
        className={styles.form}
        autoComplete="off"
        onSubmit={(e) => {
          e.preventDefault();
          if (reason.trim() && !save.isPending && !blocked) save.mutate();
        }}
      >
        <Notice variant="warning">{t('payroll.void.warning', { code: employee.code })}</Notice>
        {code === 'employee_has_history' ? (
          <Notice variant="error">{t('payroll.void.history')}</Notice>
        ) : code === 'version_conflict' ? (
          <Notice variant="warning">{t('payroll.stale')}</Notice>
        ) : (
          save.isError && <ApiErrorNotice error={save.error} />
        )}
        <Field
          label={t('payroll.void.reason')}
          required
          maxLength={250}
          value={reason}
          disabled={save.isPending || blocked}
          onChange={(e) => setReason(e.target.value)}
        />
        <DialogActions>
          <DialogCancel onClick={close} disabled={save.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button
            type="submit"
            variant="primary"
            disabled={!reason.trim() || save.isPending || blocked}
          >
            <Icon name="delete" size={16} />
            {t('payroll.void.confirm')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
