import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useAuth } from '../auth/authContext';
import { Button } from '../components/Button';
import { LanguageSwitcher } from '../layout/LanguageSwitcher';
import loginStyles from '../pages/LoginPage.module.css';
import { RecoveryCodes } from './RecoveryCodes';
import styles from './TwoFactor.module.css';
import { TwoFactorSetup } from './TwoFactorSetup';
import { useAction } from './useAction';

/**
 * Plazo vencido: hasta configurar la verificación en dos pasos, el servidor rechaza todo
 * lo demás. Sin menú ni datos; solo configurarla o cerrar sesión.
 */
export function TwoFactorRequiredPage() {
  const { t } = useTranslation();
  const { logout, reconcile } = useAuth();
  const action = useAction();
  const [codes, setCodes] = useState<string[] | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);

  return (
    <main className={loginStyles.screen}>
      <p className={loginStyles.brand}>{t('app.name')}</p>
      <div className={`${loginStyles.panel} ${styles.required}`}>
        <h1>{t('twoFactor.title')}</h1>
        {codes === null ? (
          <>
            <p>{t('twoFactor.expired')}</p>
            <TwoFactorSetup enabled={false} action={action} onActivated={setCodes} />
            <Button
              onClick={() => {
                setLoggingOut(true);
                void logout();
              }}
              disabled={loggingOut || action.busy}
            >
              {t(loggingOut ? 'nav.loggingOut' : 'nav.logout')}
            </Button>
          </>
        ) : (
          <RecoveryCodes codes={codes} onSaved={reconcile} />
        )}
      </div>
      <div className={loginStyles.languages}>
        <LanguageSwitcher tone="text" />
      </div>
    </main>
  );
}
