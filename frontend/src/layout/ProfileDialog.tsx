import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import { useCurrentUser } from '../auth/authContext';
import { Button } from '../components/Button';
import { Dialog, DialogActions } from '../components/Dialog';
import { Icon } from '../components/Icon';
import { can, type Permission } from '../company/permissions';
import { useFiscalYears } from '../data/accountingQueries';
import { fiscalYearContaining } from '../fiscalYears/fiscalYears';
import { stripControlChars } from '../format/unicodeText';
import { useBusinessToday } from '../format/useBusinessToday';
import { initials } from './initials';
import styles from './ProfileDialog.module.css';

/** Acciones que se enseñan en el perfil, en el orden del trabajo contable. */
const SHOWN_PERMISSIONS = [
  'postEntry',
  'reverseEntry',
  'createAccount',
  'manageParty',
  'createFiscalYear',
  'loadChartTemplate',
] as const satisfies readonly Permission[];

/**
 * Perfil del usuario de la sesión: quién es, en qué empresa, con qué rol y qué le
 * permite ese rol. Desde aquí se cambian el nombre y la contraseña y se gestiona la
 * verificación en dos pasos; lo demás es de solo lectura (`/api/me/` y los ejercicios).
 */
export function ProfileDialog({
  onClose,
  onOpenName,
  onOpenPassword,
  onOpenTwoFactor,
}: {
  onClose: () => void;
  onOpenName: () => void;
  onOpenPassword: () => void;
  onOpenTwoFactor: () => void;
}) {
  const { t } = useTranslation();
  const user = useCurrentUser();
  const { company } = user;
  const { data: years } = useFiscalYears(company.id);
  const today = useBusinessToday();
  const year = years ? fiscalYearContaining(years, today) : null;
  const name = stripControlChars(user.fullName).trim();
  const permissionsId = useId();
  const securityId = useId();
  const twoFactorOn = user.twoFactor?.enabled ?? false;

  return (
    <Dialog icon="user" title={t('profile.title')} onClose={onClose}>
      <div className={styles.identity}>
        <span className={styles.avatar} aria-hidden="true">
          {initials(user.fullName, user.email)}
        </span>
        <div className={styles.identityText}>
          {name && (
            <p className={styles.name}>
              <bdi>{name}</bdi>
            </p>
          )}
          <p className={styles.email}>
            <bdi>{stripControlChars(user.email)}</bdi>
          </p>
        </div>
        <button
          type="button"
          className={styles.edit}
          aria-label={t('profile.name.title')}
          title={t('profile.name.title')}
          onClick={onOpenName}
        >
          <Icon name="edit" size={18} />
        </button>
      </div>

      <dl className={styles.facts}>
        <div>
          <dt>{t('profile.company')}</dt>
          <dd>
            <bdi>{stripControlChars(company.name)}</bdi>
          </dd>
        </div>
        <div>
          <dt>{t('profile.address')}</dt>
          <dd className="num">{window.location.host}</dd>
        </div>
        <div>
          <dt>{t('profile.role')}</dt>
          <dd>{t(`roles.${company.role}`)}</dd>
        </div>
        <div>
          <dt>{t('profile.currency')}</dt>
          <dd className="num">{company.currency}</dd>
        </div>
        <div>
          <dt>{t('profile.fiscalYear')}</dt>
          {/* Las cifras no se parten; el texto de «ningún ejercicio», sí. */}
          <dd className={year ? 'num' : undefined}>
            {year
              ? year.startDate.slice(0, 4) === year.endDate.slice(0, 4)
                ? year.startDate.slice(0, 4)
                : `${year.startDate.slice(0, 4)}–${year.endDate.slice(0, 4)}`
              : t('profile.noFiscalYear')}
          </dd>
        </div>
        <div>
          <dt>{t('profile.timeZone')}</dt>
          <dd>{t('profile.timeZoneValue')}</dd>
        </div>
      </dl>

      <section className={styles.permissions} aria-labelledby={securityId}>
        <h3 id={securityId} className={styles.subtitle}>
          {t('profile.security')}
        </h3>
        <ul className={styles.permissionList}>
          <li className={styles.securityRow}>
            <Icon name="locked" size={18} />
            <span className={styles.securityName}>{t('login.password')}</span>
            <Button aria-label={t('password.change.title')} onClick={onOpenPassword}>
              {t('profile.changePassword')}
            </Button>
          </li>
          <li className={styles.securityRow}>
            <Icon name="security" size={18} />
            <span className={styles.securityName}>
              {t('twoFactor.title')}
              <span className={twoFactorOn ? styles.allowed : styles.notAllowed}>
                {t(twoFactorOn ? 'common.on' : 'common.off')}
              </span>
            </span>
            <Button
              aria-label={t(twoFactorOn ? 'profile.manageTwoFactor' : 'profile.enableTwoFactor')}
              onClick={onOpenTwoFactor}
            >
              {t(twoFactorOn ? 'profile.manage' : 'profile.enable')}
            </Button>
          </li>
        </ul>
      </section>

      <section className={styles.permissions} aria-labelledby={permissionsId}>
        <h3 id={permissionsId} className={styles.subtitle}>
          {t('profile.permissions')}
        </h3>
        <ul className={styles.permissionList}>
          {SHOWN_PERMISSIONS.map((permission) => {
            const allowed = can(company.role, permission);
            return (
              <li key={permission} className={styles.permission}>
                <span>{t(`profile.actions.${permission}`)}</span>
                <span className={allowed ? styles.allowed : styles.notAllowed}>
                  {allowed && <Icon name="check" />}
                  {allowed ? t('profile.allowed') : t('profile.notAllowed')}
                </span>
              </li>
            );
          })}
        </ul>
        <p className={styles.note}>{t('profile.permissionsNote')}</p>
      </section>

      <DialogActions>
        <Button onClick={onClose}>{t('profile.close')}</Button>
      </DialogActions>
    </Dialog>
  );
}
