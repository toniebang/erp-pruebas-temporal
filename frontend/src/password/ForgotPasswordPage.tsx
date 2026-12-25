import { type SyntheticEvent, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';
import { requestPasswordReset } from '../api/password';
import { useServices } from '../app/servicesContext';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { asLanguage } from '../i18n/languages';
import styles from '../pages/LoginPage.module.css';
import { emailFromState, emailProblem } from '../pages/loginEmail';
import { useAction } from '../twoFactor/useAction';
import { AccessScreen } from './AccessScreen';
import { passwordErrorMessage } from './passwordErrors';

/**
 * «¿Olvidaste tu contraseña?»: pide el enlace por correo. La respuesta es la misma exista
 * o no la cuenta, y así se dice: la página no revela quién usa el sistema.
 */
export function ForgotPasswordPage() {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const location = useLocation();
  const { busy, error, run } = useAction();
  const [email, setEmail] = useState(() => emailFromState(location.state));
  const [emailError, setEmailError] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const emailRef = useRef<HTMLInputElement>(null);
  const address = email.trim();

  const onSubmit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    const problem = emailProblem(address, t);
    setEmailError(problem);
    if (problem !== null) {
      emailRef.current?.focus();
      return;
    }
    void run(
      () => requestPasswordReset(client, address, asLanguage(i18n.language)),
      () => setSent(true),
    );
  };

  const back = (
    <Link className={styles.help} to="/login" state={{ email: address }}>
      {t('password.backToLogin')}
    </Link>
  );

  if (sent) {
    return (
      <AccessScreen title={t('password.sent.title')}>
        <Notice variant="success">
          {t('password.sent.text', { email: address, interpolation: { escapeValue: false } })}
        </Notice>
        <p className={`${styles.intro ?? ''} ${styles.centered ?? ''}`}>
          {t('password.sent.help')}
        </p>
        {back}
      </AccessScreen>
    );
  }

  return (
    <AccessScreen title={t('password.forgot.title')} intro={t('password.forgot.intro')}>
      {error !== null && <Notice variant="error">{passwordErrorMessage(error, t)}</Notice>}
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <Field
          ref={emailRef}
          label={t('login.email')}
          type="email"
          name="email"
          autoComplete="username"
          inputMode="email"
          placeholder={t('login.emailPlaceholder')}
          autoFocus
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={emailError}
        />
        <Button type="submit" variant="primary" size="header" disabled={busy}>
          {t(busy ? 'password.forgot.submitting' : 'password.forgot.submit')}
        </Button>
        {back}
      </form>
    </AccessScreen>
  );
}
