import { type SyntheticEvent, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { passwordErrorCode } from '../api/password';
import { PASSWORD_MAX_LENGTH } from '../api/usersContract';
import { useServices } from '../app/servicesContext';
import { useCurrentUser } from '../auth/authContext';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Notice } from '../components/Notice';
import { PasswordField } from '../components/PasswordField';
import { htmlMaxLength } from '../format/unicodeText';
import { asLanguage } from '../i18n/languages';
import styles from '../twoFactor/TwoFactor.module.css';
import { useAction } from '../twoFactor/useAction';
import { NewPasswordFields } from './NewPasswordFields';
import { passwordErrorMessage } from './passwordErrors';
import { useNewPassword } from './useNewPassword';

/** Cambiar la contraseña desde Ajustes: esta sesión sigue abierta y las demás se cierran. */
export function ChangePasswordDialog({ onClose }: { onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const user = useCurrentUser();
  const { busy, error, run } = useAction();
  const next = useNewPassword();
  const [current, setCurrent] = useState('');
  const [currentError, setCurrentError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const currentRef = useRef<HTMLInputElement>(null);

  const rejectCurrent = (message: string) => {
    setCurrentError(message);
    currentRef.current?.focus();
  };

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setCurrentError(null);
    const valid = next.validate(current !== '');
    if (current === '') {
      rejectCurrent(t('password.errors.currentRequired'));
      return;
    }
    if (!valid) return;
    void run(async () => {
      try {
        await client.changePassword(current, next.password, asLanguage(i18n.language));
      } catch (failure) {
        if (passwordErrorCode(failure) === 'invalid_password') {
          rejectCurrent(t('password.errors.currentWrong'));
        } else if (!next.reject(failure)) throw failure;
        return false;
      }
      return true;
    }, setDone);
  };

  return (
    <Dialog icon="locked" title={t('password.change.title')} onClose={onClose} busy={busy}>
      {done ? (
        <div className={styles.stack}>
          <Notice variant="success">{t('password.change.done')}</Notice>
          <DialogActions>
            <Button variant="primary" autoFocus onClick={onClose}>
              {t('common.close')}
            </Button>
          </DialogActions>
        </div>
      ) : (
        <form className={styles.stack} onSubmit={onSubmit} noValidate>
          <p>{t('password.change.intro')}</p>
          {error !== null && <Notice variant="error">{passwordErrorMessage(error, t)}</Notice>}
          {/* Para que el gestor de contraseñas del navegador sepa de qué cuenta es. */}
          <input
            type="text"
            name="email"
            autoComplete="username"
            value={user.email}
            readOnly
            hidden
          />
          <PasswordField
            ref={currentRef}
            label={t('password.current')}
            name="current_password"
            autoComplete="current-password"
            maxLength={htmlMaxLength(PASSWORD_MAX_LENGTH)}
            data-autofocus=""
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
            error={currentError}
          />
          <NewPasswordFields value={next} />
          <DialogActions>
            <DialogCancel onClick={onClose} disabled={busy}>
              {t('common.cancel')}
            </DialogCancel>
            <Button type="submit" variant="primary" disabled={busy}>
              {t(busy ? 'password.saving' : 'password.save')}
            </Button>
          </DialogActions>
        </form>
      )}
    </Dialog>
  );
}
