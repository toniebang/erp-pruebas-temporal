import {
  type SyntheticEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate } from 'react-router';
import { isApiError } from '../api/errors';
import { acceptInvitation, lookupInvitation } from '../api/users';
import {
  type AcceptedInvitation,
  fieldMessages,
  FULL_NAME_MAX_LENGTH,
  type InvitationDetails,
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
} from '../api/usersContract';
import { useServices } from '../app/servicesContext';
import { Button } from '../components/Button';
import { Field } from '../components/Field';
import { PasswordField } from '../components/PasswordField';
import { Notice } from '../components/Notice';
import { serverMessage } from '../i18n/serverMessages';
import { charCount, htmlMaxLength, stripControlChars } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { LanguageSwitcher } from '../layout/LanguageSwitcher';
import styles from '../pages/LoginPage.module.css';
import { invitationErrorCode, publicErrorMessage } from './invitationErrors';
import { changeLanguage } from '../i18n';
import {
  captureInvitationToken,
  capturedInvitationLanguage,
  forgetInvitationToken,
} from './invitationToken';

type View =
  | { kind: 'noToken' }
  | { kind: 'loading' }
  | { kind: 'invalid' }
  | { kind: 'lookupError'; message: string }
  | { kind: 'form'; details: InvitationDetails }
  | { kind: 'done'; result: AcceptedInvitation };

interface FieldErrors {
  fullName?: string;
  password?: string;
  confirm?: string;
}

/**
 * Página pública «Aceptar la invitación» (`/invitacion#token=…`, D-152), fuera de la
 * sesión como el login. El token sale de la dirección en cuanto se monta la página y
 * solo vive en la memoria de este componente (ni caché de datos, ni almacenamiento del
 * navegador, ni registros). Con cuenta previa se confirma con la contraseña; sin ella se
 * crea la cuenta. Aceptar no inicia sesión: después se entra por el login.
 */
