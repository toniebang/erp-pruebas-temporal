import { useTranslation } from 'react-i18next';
import type { Account } from '../api/contract';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useSetAccountActive } from '../data/accountingQueries';
import styles from './ChartOfAccounts.module.css';

export interface AccountActiveDialogProps {
  companyId: string;
  account: Account;
  onClose: () => void;
  onDone: (account: Account, active: boolean) => void;
}

/**
 * Confirmación para activar o desactivar una cuenta. Si el backend lo impide (saldo,
 * subcuentas activas, padre desactivado), su motivo se muestra aquí mismo.
 */
export function AccountActiveDialog({
  companyId,
  account,
  onClose,
  onDone,
}: AccountActiveDialogProps) {
  const { t } = useTranslation();
  const mutation = useSetAccountActive(companyId);
  const activate = !account.isActive;
  const params = { code: account.code, name: account.name };

  const confirm = () => {
    if (mutation.isPending) return;
    mutation.reset();
    mutation.mutate(
      { accountId: account.id, active: activate },
      { onSuccess: () => onDone(account, activate) },
    );
  };

  return (
    <Dialog
      icon={activate ? 'accounts' : 'closedBook'}
      title={
        activate
          ? t('chart.activeDialog.activateTitle', params)
          : t('chart.activeDialog.deactivateTitle', params)
      }
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.form}>
        <p>
          {activate
            ? t('chart.activeDialog.activateText', params)
            : t('chart.activeDialog.deactivateText', params)}
        </p>
        {mutation.isError && <ApiErrorNotice error={mutation.error} />}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
            {activate
              ? mutation.isPending
                ? t('chart.activeDialog.activating')
                : t('chart.activeDialog.activateSubmit')
              : mutation.isPending
                ? t('chart.activeDialog.deactivating')
                : t('chart.activeDialog.deactivateSubmit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
