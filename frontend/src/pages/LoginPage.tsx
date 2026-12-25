import { type SyntheticEvent, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';
import { FORGOT_PASSWORD_PATH } from '../api/password';
import { useAuth, type LoginNotice } from '../auth/authContext';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { PasswordField } from '../components/PasswordField';
import { Notice } from '../components/Notice';
import { LanguageSwitcher } from '../layout/LanguageSwitcher';
import { LoginIllustration } from './LoginIllustration';
import styles from './LoginPage.module.css';
import { LoginCodeForm } from './LoginCodeForm';
import { emailFromState, emailProblem } from './loginEmail';
import { loginErrorMessage } from './loginErrors';

interface FieldErrors {
  email?: string;
  password?: string;
}

/** Inicio de sesión: sin menú, con la ilustración del libro de cuentas (D-251). */
export function LoginPage({ notice }: { notice: LoginNotice | null }) {
  const { t } = useTranslation();
  const { login } = useAuth();
  const location = useLocation();
  const [email, setEmail] = useState(() => emailFromState(location.state));
  const [password, setPassword] = useState('');
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  /** Contraseña aceptada y falta el código de la verificación en dos pasos. */
  const [challenge, setChallenge] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);

  const validate = (): FieldErrors => {
    const errors: FieldErrors = {};
    const problem = emailProblem(email.trim(), t);
    if (problem !== null) errors.email = problem;
    if (password === '') errors.password = t('login.errors.passwordRequired');
    return errors;
  };

  const onSubmit = async (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) return;
    const errors = validate();
    setFieldErrors(errors);
    setFormError(null);
    if (errors.email) {
      emailRef.current?.focus();
      return;
    }
    if (errors.password) {
      passwordRef.current?.focus();
      return;
    }
    setSubmitting(true);
    try {
      const pending = await login(email.trim(), password);
      // Al autenticarse, el enrutado lleva a la aplicación.
      if (pending !== null) {
        setPassword('');
        setChallenge(pending);
        setSubmitting(false);
      }
    } catch (error) {
      setFormError(loginErrorMessage(error, t));
      setSubmitting(false);
    }
  };

  return (
    <main className={styles.screen}>
      <LoginIllustration />
      <p className={styles.brand}>{t('app.name')}</p>
      <div className={styles.panel}>
        {challenge !== null ? (
          <LoginCodeForm
            challenge={challenge}
            onBack={(error) => {
              setChallenge(null);
              setFormError(error);
            }}
          />
        ) : (
          <>
            <div className={styles.heading}>
              <h1>{t('login.title')}</h1>
              <p className={styles.intro}>{t('login.intro')}</p>
            </div>
            {notice && !formError && (
              <Notice variant={notice === 'loggedOut' ? 'success' : 'info'}>
                {t(`login.notices.${notice}`)}
              </Notice>
            )}
            {formError && <Notice variant="error">{formError}</Notice>}
            <form className={styles.form} onSubmit={(event) => void onSubmit(event)} noValidate>
              <Field
                ref={emailRef}
                label={t('login.email')}
                type="email"
                name="email"
                autoComplete="username"
                inputMode="email"
                placeholder={t('login.emailPlaceholder')}
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                error={fieldErrors.email}
              />
              <PasswordField
                ref={passwordRef}
                label={t('login.password')}
                name="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                error={fieldErrors.password}
              />
              <Button type="submit" variant="primary" size="header" disabled={submitting}>
                {submitting ? t('login.submitting') : t('login.submit')}
              </Button>
              <Link
                className={styles.help}
                to={FORGOT_PASSWORD_PATH}
                state={{ email: email.trim() }}
              >
                {t('login.forgotPassword')}
              </Link>
            </form>
          </>
        )}
      </div>
      <div className={styles.languages}>
        <LanguageSwitcher tone="text" />
      </div>
    </main>
  );
}
