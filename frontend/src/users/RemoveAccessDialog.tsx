import { useTranslation } from 'react-i18next';
import type { Member } from '../api/usersContract';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useRemoveMember } from '../data/userQueries';
import { stripControlChars } from '../format/unicodeText';
import { memberName } from './memberName';
import { UserErrorNotice } from './UserErrorNotice';
import styles from './Users.module.css';

export interface RemoveAccessDialogProps {
  companyId: string;
  companyName: string;
  member: Member;
  /** El miembro es el usuario de la sesión. */
  self: boolean;
  onClose: () => void;
  onDone: (member: Member) => void;
}

/**
 * Retirar el acceso a la empresa, con confirmación: la cuenta y su historial (asientos,
 * facturas, auditoría) se conservan. El backend impide dejar la empresa sin
 * administrador (`last_admin`).
 */
export function RemoveAccessDialog({
  companyId,
  companyName,
  member,
  self,
  onClose,
  onDone,
}: RemoveAccessDialogProps) {
  const { t } = useTranslation();
  const mutation = useRemoveMember(companyId);
  const guard = useSubmitGuard();
  const name = memberName(member);

  const confirm = () => {
    if (!guard.acquire()) return;
    mutation.reset();
    mutation.mutate(
      { memberId: member.id },
      { onSuccess: () => onDone(member), onSettled: guard.release },
    );
  };

  return (
    <Dialog
      icon="removeUser"
      tone="danger"
      title={t('users.removeDialog.title', { name })}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.form}>
        <p>
          {t('users.removeDialog.text', {
            name,
            email: stripControlChars(member.email),
            company: stripControlChars(companyName),
          })}
        </p>
        <p>{t('users.removeDialog.history')}</p>
        {member.role === 'admin' && <p>{t('users.removeDialog.invitationsNote')}</p>}
        {self && <Notice variant="warning">{t('users.removeDialog.selfWarning')}</Notice>}
        {mutation.isError && <UserErrorNotice error={mutation.error} />}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
            {mutation.isPending
              ? t('users.removeDialog.submitting')
              : t('users.removeDialog.submit')}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
