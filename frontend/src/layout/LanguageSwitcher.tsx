import { useTranslation } from 'react-i18next';
import { changeLanguage } from '../i18n';
import { asLanguage, LANGUAGES } from '../i18n/languages';
import styles from './LanguageSwitcher.module.css';

/**
 * Selector de idioma (ES / FR / EN). Recuerda la elección en este navegador. Con
 * ``tone="text"`` muestra el nombre de cada idioma en su lengua (Español, Français…).
 */
export function LanguageSwitcher({ tone = 'dark' }: { tone?: 'light' | 'dark' | 'text' }) {
  const { t, i18n } = useTranslation();
  const current = asLanguage(i18n.language);

  return (
    <div
      role="group"
      aria-label={t('language.label')}
      className={`${styles.group} ${styles[tone]}`}
    >
      {LANGUAGES.map((language) => (
        <button
          key={language}
          type="button"
          lang={language}
          className={styles.option}
          aria-pressed={current === language}
          aria-label={tone === 'text' ? undefined : t(`language.${language}`)}
          onClick={() => void changeLanguage(language)}
        >
          {tone === 'text' ? t(`language.${language}`) : t(`language.short.${language}`)}
        </button>
      ))}
    </div>
  );
}
