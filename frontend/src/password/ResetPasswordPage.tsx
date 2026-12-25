import { type SyntheticEvent, useEffect, useLayoutEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate } from 'react-router';
import { FORGOT_PASSWORD_PATH, passwordErrorCode, resetPassword } from '../api/password';
import { useServices } from '../app/servicesContext';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { changeLanguage } from '../i18n';
import { asLanguage } from '../i18n/languages';
import styles from '../pages/LoginPage.module.css';
import { useAction } from '../twoFactor/useAction';
import { AccessScreen } from './AccessScreen';
import { NewPasswordFields } from './NewPasswordFields';
import { passwordErrorMessage } from './passwordErrors';
import { resetToken } from './resetToken';
import { useNewPassword } from './useNewPassword';

/**
 * Página pública del enlace del correo (`/nueva-contrasena#token=…`). El token sale de la
 * dirección en cuanto se monta y solo vive en memoria. No inicia sesión: después se entra
 * por el acceso, con la verificación en dos pasos si está activada.
 */
export function ResetPasswordPage() {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState(() => resetToken.capture());
  const [linkLanguage] = useState(() => resetToken.language());
  const [view, setView] = useState<'form' | 'invalid' | 'done'>(
    token === null ? 'invalid' : 'form',
  );
  const { busy, error, run } = useAction();
  const next = useNewPassword();

  // En el idioma del correo, como la invitación (D-193).
  useLayoutEffect(() => {
    if (linkLanguage !== null) void changeLanguage(linkLanguage);
  }, [linkLanguage]);

  // El enrutador guarda su propia copia de la dirección: también se le quita el fragmento.
  useEffect(() => {
    if (location.hash !== '') {
      void navigate({ pathname: location.pathname, search: location.search }, { replace: true });
    }
  }, [location.hash, location.pathname, location.search, navigate]);

  useEffect(() => () => resetToken.forget(), []);

  if (view === 'invalid' || token === null) {
    return (
      <AccessScreen title={t('password.invalid.title')}>
        <Notice variant="warning">{t('password.invalid.text')}</Notice>
        <Link className={styles.help} to={FORGOT_PASSWORD_PATH}>
          {t('password.invalid.again')}
        </Link>
      </AccessScreen>
    );
  }

  if (view === 'done') {
    return (
      <AccessScreen title={t('password.done.title')}>
        <Notice variant="success">{t('password.done.text')}</Notice>
        <Button variant="primary" size="header" onClick={() => void navigate('/login')}>
          {t('invitation.done.login')}
        </Button>
      </AccessScreen>
    );
  }

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!next.validate()) return;
    void run(
      async () => {
        try {
          await resetPassword(client, token, next.password, asLanguage(i18n.language));
        } catch (failure) {
          if (passwordErrorCode(failure) === 'invalid_reset_link') setView('invalid');
          else if (!next.reject(failure)) throw failure;
          return false;
        }
        return true;
      },
      (changed) => {
        if (!changed) return;
        resetToken.forget();
        setView('done');
      },
    );
  };

  return (
    <AccessScreen title={t('password.reset.title')}>
      {error !== null && <Notice variant="error">{passwordErrorMessage(error, t)}</Notice>}
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <NewPasswordFields value={next} autoFocus />
        <Button type="submit" variant="primary" size="header" disabled={busy}>
          {t(busy ? 'password.saving' : 'password.save')}
        </Button>
      </form>
    </AccessScreen>
  );
}
