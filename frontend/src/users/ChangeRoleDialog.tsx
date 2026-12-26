import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ROLES, type Role } from '../api/contract';
import type { Member } from '../api/usersContract';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { SelectField } from '../components/SelectField';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useChangeMemberRole } from '../data/userQueries';
import { memberName } from './memberName';
import { UserErrorNotice } from './UserErrorNotice';
import styles from './Users.module.css';

export interface ChangeRoleDialogProps {
  companyId: string;
  member: Member;
  /** El miembro es el usuario de la sesión. */
  self: boolean;
  onClose: () => void;
  onDone: (member: Member) => void;
}

function asRole(value: string): Role | undefined {
  return ROLES.find((role) => role === value);
}

/**
 * Cambio de rol con confirmación. Si el administrador se quita a sí mismo el rol de
 * administrador, se le avisa de que perderá esta pantalla. El backend impide dejar la
 * empresa sin administrador (`last_admin`).
 */
export function ChangeRoleDialog({
  companyId,
  member,
  self,
  onClose,
  onDone,
}: ChangeRoleDialogProps) {
  const { t } = useTranslation();
  const mutation = useChangeMemberRole(companyId);
  const guard = useSubmitGuard();
  const [role, setRole] = useState<Role>(member.role);
  const [error, setError] = useState<string | null>(null);
  const name = memberName(member);
  const losesAdmin = self && member.role === 'admin' && role !== 'admin';

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (role === member.role) {
      setError(t('users.roleDialog.unchanged'));
      return;
    }
    if (!guard.acquire()) return;
    setError(null);
    mutation.reset();
    mutation.mutate({ memberId: member.id, role }, { onSuccess: onDone, onSettled: guard.release });
  };

  return (
    <Dialog
      icon="users"
      title={t('users.roleDialog.title', { name })}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <p>{t('users.roleDialog.current', { role: t(`roles.${member.role}`) })}</p>
        <SelectField
          label={t('users.roleDialog.label')}
          value={role}
          error={error}
          onChange={(event) => {
            const next = asRole(event.target.value);
            if (next) {
              setRole(next);
              setError(null);
            }
          }}
          options={ROLES.map((value) => ({ value, label: t(`roles.${value}`) }))}
        />
        <ul className={styles.roleHelp}>
          {ROLES.map((value) => (
            <li key={value}>{t(`users.roleHelp.${value}`)}</li>
          ))}
        </ul>
        {member.role === 'admin' && role !== 'admin' && (
          <p>{t('users.roleDialog.invitationsNote')}</p>
        )}
        {losesAdmin && <Notice variant="warning">{t('users.roleDialog.selfWarning')}</Notice>}
        {mutation.isError && <UserErrorNotice error={mutation.error} />}
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending ? t('users.roleDialog.submitting') : t('users.roleDialog.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
