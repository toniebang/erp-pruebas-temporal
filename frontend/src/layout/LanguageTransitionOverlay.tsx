import i18n from '../i18n';
import { LANGUAGE_TRANSITION_MS, useLanguageTransition } from './languageTransition';
import styles from './LanguageTransitionOverlay.module.css';

/**
 * Velo de carga mientras se cambia el idioma (ver ``languageTransition``). El texto va
 * ya en el idioma de destino. Anuncia el cambio a los lectores de pantalla y no atrapa
 * el foco: dura unos segundos y desaparece solo.
 */
export function LanguageTransitionOverlay() {
  const target = useLanguageTransition();
  if (target === null) return null;
  const t = i18n.getFixedT(target);

  return (
    <div
      className={styles.veil}
      role="status"
      aria-live="polite"
      lang={target}
      style={{ ['--transition-ms' as string]: `${LANGUAGE_TRANSITION_MS}ms` }}
    >
      <div className={styles.card}>
        <span className={styles.code} aria-hidden="true">
          {t(`language.short.${target}`)}
        </span>
        <p className={styles.title}>{t('language.switching.title')}</p>
        <p className={styles.subtitle}>{t('language.switching.subtitle')}</p>
        <div className={styles.track} aria-hidden="true">
          <div className={styles.bar} />
        </div>
      </div>
    </div>
  );
}
