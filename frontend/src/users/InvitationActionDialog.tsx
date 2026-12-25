import { useTranslation } from 'react-i18next';
import type { Invitation } from '../api/usersContract';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useResendInvitation, useRevokeInvitation } from '../data/userQueries';
import { stripControlChars } from '../format/unicodeText';
import { UserErrorNotice } from './UserErrorNotice';
import styles from './Users.module.css';

export type InvitationAction = 'resend' | 'cancel';

export interface InvitationActionDialogProps {
  companyId: string;
  invitation: Invitation;
  action: InvitationAction;
  onClose: () => void;
  /** Reenviar devuelve la invitación con su caducidad nueva; cancelar, la original. */
  onDone: (invitation: Invitation, action: InvitationAction) => void;
}

/**
 * Confirmación para reenviar (correo y enlace nuevos; el anterior deja de valer) o
 * cancelar una invitación pendiente (su enlace deja de valer).
 */
export function InvitationActionDialog({
  companyId,
  invitation,
  action,
  onClose,
  onDone,
}: InvitationActionDialogProps) {
  const { t } = useTranslation();
  const resend = useResendInvitation(companyId);
  const revoke = useRevokeInvitation(companyId);
  const guard = useSubmitGuard();
  const pending = resend.isPending || revoke.isPending;
  const failed = action === 'resend' ? resend.error : revoke.error;
  const email = stripControlChars(invitation.email);
  const texts = action === 'resend' ? 'users.resendDialog' : 'users.cancelDialog';

  const confirm = () => {
    if (!guard.acquire()) return;
    const variables = { invitationId: invitation.id };
    if (action === 'resend') {
      resend.reset();
      resend.mutate(variables, {
        onSuccess: (updated) => onDone(updated, 'resend'),
        onSettled: guard.release,
      });
    } else {
      revoke.reset();
      revoke.mutate(variables, {
        onSuccess: () => onDone(invitation, 'cancel'),
        onSettled: guard.release,
      });
    }
  };

  return (
    <Dialog
      icon={action === 'resend' ? 'send' : 'cancelEvent'}
      tone={action === 'resend' ? 'primary' : 'danger'}
      title={t(`${texts}.title`, { email })}
      onClose={onClose}
      busy={pending}
    >
      <div className={styles.form}>
        <p>{t(`${texts}.text`)}</p>
        {failed !== null && <UserErrorNotice error={failed} />}
        <DialogActions>
          <Button onClick={onClose} disabled={pending}>
            {action === 'resend' ? t('common.cancel') : t('users.cancelDialog.keep')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={pending}>
            {pending ? t(`${texts}.submitting`) : t(`${texts}.submit`)}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
