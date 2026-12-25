import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { LanguageSwitcher } from '../layout/LanguageSwitcher';
import { LoginIllustration } from '../pages/LoginIllustration';
import styles from '../pages/LoginPage.module.css';

/** Pantalla sin sesión con el mismo aspecto que el acceso. */
export function AccessScreen({
  title,
  intro,
  children,
}: {
  title: string;
  intro?: string | undefined;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <main className={styles.screen}>
      <LoginIllustration />
      <p className={styles.brand}>{t('app.name')}</p>
      <div className={styles.panel}>
        <div className={styles.heading}>
          <h1 className={styles.longTitle}>{title}</h1>
          {intro !== undefined && <p className={styles.intro}>{intro}</p>}
        </div>
        {children}
      </div>
      <div className={styles.languages}>
        <LanguageSwitcher tone="text" />
      </div>
    </main>
  );
}
