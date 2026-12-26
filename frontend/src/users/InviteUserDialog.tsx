import { type SyntheticEvent, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import {
  fieldMessages,
  type Invitation,
  INVITABLE_ROLES,
  type InvitableRole,
  INVITATION_EMAIL_MAX_LENGTH,
  INVITATION_LANGUAGES,
} from '../api/usersContract';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { SelectField } from '../components/SelectField';
import { useSubmitGuard } from '../components/useSubmitGuard';
import { useCreateInvitation } from '../data/userQueries';
import type { Language } from '../i18n/languages';
import { serverMessage } from '../i18n/serverMessages';
import { htmlMaxLength } from '../format/unicodeText';
import { UserErrorNotice } from './UserErrorNotice';
import { userErrorMessage } from './userErrors';
import styles from './Users.module.css';

export interface InviteFormValues {
  email: string;
  role: InvitableRole;
  language: Language;
}

export interface InviteUserDialogProps {
  companyId: string;
  /** Lo escrito vive en la pantalla: si el diálogo se cierra, no se pierde. */
  values: InviteFormValues;
  onChange: (values: InviteFormValues) => void;
  onClose: () => void;
  onInvited: (invitation: Invitation) => void;
}

/** Comprobación mínima (como el login); la definitiva la hace el servidor. */
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+$/;

function pick<T extends string>(values: readonly T[], value: string): T | undefined {
  return values.find((item) => item === value);
}

/**
 * «Invitar usuario»: email, rol (contador o consulta; un administrador se nombra después
 * cambiando el rol) e idioma del correo. Los errores con campo (`already_member`,
 * `invitation_pending`) van bajo el email; los demás, en el aviso del diálogo.
 */
export function InviteUserDialog({
  companyId,
  values,
  onChange,
  onClose,
  onInvited,
}: InviteUserDialogProps) {
  const { t } = useTranslation();
  const mutation = useCreateInvitation(companyId);
  const guard = useSubmitGuard();
  const [emailError, setEmailError] = useState<string | null>(null);
  const emailRef = useRef<HTMLInputElement>(null);

  // Error del servidor que va bajo el email (código con `field: email` o validación de DRF).
  const known = mutation.isError ? userErrorMessage(mutation.error, t) : null;
  const serverEmailError =
    known?.field === 'email'
      ? known.message
      : mutation.isError && isApiError(mutation.error) && mutation.error.kind === 'validation'
        ? fieldMessages(mutation.error.body, 'email').map(serverMessage).join(' ') || null
        : null;
  const shownEmailError = emailError ?? serverEmailError;
  const generalError = mutation.isError && serverEmailError === null;

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    const email = values.email.trim();
    const problem =
      email === ''
        ? t('users.inviteDialog.errors.emailRequired')
        : EMAIL_PATTERN.test(email)
          ? null
          : t('users.inviteDialog.errors.emailInvalid');
    setEmailError(problem);
    if (problem !== null) {
      emailRef.current?.focus();
      return;
    }
    if (!guard.acquire()) return;
    mutation.reset();
    mutation.mutate(
      { email, role: values.role, language: values.language },
      { onSuccess: onInvited, onSettled: guard.release },
    );
  };

  return (
    <Dialog
      keepsDraft
      icon="send"
      title={t('users.inviteDialog.title')}
      onClose={onClose}
      busy={mutation.isPending}
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <p>{t('users.inviteDialog.intro')}</p>
        <Field
          ref={emailRef}
          label={t('users.inviteDialog.email')}
          type="email"
          name="email"
          inputMode="email"
          autoComplete="off"
          maxLength={htmlMaxLength(INVITATION_EMAIL_MAX_LENGTH)}
          value={values.email}
          onChange={(event) => {
            setEmailError(null);
            onChange({ ...values, email: event.target.value });
          }}
          error={shownEmailError}
        />
        <SelectField
          label={t('users.inviteDialog.role')}
          hint={t('users.inviteDialog.roleHint')}
          value={values.role}
          onChange={(event) => {
            const role = pick(INVITABLE_ROLES, event.target.value);
            if (role) onChange({ ...values, role });
          }}
          options={INVITABLE_ROLES.map((value) => ({ value, label: t(`roles.${value}`) }))}
        />
        <ul className={styles.roleHelp}>
          {INVITABLE_ROLES.map((value) => (
            <li key={value}>{t(`users.roleHelp.${value}`)}</li>
          ))}
        </ul>
        <SelectField
          label={t('users.inviteDialog.language')}
          value={values.language}
          onChange={(event) => {
            const language = pick(INVITATION_LANGUAGES, event.target.value);
            if (language) onChange({ ...values, language });
          }}
          options={INVITATION_LANGUAGES.map((value) => ({
            value,
            label: t(`language.${value}`),
          }))}
        />
        {generalError && <UserErrorNotice error={mutation.error} />}
        <DialogActions>
          <DialogCancel onClick={onClose} disabled={mutation.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={mutation.isPending}>
            {mutation.isPending
              ? t('users.inviteDialog.submitting')
              : t('users.inviteDialog.submit')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