export function InvitationPage() {
  const { t } = useTranslation();
  const { client } = useServices();
  const location = useLocation();
  const navigate = useNavigate();
  // Se lee una vez, antes de pintar nada, y se quita de la dirección en el acto.
  const [token] = useState(() => captureInvitationToken());
  // Idioma del correo (D-193), leído a la vez que el token.
  const [linkLanguage] = useState(() => capturedInvitationLanguage());
  const [view, setView] = useState<View>(() =>
    token === null ? { kind: 'noToken' } : { kind: 'loading' },
  );
  const [notice, setNotice] = useState<string | null>(null);

  // La página se abre en el idioma del correo, como si se hubiera elegido en el selector
  // (se recuerda en el navegador) y sin el velo de Ajustes. Solo al montarse: si después
  // se elige otro idioma en el selector, manda esa elección.
  useLayoutEffect(() => {
    if (linkLanguage !== null) void changeLanguage(linkLanguage);
  }, [linkLanguage]);

  // El enrutador guarda su propia copia de la dirección: también se le quita el fragmento.
  useEffect(() => {
    if (location.hash !== '') {
      void navigate({ pathname: location.pathname, search: location.search }, { replace: true });
    }
  }, [location.hash, location.pathname, location.search, navigate]);

  // Al salir de la página, el token se olvida.
  useEffect(() => () => forgetInvitationToken(), []);

  // Consulta la invitación; el estado «cargando» lo pone quien llama (o el inicial).
  const runLookup = useCallback(
    (isCancelled: () => boolean = () => false) => {
      if (token === null) return;
      lookupInvitation(client, token).then(
        (details) => {
          if (!isCancelled()) setView({ kind: 'form', details });
        },
        (error: unknown) => {
          if (isCancelled()) return;
          if (invitationErrorCode(error) === 'invalid_invitation') setView({ kind: 'invalid' });
          else setView({ kind: 'lookupError', message: publicErrorMessage(error, t) });
        },
      );
    },
    [client, token, t],
  );

  const lookupAgain = () => {
    setView({ kind: 'loading' });
    runLookup();
  };

  useEffect(() => {
    let cancelled = false;
    runLookup(() => cancelled);
    return () => {
      cancelled = true;
    };
  }, [runLookup]);

  return (
    <main className={styles.screen}>
      <div className={styles.panel}>
        <p className={styles.brand}>{t('app.name')}</p>
        {view.kind === 'noToken' && (
          <InvalidInvitation title={t('invitation.noToken.title')}>
            {t('invitation.noToken.text')}
          </InvalidInvitation>
        )}
        {view.kind === 'invalid' && (
          <InvalidInvitation title={t('invitation.invalid.title')}>
            {t('invitation.invalid.text')}
          </InvalidInvitation>
        )}
        {view.kind === 'loading' && (
          <>
            <h1>{t('invitation.title')}</h1>
            <Notice>{t('invitation.loading')}</Notice>
          </>
        )}
        {view.kind === 'lookupError' && (
          <>
            <h1>{t('invitation.title')}</h1>
            <Notice variant="error">{view.message}</Notice>
            <Button variant="primary" onClick={lookupAgain}>
              {t('errors.retry')}
            </Button>
          </>
        )}
        {view.kind === 'form' && token !== null && (
          <AcceptForm
            key={view.details.accountExists ? 'existing' : 'new'}
            token={token}
            details={view.details}
            notice={notice}
            onAccepted={(result) => {
              forgetInvitationToken();
              setNotice(null);
              setView({ kind: 'done', result });
            }}
            onInvalid={() => setView({ kind: 'invalid' })}
            onRetryNeeded={() => {
              setNotice(t('invitation.errors.retry'));
              lookupAgain();
            }}
          />
        )}
        {view.kind === 'done' && (
          <>
            <h1>{t('invitation.done.title')}</h1>
            <Notice variant="success">
              {t('invitation.done.text', {
                company: stripControlChars(view.result.companyName),
                role: t(`roles.${view.result.role}`),
                interpolation: { escapeValue: false },
              })}
            </Notice>
            <Button
              variant="primary"
              size="header"
              onClick={() => void navigate('/login', { state: { email: view.result.email } })}
            >
              {t('invitation.done.login')}
            </Button>
          </>
        )}
        <LanguageSwitcher tone="light" />
      </div>
    </main>
  );
}

function InvalidInvitation({ title, children }: { title: string; children: string }) {
  return (
    <>
      <h1>{title}</h1>
      <Notice variant="warning">{children}</Notice>
    </>
  );
}

interface AcceptFormProps {
  token: string;
  details: InvitationDetails;
  notice: string | null;
  onAccepted: (result: AcceptedInvitation) => void;
  onInvalid: () => void;
  onRetryNeeded: () => void;
}

