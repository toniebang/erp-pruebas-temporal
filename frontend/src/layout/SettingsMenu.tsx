import { type KeyboardEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { useCurrentUser } from '../auth/authContext';
import { Icon } from '../components/Icon';
import { can } from '../company/permissions';
import { DASHBOARD_ACCESS_PATH } from '../dashboard/links';
import { asLanguage, LANGUAGES } from '../i18n/languages';
import { switchLanguage } from './languageTransition';
import { THEME_PREFERENCES, useThemePreference } from '../theme/theme';
import styles from './SettingsMenu.module.css';

const ITEM = '[role="menuitem"], [role="menuitemradio"]';

/**
 * Icono de ajustes del pie del menú lateral: abre un menú con «Ver perfil», el acceso al
 * dashboard, el tema y el idioma de la interfaz (dentro de la aplicación el idioma solo se
 * cambia aquí; las páginas sin sesión, como el inicio de sesión, conservan su selector).
 * La contraseña y la verificación en dos pasos están en el perfil.
 * Menú accesible: flechas, Inicio/Fin, Esc cierra y devuelve el foco al botón; un clic
 * fuera o Tab lo cierran.
 */
export function SettingsMenu({ onOpenProfile }: { onOpenProfile: () => void }) {
  const { t, i18n } = useTranslation();
  const currentLanguage = asLanguage(i18n.language);
  const [open, setOpen] = useState(false);
  const user = useCurrentUser();
  const navigate = useNavigate();
  const [theme, setTheme] = useThemePreference(user.id);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const themeLabelId = useId();
  const languageLabelId = useId();

  useEffect(() => {
    if (!open) return;
    menuRef.current?.querySelector<HTMLElement>(ITEM)?.focus();
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const close = (returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) buttonRef.current?.focus();
  };

  const onMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLElement>(ITEM) ?? []);
    const index = items.indexOf(document.activeElement as HTMLElement);
    const focusAt = (next: number) => items[(next + items.length) % items.length]?.focus();
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        focusAt(index + 1);
        break;
      case 'ArrowUp':
        event.preventDefault();
        focusAt(index - 1);
        break;
      case 'Home':
        event.preventDefault();
        focusAt(0);
        break;
      case 'End':
        event.preventDefault();
        focusAt(items.length - 1);
        break;
      case 'Escape':
        event.preventDefault();
        close(true);
        break;
      case 'Tab':
        setOpen(false);
        break;
    }
  };

  return (
    <div className={styles.wrapper}>
      <button
        ref={buttonRef}
        type="button"
        className={styles.trigger}
        aria-label={t('settings.open')}
        title={t('settings.open')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        <Icon name="settings" />
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={t('settings.menu')}
          className={styles.menu}
          onKeyDown={onMenuKeyDown}
        >
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={styles.item}
            onClick={() => {
              close(false);
              onOpenProfile();
            }}
          >
            <Icon name="user" className={styles.icon} />
            <span>{t('settings.profile')}</span>
          </button>
          {can(user.company.role, 'manageDashboard') && (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={styles.item}
              onClick={() => {
                close(false);
                void navigate(DASHBOARD_ACCESS_PATH);
              }}
            >
              <Icon name="home" className={styles.icon} />
              <span>{t('settings.dashboardAccess')}</span>
            </button>
          )}
          <div className={styles.separator} role="separator" />
          <p id={themeLabelId} className={styles.groupLabel}>
            {t('settings.theme')}
          </p>
          <div role="group" aria-labelledby={themeLabelId}>
            {THEME_PREFERENCES.map((value) => (
              <button
                key={value}
                type="button"
                role="menuitemradio"
                tabIndex={-1}
                aria-checked={theme === value}
                className={styles.item}
                onClick={() => setTheme(value)}
              >
                {value === 'system' ? (
                  <Icon name="monitor" className={styles.icon} />
                ) : (
                  <span aria-hidden="true" className={styles.preview} data-palette={value} />
                )}
                <span>{t(`settings.themes.${value}`)}</span>
                {theme === value && <Icon name="check" className={styles.check} />}
              </button>
            ))}
          </div>
          <div className={styles.separator} role="separator" />
          <p id={languageLabelId} className={styles.groupLabel}>
            {t('language.label')}
          </p>
          <div role="group" aria-labelledby={languageLabelId}>
            {LANGUAGES.map((language) => (
              <button
                key={language}
                type="button"
                role="menuitemradio"
                tabIndex={-1}
                lang={language}
                aria-checked={currentLanguage === language}
                className={styles.item}
                onClick={() => {
                  close(true);
                  switchLanguage(language);
                }}
              >
                <span aria-hidden="true" className={styles.code}>
                  {t(`language.short.${language}`)}
                </span>
                <span>{t(`language.${language}`)}</span>
                {currentLanguage === language && <Icon name="check" className={styles.check} />}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
