import { type SyntheticEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  beginTwoFactorSetup,
  confirmTwoFactorSetup,
  twoFactorErrorCode,
  type TwoFactorSetup as Setup,
} from '../api/twoFactor';
import { useServices } from '../app/servicesContext';
import { Button } from '../components/Button';
import { DialogActions, DialogCancel } from '../components/Dialog';
import { PasswordField } from '../components/PasswordField';
import { CodeField } from './CodeField';
import { CopyButton } from './CopyButton';
import { QrCode } from './QrCode';
import googleAuthenticator from './google-authenticator.png';
import microsoftAuthenticator from './microsoft-authenticator.png';
import styles from './TwoFactor.module.css';
import { TwoFactorErrorNotice } from './TwoFactorErrorNotice';
import type { Action } from './useAction';

export interface TwoFactorSetupProps {
  /** Ya está activa: se cambia de móvil y hace falta también un código vigente. */
  enabled: boolean;
  action: Action;
  onActivated: (recoveryCodes: string[]) => void;
  onCancel?: () => void;
}

/** Configurar la aplicación de códigos: contraseña, código QR y primer código. */
export function TwoFactorSetup({ enabled, action, onActivated, onCancel }: TwoFactorSetupProps) {
  const { t } = useTranslation();
  const { client } = useServices();
  const [setup, setSetup] = useState<Setup | null>(null);
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const { busy, error, run } = action;

  const cancel = onCancel && (
    <DialogCancel onClick={onCancel} disabled={busy}>
      {t('common.cancel')}
    </DialogCancel>
  );

  const onBegin = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitted(true);
    if (password === '' || (enabled && code.trim() === '')) return;
    void run(
      () => beginTwoFactorSetup(client, password, enabled ? code.trim() : undefined),
      (next) => {
        setPassword('');
        setCode('');
        setSubmitted(false);
        setSetup(next);
      },
    );
  };

  const onConfirm = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitted(true);
    if (code.trim() === '') return;
    void run(() => confirmTwoFactorSetup(client, code.trim()), onActivated);
  };

  if (setup === null) {
    return (
      <form className={styles.stack} onSubmit={onBegin} noValidate>
        <div className={styles.apps}>
          <img src={googleAuthenticator} alt="Google Authenticator" width={80} height={80} />
          <img src={microsoftAuthenticator} alt="Microsoft Authenticator" width={80} height={80} />
        </div>
        <p>{t(enabled ? 'twoFactor.setup.changeIntro' : 'twoFactor.setup.intro')}</p>
        <TwoFactorErrorNotice error={error} />
        <PasswordField
          label={t('twoFactor.setup.password')}
          placeholder={t('twoFactor.setup.passwordPlaceholder')}
          name="password"
          autoComplete="current-password"
          autoFocus
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={
            submitted && password === ''
              ? t('login.errors.passwordRequired')
              : twoFactorErrorCode(error) === 'invalid_password'
                ? t('twoFactor.errors.invalid_password')
                : null
          }
        />
        {enabled && (
          <CodeField
            value={code}
            onChange={setCode}
            error={error}
            missing={submitted && code.trim() === ''}
            hint={t('twoFactor.codeOrRecovery')}
          />
        )}
        <DialogActions>
          {cancel}
          <Button type="submit" variant="primary" disabled={busy}>
            {t(busy ? 'twoFactor.checking' : 'twoFactor.setup.continue')}
          </Button>
        </DialogActions>
      </form>
    );
  }

  return (
    <form className={styles.stack} onSubmit={onConfirm} noValidate>
      <ol className={styles.steps}>
        <li>
          <p>{t('twoFactor.setup.scan')}</p>
          <div className={styles.scan}>
            <QrCode rows={setup.qr} label={t('twoFactor.setup.qr')} />
            <div className={styles.manual}>
              <p>{t('twoFactor.setup.manual')}</p>
              <code className={styles.secret}>{setup.secret.match(/.{1,4}/g)?.join(' ')}</code>
              <CopyButton text={setup.secret} label={t('twoFactor.setup.copyKey')} />
            </div>
          </div>
        </li>
        <li>
          <p>{t('twoFactor.setup.type')}</p>
          <TwoFactorErrorNotice error={error} />
          <CodeField
            value={code}
            onChange={setCode}
            error={error}
            missing={submitted && code.trim() === ''}
            autoFocus
          />
        </li>
      </ol>
      <DialogActions>
        {cancel}
        <Button type="submit" variant="primary" disabled={busy}>
          {t(busy ? 'twoFactor.checking' : 'twoFactor.setup.activate')}
        </Button>
      </DialogActions>
    </form>
  );
}
