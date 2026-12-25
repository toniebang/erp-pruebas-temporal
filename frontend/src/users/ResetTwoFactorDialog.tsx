import { useTranslation } from 'react-i18next';
import type { Member } from '../api/usersContract';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useResetMemberTwoFactor } from '../data/userQueries';
import { stripControlChars } from '../format/unicodeText';
import { memberName } from './memberName';
import { UserErrorNotice } from './UserErrorNotice';
import styles from './Users.module.css';

/** Otra persona ha perdido el móvil y sus códigos: reiniciar su verificación en dos pasos. */
export function ResetTwoFactorDialog({
  companyId,
  member,
  onClose,
  onDone,
}: {
  companyId: string;
  member: Member;
  onClose: () => void;
  onDone: (member: Member) => void;
}) {
  const { t } = useTranslation();
  const mutation = useResetMemberTwoFactor(companyId);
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
      icon="security"
      tone="warning"
      title={t('users.resetTwoFactorDialog.title', { name })}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <div className={styles.form}>
        <p>
          {t('users.resetTwoFactorDialog.text', { name, email: stripControlChars(member.email) })}
        </p>
        <p>{t('users.resetTwoFactorDialog.check')}</p>
        {mutation.isError && <UserErrorNotice error={mutation.error} />}
        <DialogActions>
          <Button onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </Button>
          <Button variant="primary" onClick={confirm} disabled={mutation.isPending}>
            {t(
              mutation.isPending
                ? 'users.resetTwoFactorDialog.submitting'
                : 'users.resetTwoFactorDialog.submit',
            )}
          </Button>
        </DialogActions>
      </div>
    </Dialog>
  );
}
