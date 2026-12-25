import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Icon } from '../components/Icon';
import { addedCapabilities, ROLE_HELP_ORDER } from './roleCapabilities';
import styles from './Users.module.css';

/**
 * Botón de ayuda de roles (D-194): icono con nombre accesible «Ayuda sobre los roles» que
 * abre un diálogo pequeño con lo que permite cada rol, de menos a más. Lo que añade el
 * Contador y el Administrador sale de la tabla de permisos (`roleCapabilities.ts`). Se
 * cierra con Esc, con «Cerrar» o al pulsar el fondo, y el foco vuelve al botón.
 */
export function RoleHelpButton() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const label = t('users.rolesHelp.open');
  return (
    <>
      <button
        type="button"
        className={styles.helpButton}
        aria-label={label}
        title={label}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        <Icon name="help" size={18} />
      </button>
      {open && <RoleHelpDialog onClose={() => setOpen(false)} />}
    </>
  );
}

function RoleHelpDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <Dialog icon="help" title={t('users.rolesHelp.title')} onClose={onClose} lightDismiss>
      <p className={styles.sectionIntro}>{t('users.rolesHelp.intro')}</p>
      {ROLE_HELP_ORDER.map((role) => (
        <section key={role} className={styles.roleHelpRole} aria-labelledby={`role-help-${role}`}>
          <h3 id={`role-help-${role}`}>{t(`roles.${role}`)}</h3>
          <p>{t(`users.rolesHelp.${role}.lead`)}</p>
          <ul className={styles.roleHelp}>
            {addedCapabilities(role).map((key) => (
              <li key={key} data-capability={key}>
                {t(`users.rolesHelp.capabilities.${key}`)}
              </li>
            ))}
            {role === 'viewer' && <li>{t('users.rolesHelp.viewer.hidden')}</li>}
          </ul>
        </section>
      ))}
      <DialogActions>
        <Button variant="primary" onClick={onClose} data-autofocus>
          {t('common.close')}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
