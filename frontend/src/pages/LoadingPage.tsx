import { useTranslation } from 'react-i18next';
import styles from './LoginPage.module.css';

export function LoadingPage() {
  const { t } = useTranslation();
  return (
    <main className={styles.screen}>
      <p role="status">{t('app.loadingSession')}</p>
    </main>
  );
}
