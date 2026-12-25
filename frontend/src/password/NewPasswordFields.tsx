import { useTranslation } from 'react-i18next';
import { PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH } from '../api/usersContract';
import { PasswordField } from '../components/PasswordField';
import { htmlMaxLength } from '../format/unicodeText';
import type { NewPassword } from './useNewPassword';

/** Contraseña nueva y su repetición. */
export function NewPasswordFields({
  value,
  autoFocus = false,
}: {
  value: NewPassword;
  autoFocus?: boolean;
}) {
  const { t } = useTranslation();
  const { password, setPassword, confirm, setConfirm, errors, passwordRef, confirmRef } = value;
  return (
    <>
      <PasswordField
        ref={passwordRef}
        label={t('password.new')}
        name="password"
        autoComplete="new-password"
        maxLength={htmlMaxLength(PASSWORD_MAX_LENGTH)}
        hint={t('invitation.passwordHint', { count: PASSWORD_MIN_LENGTH })}
        autoFocus={autoFocus}
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        error={errors.password}
      />
      <PasswordField
        ref={confirmRef}
        label={t('password.confirm')}
        name="password_confirm"
        autoComplete="new-password"
        maxLength={htmlMaxLength(PASSWORD_MAX_LENGTH)}
        value={confirm}
        onChange={(event) => setConfirm(event.target.value)}
        error={errors.confirm}
      />
    </>
  );
}
