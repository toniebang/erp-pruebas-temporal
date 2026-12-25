import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import { twoFactorErrorCode } from '../api/twoFactor';
import { useAuth } from '../auth/authContext';
import { Button } from '../components/Button';
import { Checkbox } from '../components/Checkbox';
import { Notice } from '../components/Notice';
import { CodeField } from '../twoFactor/CodeField';
import { useAction } from '../twoFactor/useAction';
import { loginErrorMessage } from './loginErrors';
import styles from './LoginPage.module.css';

export interface LoginCodeFormProps {
  challenge: string;
  /** Volver a la contraseña; con el error si el desafío ya no vale. */
  onBack: (error: string | null) => void;
}

/** Segundo paso del inicio de sesión: código de la aplicación o de recuperación. */
export function LoginCodeForm({ challenge, onBack }: LoginCodeFormProps) {
  const { t } = useTranslation();
  const { verifyLogin } = useAuth();
  const { busy, error, run, clearError } = useAction();
  const [recovery, setRecovery] = useState(false);
  const [code, setCode] = useState('');
  const [remember, setRemember] = useState(false);
  const [submitted, setSubmitted] = useState(false);

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitted(true);
    if (code.trim() === '') return;
    void run(
      async () => {
        try {
          await verifyLogin(challenge, code.trim(), remember);
        } catch (failure) {
          // El desafío ya no vale: hay que empezar por la contraseña.
          if (twoFactorErrorCode(failure) === 'challenge_expired') {
            onBack(loginErrorMessage(failure, t));
          }
          throw failure;
        }
      },
      // Al autenticarse, el enrutado lleva a la aplicación.
      () => undefined,
    );
  };

  return (
    <>
      <div className={styles.heading}>
        <h1 className={styles.longTitle}>{t('twoFactor.title')}</h1>
        <p className={styles.intro}>
          {t(recovery ? 'login.twoFactor.recoveryIntro' : 'login.twoFactor.intro')}
        </p>
      </div>
      {error !== null && twoFactorErrorCode(error) !== 'invalid_code' && (
        <Notice variant="error">
          {loginErrorMessage(error, t)}
          {/* El bloqueo es de los códigos de la aplicación: los de recuperación siguen valiendo. */}
          {!recovery && isApiError(error) && error.kind === 'rateLimited' && (
            <> {t('login.twoFactor.lockedHint')}</>
          )}
        </Notice>
      )}
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <CodeField
          key={recovery ? 'recovery' : 'app'}
          value={code}
          onChange={setCode}
          error={error}
          missing={submitted && code.trim() === ''}
          recovery={recovery}
          autoFocus
        />
        <Checkbox
          label={t('login.twoFactor.remember')}
          hint={t('login.twoFactor.rememberHint')}
          checked={remember}
          onChange={(event) => setRemember(event.target.checked)}
        />
        <Button type="submit" variant="primary" size="header" disabled={busy}>
          {t(busy ? 'twoFactor.checking' : 'login.submit')}
        </Button>
        <Button
          disabled={busy}
          onClick={() => {
            setRecovery(!recovery);
            setCode('');
            setSubmitted(false);
            clearError();
          }}
        >
          {t(recovery ? 'login.twoFactor.useApp' : 'login.twoFactor.useRecovery')}
        </Button>
        <Button disabled={busy} onClick={() => onBack(null)}>
          {t('login.twoFactor.back')}
        </Button>
      </form>
    </>
  );
}
