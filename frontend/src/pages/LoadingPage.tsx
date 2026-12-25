import { useTranslation } from 'react-i18next';
import { BalanceLoader } from '../components/BalanceLoader';
import styles from './LoadingPage.module.css';

export function LoadingPage() {
  const { t } = useTranslation();
  return (
    <main className={styles.page}>
      <BalanceLoader large>{t('app.loadingSession')}</BalanceLoader>
    </main>
  );
}
