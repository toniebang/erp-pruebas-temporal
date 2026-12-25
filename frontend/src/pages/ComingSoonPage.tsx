import { useTranslation } from 'react-i18next';
import type { ModuleDefinition } from '../app/modules';
import { Notice } from '../components/Notice';
import styles from './Page.module.css';

/** Pantalla provisional de un módulo que aún no existe. */
export function ComingSoonPage({ module }: { module: ModuleDefinition }) {
  const { t } = useTranslation();
  return (
    <section className={styles.page}>
      <h1>{t(module.labelKey)}</h1>
      <Notice>
        <strong>{t('comingSoon.title')}</strong> {t('comingSoon.text')}
      </Notice>
    </section>
  );
}
