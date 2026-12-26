import type { Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { useCurrentUser } from '../auth/authContext';
import { CloseIndicator } from '../closing/Closing';
import { canManagePayroll } from '../company/permissions';
import { Icon } from '../components/Icon';
import { Kbd } from '../components/Kbd';
import { stripControlChars } from '../format/unicodeText';
import { PayrollIndicator } from '../payroll/PayrollIndicator';
import { initials } from './initials';
import { RecentActivity } from './RecentActivity';
import styles from './TopBar.module.css';

export interface TopBarProps {
  onOpenSearch: () => void;
  onOpenProfile: () => void;
  /** Recibe el hueco donde las listas ponen su título. */
  titleRef: Ref<HTMLDivElement>;
}

/**
 * Barra superior del área de trabajo: título de la lista, buscador centrado (Ctrl K),
 * nóminas pendientes, cierre, * actividad reciente y perfil. El idioma se cambia en Ajustes (menú lateral). El perfil reúne las iniciales, el nombre y el rol en la empresa activa.
 */
export function TopBar({ onOpenSearch, onOpenProfile, titleRef }: TopBarProps) {
  const { t } = useTranslation();
  const user = useCurrentUser();
  const name = stripControlChars(user.fullName).trim() || stripControlChars(user.email);

  const role = t(`roles.${user.company.role}`);
  const profileLabel = t('profile.open', { name, interpolation: { escapeValue: false } });
  return (
    <div className={styles.bar}>
      <div ref={titleRef} className={styles.title} />
      <button type="button" className={styles.search} onClick={onOpenSearch}>
        <Icon name="search" className={styles.searchIcon} />
        <span className={styles.searchLabel}>{t('nav.search')}</span>
        <span className={styles.searchHint} aria-hidden="true">
          {t('nav.searchHint')}
        </span>
        <Kbd keys={[t('keys.ctrl'), t('keys.k')]} />
      </button>
      <div className={styles.end}>
        {canManagePayroll(user) && <PayrollIndicator />}
        {user.company.role !== 'hr' && (
          <>
            <CloseIndicator />
            <RecentActivity />
          </>
        )}
        <button
          type="button"
          className={styles.profile}
          aria-label={profileLabel}
          aria-description={role}
          title={profileLabel + ' · ' + role}
          onClick={onOpenProfile}
        >
          <span className={styles.avatar} aria-hidden="true">
            {initials(user.fullName, user.email)}
          </span>
          <span className={styles.identity}>
            <bdi className={styles.name}>{name}</bdi>
            <span className={styles.role}>{role}</span>
          </span>
        </button>
      </div>
    </div>
  );
}