/** Datos de la invitación y formulario: contraseña (con cuenta) o alta de la cuenta. */
function AcceptForm({
  token,
  details,
  notice,
  onAccepted,
  onInvalid,
  onRetryNeeded,
}: AcceptFormProps) {
  const { t } = useTranslation();
  const format = useFormat();
  const { client } = useServices();
  const existing = details.accountExists;
  const [fullName, setFullName] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<FieldErrors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const inFlight = useRef(false);
  const fullNameRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);

  const validate = (): FieldErrors => {
    const found: FieldErrors = {};
    if (!existing && fullName.trim() === '')
      found.fullName = t('invitation.errors.fullNameRequired');
    if (password === '') {
      found.password = t('invitation.errors.passwordRequired');
    } else if (!existing && charCount(password) < PASSWORD_MIN_LENGTH) {
      found.password = t('invitation.errors.passwordShort', { count: PASSWORD_MIN_LENGTH });
    }
    if (!existing && !found.password && confirm !== password) {
      found.confirm = t('invitation.errors.passwordMismatch');
    }
    return found;
  };

  const focusFirst = (found: FieldErrors) => {
    if (found.fullName) fullNameRef.current?.focus();
    else if (found.password) passwordRef.current?.focus();
    else if (found.confirm) confirmRef.current?.focus();
  };

  const onSubmit = async (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (inFlight.current) return;
    const found = validate();
    setErrors(found);
    setFormError(null);
    if (Object.keys(found).length > 0) {
      focusFirst(found);
      return;
    }
    inFlight.current = true;
    setSubmitting(true);
    try {
      const result = await acceptInvitation(client, {
        token,
        password,
        ...(existing ? {} : { fullName }),
      });
      setPassword('');
      setConfirm('');
      onAccepted(result);
      return;
    } catch (error) {
      const code = invitationErrorCode(error);
      if (code === 'invalid_invitation') {
        onInvalid();
        return;
      }
      if (code === 'invitation_retry') {
        onRetryNeeded();
        return;
      }
      const next: FieldErrors = {};
      if (code === 'invalid_credentials') {
        next.password = t('invitation.errors.invalidCredentials');
      } else if (isApiError(error) && error.kind === 'validation') {
        const body = error.body;
        const passwordReasons = fieldMessages(body, 'password');
        const nameReasons = fieldMessages(body, 'full_name');
        if (passwordReasons.length > 0) {
          next.password = [
            t('invitation.errors.passwordRejected', { count: PASSWORD_MIN_LENGTH }),
            ...passwordReasons.map(serverMessage),
          ].join(' ');
        }
        if (nameReasons.length > 0) {
          next.fullName = [
            t('invitation.errors.fullNameRejected'),
            ...nameReasons.map(serverMessage),
          ].join(' ');
        }
      }
      if (Object.keys(next).length > 0) {
        setErrors(next);
        focusFirst(next);
      } else {
        setFormError(publicErrorMessage(error, t));
      }
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  };

  const role = t(`roles.${details.role}`);
  return (
    <>
      <h1>{t('invitation.title')}</h1>
      <p className={styles.intro}>
        {t('invitation.invitedTo', {
          company: stripControlChars(details.companyName),
          role,
          interpolation: { escapeValue: false },
        })}
      </p>
      <p className={styles.intro}>
        {t('invitation.expires', { date: format.dateTime(details.expiresAt) })}
      </p>
      {notice && <Notice>{notice}</Notice>}
      <Notice>{existing ? t('invitation.existingAccount') : t('invitation.newAccount')}</Notice>
      {formError && <Notice variant="error">{formError}</Notice>}
      <form className={styles.form} onSubmit={(event) => void onSubmit(event)} noValidate>
        <Field
          label={t('invitation.email')}
          type="email"
          name="email"
          autoComplete="username"
          value={details.email}
          readOnly
          hint={t('invitation.emailHint')}
        />
        {!existing && (
          <Field
            ref={fullNameRef}
            label={t('invitation.fullName')}
            name="full_name"
            autoComplete="name"
            maxLength={htmlMaxLength(FULL_NAME_MAX_LENGTH)}
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
            error={errors.fullName}
          />
        )}
        <PasswordField
          ref={passwordRef}
          label={existing ? t('invitation.currentPassword') : t('invitation.newPassword')}
          name="password"
          autoComplete={existing ? 'current-password' : 'new-password'}
          maxLength={htmlMaxLength(PASSWORD_MAX_LENGTH)}
          hint={existing ? undefined : t('invitation.passwordHint', { count: PASSWORD_MIN_LENGTH })}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={errors.password}
        />
        {!existing && (
          <PasswordField
            ref={confirmRef}
            label={t('invitation.confirmPassword')}
            name="password_confirm"
            autoComplete="new-password"
            maxLength={htmlMaxLength(PASSWORD_MAX_LENGTH)}
            value={confirm}
            onChange={(event) => setConfirm(event.target.value)}
            error={errors.confirm}
          />
        )}
        <Button type="submit" variant="primary" size="header" disabled={submitting}>
          {submitting
            ? t('invitation.submitting')
            : existing
              ? t('invitation.submitExisting')
              : t('invitation.submitNew')}
        </Button>
      </form>
    </>
  );
}
