import { LogoutDialog } from '../layout/LogoutDialog';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useServices } from '../app/servicesContext';
import { useAuth } from '../auth/authContext';
import { Button } from '../components/Button';
import { Notice } from '../components/Notice';
import { LanguageSwitcher } from '../layout/LanguageSwitcher';
import styles from './LoginPage.module.css';

/**
 * Sesión abierta sin acceso a la empresa de esta dirección (`/api/me/` responde 403):
 * membresía retirada o empresa desactivada. Sin menú ni datos; solo cerrar sesión. No se
 * reintenta: volver a pedir no cambiaría nada hasta que un administrador dé acceso.
 */
export function NoAccessPage() {
  const { t } = useTranslation();
  const { logout } = useAuth();
  const { tenant, baseDomain } = useServices();
  const [confirming, setConfirming] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const onLogout = () => {
    setConfirming(false);
    setLoggingOut(true);
    void logout();
  };

  return (
    <main className={styles.screen}>
      <div className={styles.panel}>
        <p className={styles.brand}>{t('app.name')}</p>
        <h1>{t('company.noAccess.title')}</h1>
        <Notice variant="warning">
          {t('company.noAccess.body', { address: `${tenant}.${baseDomain}` })}
        </Notice>
        <Button
          type="button"
          variant="primary"
          size="header"
          onClick={() => setConfirming(true)}
          disabled={loggingOut}
        >
          {loggingOut ? t('company.noAccess.loggingOut') : t('company.noAccess.logout')}
        </Button>
        {confirming && <LogoutDialog cancel={() => setConfirming(false)} confirm={onLogout} />}
        <LanguageSwitcher tone="light" />
      </div>
    </main>
  );
}
