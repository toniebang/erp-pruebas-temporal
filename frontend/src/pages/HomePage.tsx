import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { apiConfig } from '../api/config';
import { useCurrentUser } from '../auth/authContext';
import { Icon } from '../components/Icon';
import { can } from '../company/permissions';
import { DashboardHome } from '../dashboard/DashboardHome';
import { ENTRIES_PATH, NEW_ENTRY_PATH } from '../entries/links';
import { useBusinessToday } from '../format/useBusinessToday';
import { useFormat } from '../format/useFormat';
import { firstName } from '../layout/initials';
import { PARTIES_PATH } from '../parties/links';
import { dayPart, hourIn } from './greeting';
import styles from './HomePage.module.css';

/** Se vuelve a mirar la hora cada minuto: el saludo cambia solo al pasar de franja. */
const CLOCK_TICK_MS = 60_000;

function useBusinessHour(): number {
  const [hour, setHour] = useState(() => hourIn(apiConfig.businessTimeZone));
  useEffect(() => {
    const timer = setInterval(() => setHour(hourIn(apiConfig.businessTimeZone)), CLOCK_TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return hour;
}

interface QuickLink {
  key: 'newEntry' | 'entries' | 'journal' | 'parties' | 'chart' | 'periods';
  to: string;
}

/**
 * Inicio. Quien tiene acceso al dashboard (`can_view_dashboard` de `/api/me/`: siempre
 * los administradores) ve el dashboard EN LUGAR de la Inicio de siempre (P-C2); los
 * demás, la de siempre, sin pedir ninguna cifra.
 */
export function HomePage() {
  const user = useCurrentUser();
  return user.canViewDashboard === true ? <DashboardHome /> : <ClassicHome />;
}

/** Inicio de siempre: saludo según la hora de Malabo, la fecha de hoy y accesos directos. */
export function ClassicHome() {
  const { t } = useTranslation();
  const user = useCurrentUser();
  const { company } = user;
  const format = useFormat();
  const hour = useBusinessHour();
  const today = useBusinessToday();
  const quickId = useId();

  const greeting = t(`home.greeting.${dayPart(hour)}`);
  const name = firstName(user.fullName);
  const longDate = new Intl.DateTimeFormat(format.locale, {
    dateStyle: 'full',
    timeZone: 'UTC',
  }).format(new Date(`${today}T00:00:00Z`));
  const links: QuickLink[] = [
    ...(can(company.role, 'postEntry')
      ? [{ key: 'newEntry', to: NEW_ENTRY_PATH } satisfies QuickLink]
      : []),
    { key: 'entries', to: ENTRIES_PATH },
    { key: 'journal', to: '/journal' },
    { key: 'parties', to: PARTIES_PATH },
    { key: 'chart', to: '/chart-of-accounts' },
    { key: 'periods', to: '/periods' },
  ];

  return (
    <section className={styles.page}>
      <header className={styles.hero}>
        <p className={styles.date}>{t('home.today', { date: longDate })}</p>
        <h1 className={styles.greeting}>
          {name
            ? t('home.withName', { greeting, name, interpolation: { escapeValue: false } })
            : greeting}
        </h1>
      </header>

      <section aria-labelledby={quickId} className={styles.quick}>
        <h2 id={quickId}>{t('home.quick')}</h2>
        <ul className={styles.links}>
          {links.map((link) => (
            <li key={link.key}>
              <Link to={link.to} className={styles.link}>
                <span className={styles.linkText}>
                  <span className={styles.linkTitle}>{t(`home.links.${link.key}.title`)}</span>
                  <span className={styles.linkHelp}>{t(`home.links.${link.key}.text`)}</span>
                </span>
                <Icon name="arrowRight" className={styles.arrow} />
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </section>
  );
}
