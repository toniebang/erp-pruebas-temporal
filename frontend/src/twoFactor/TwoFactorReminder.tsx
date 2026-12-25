import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation } from 'react-router';
import { useCurrentUser } from '../auth/authContext';
import { Icon } from '../components/Icon';
import { LockSwitch } from '../components/LockSwitch';
import { useFormat } from '../format/useFormat';
import { HOME_PAGE_PATH } from '../pages/homePath';
import styles from './TwoFactor.module.css';

/**
 * Durante el plazo: para qué sirve la verificación en dos pasos y hasta cuándo se puede
 * trabajar sin ella. La explicación solo sale en Inicio; en el resto, el aviso breve. Al
 * activarla, se queda con el candado cerrado hasta cambiar de pantalla.
 */
export function TwoFactorReminder({ onOpen }: { onOpen: () => void }) {
  const { t } = useTranslation();
  const format = useFormat();
  const titleId = useId();
  const { pathname } = useLocation();
  const { twoFactor } = useCurrentUser();
  /** Pantalla en la que se ha visto el aviso pendiente. */
  const [seenAt, setSeenAt] = useState<string | null>(null);

  const enabled = twoFactor?.enabled ?? false;
  const deadline = twoFactor?.required && !enabled ? twoFactor.deadline : null;
  const nextSeenAt = deadline !== null || seenAt === pathname ? pathname : null;
  if (seenAt !== nextSeenAt) setSeenAt(nextSeenAt);

  if (deadline === null && !(enabled && seenAt === pathname)) return null;
  return (
    <section className={styles.reminder} aria-labelledby={titleId}>
      <div className={styles.reminderText}>
        <h2 id={titleId}>
          <Icon name="locked" size={22} />
          {t(enabled ? 'twoFactor.reminder.done' : 'twoFactor.reminder.title')}
        </h2>
        {enabled && <p>{t('twoFactor.reminder.doneText')}</p>}
        {!enabled && pathname === HOME_PAGE_PATH && <p>{t('twoFactor.reminder.why')}</p>}
        {deadline !== null && (
          <p className={styles.deadline}>
            {t('twoFactor.mandatoryBefore', { date: format.dateTime(deadline) })}
          </p>
        )}
      </div>
      <LockSwitch
        label={t('twoFactor.title')}
        locked={enabled}
        hint={enabled ? undefined : t('twoFactor.setup.start')}
        onClick={onOpen}
      />
    </section>
  );
}
