import { type SyntheticEvent, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import { type monthly, postPayroll } from '../api/monthly';
import { twoFactorErrorCode } from '../api/twoFactor';
import { useServices } from '../app/servicesContext';
import { useAuth } from '../auth/authContext';
import { useCompany } from '../company/useCompany';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Icon } from '../components/Icon';
import { queryKeys } from '../data/queryKeys';
import { useFormat } from '../format/useFormat';
import { CodeField } from '../twoFactor/CodeField';
import { TwoFactorErrorNotice } from '../twoFactor/TwoFactorErrorNotice';
import { useAction } from '../twoFactor/useAction';
import styles from './Employees.module.css';
import ui from './Payroll.module.css';

/** Aprobar el mes: qué se confirma y el código de la verificación en dos pasos (D-299). */
export function ApproveDialog({
  data,
  version,
  month,
  period,
  close,
  done,
}: {
  data: Awaited<ReturnType<typeof monthly>>;
  /** La del mes al abrir: si cambia, hay que volver a mirarlo. */
  version: number;
  month: string;
  period: string;
  close: () => void;
  done: () => void;
}) {
  const { t } = useTranslation();
  const fmt = useFormat();
  const [code, setCode] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const { client } = useServices();
  const { reconcile } = useAuth();
  const company = useCompany();
  const cache = useQueryClient();
  const approve = useAction();
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: queryKeys.notices(company.id) });
    return cache.invalidateQueries({ queryKey: ['payroll', company.id, 'monthly'] });
  };
  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitted(true);
    if (code.trim() === '') return;
    // Lleva un código: no pasa por la caché de escrituras de TanStack Query. Por eso hace
    // aquí lo que ella haría: volver a pedir el mes y, sin permiso, `/api/me/`.
    void approve.run(async () => {
      try {
        await postPayroll(client, 'approve', { month, version, code: code.trim() });
      } catch (error) {
        const reason = twoFactorErrorCode(error);
        // Un código erróneo no cambia nada de lo que se ve.
        if (reason !== 'invalid_code') void refresh();
        if (
          reason === 'two_factor_not_enabled' ||
          (isApiError(error) && error.kind === 'forbidden')
        )
          reconcile();
        throw error;
      }
      await refresh();
    }, done);
  };
  return (
    <Dialog
      icon="confirmed"
      className={ui.dialog}
      title={t('monthlyPayroll.approve') + ' · ' + period}
      busy={approve.busy}
      onClose={close}
    >
      <p>{t('monthlyPayroll.approveConfirm.text', { period })}</p>
      <dl className={ui.confirmTotals}>
        <div>
          <dt>{t('monthlyPayroll.approveConfirm.employees')}</dt>
          <dd>{data.employees}</dd>
        </div>
        {(['gross', 'deductions', 'net'] as const).map((k) => (
          <div key={k}>
            <dt>{t(`monthlyPayroll.${k}`)}</dt>
            <dd>
              {fmt.amount(data.totals[k])} {'XAF'}
            </dd>
          </div>
        ))}
      </dl>
      <ul className={ui.confirmFacts}>
        {(['locked', 'loans', 'late', 'payments'] as const).map((k) => (
          <li key={k}>{t(`monthlyPayroll.approveConfirm.${k}`)}</li>
        ))}
      </ul>
      <strong>{t('monthlyPayroll.approveConfirm.final')}</strong>
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <CodeField
          value={code}
          onChange={setCode}
          error={approve.error}
          missing={submitted && code.trim() === ''}
          hint={t('twoFactor.codeOrRecovery')}
        />
        <TwoFactorErrorNotice error={approve.error} omitFieldErrors={false} />
        <DialogActions>
          <DialogCancel onClick={close} disabled={approve.busy}>
            {t('common.cancel')}
          </DialogCancel>
          <Button
            type="submit"
            variant="primary"
            disabled={approve.busy || data.version !== version}
          >
            <Icon name="check" size={16} />
            {t('monthlyPayroll.approve')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
