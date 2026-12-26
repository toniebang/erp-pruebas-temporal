import { type KeyboardEvent, type ReactNode, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useCurrentUser } from '../auth/authContext';
import { Icon, type IconName } from '../components/Icon';
import { asLanguage, LANGUAGES } from '../i18n/languages';
import { switchLanguage } from './languageTransition';
import { THEME_PREFERENCES, useThemePreference } from '../theme/theme';
import styles from './SettingsMenu.module.css';

const ITEM = '[role="menuitem"], [role="menuitemradio"]';

type Section = 'language' | 'theme';

/**
 * Icono de ajustes del pie del menú lateral (D-295): abre hacia arriba un menú con el idioma
 * y el tema plegados —cada uno enseña el que está puesto y se despliega al pulsarlo, uno a la
 * vez— y «Ver perfil» abajo, lo más cerca del icono. Dentro de la aplicación el idioma solo
 * se cambia aquí; las páginas sin sesión conservan su selector. La contraseña y la
 * verificación en dos pasos están en el perfil.
 * Menú accesible: flechas arriba y abajo, derecha e izquierda para desplegar y plegar,
 * Inicio/Fin, Esc cierra y devuelve el foco al botón; un clic fuera o Tab lo cierran.
 */
export function SettingsMenu({ onOpenProfile }: { onOpenProfile: () => void }) {
  const { t, i18n } = useTranslation();
  const currentLanguage = asLanguage(i18n.language);
  const [open, setOpen] = useState(false);
  const [section, setSection] = useState<Section | null>(null);
  const user = useCurrentUser();
  const [theme, setTheme] = useThemePreference(user.id);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    menuRef.current?.querySelector<HTMLElement>('[data-first]')?.focus();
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

  const toggle = () => {
    setSection(null);
    setOpen((value) => !value);
  };

  /** Una sección plegada: icono, nombre y lo que está puesto; al pulsarla, sus opciones. */
  const fold = (
    key: Section,
    icon: IconName,
    label: string,
    current: string,
    options: ReactNode,
  ) => {
    const expanded = section === key;
    return (
      <div role="none" className={styles.section} data-expanded={expanded}>
        {/* Las opciones van encima: el menú crece hacia arriba y la fila no se mueve. */}
        {expanded && (
          <div id={`${menuId}-${key}`} role="group" aria-label={label} className={styles.options}>
            {options}
          </div>
        )}
        <button
          type="button"
          role="menuitem"
          tabIndex={-1}
          data-section={key}
          aria-label={`${label}, ${current}`}
          aria-expanded={expanded}
          aria-controls={expanded ? `${menuId}-${key}` : undefined}
          className={styles.item}
          onClick={() => setSection(expanded ? null : key)}
        >
          <Icon name={icon} className={styles.icon} />
          <span>{label}</span>
          <span className={styles.current}>{current}</span>
          <Icon name="chevronDown" size={16} className={styles.chevron} />
        </button>
      </div>
    );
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
      case 'ArrowRight':
      case 'ArrowLeft': {
        const key = (document.activeElement as HTMLElement).dataset['section'];
        if (key !== 'language' && key !== 'theme') break;
        event.preventDefault();
        setSection(event.key === 'ArrowRight' ? key : null);
        break;
      }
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
        onClick={toggle}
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
          {fold(
            'language',
            'language',
            t('language.label'),
            t(`language.${currentLanguage}`),
            LANGUAGES.map((language) => (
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
            )),
          )}
          {fold(
            'theme',
            'theme',
            t('settings.theme'),
            t(`settings.themes.${theme}`),
            THEME_PREFERENCES.map((value) => (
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
                  <span className={styles.code}>
                    <Icon name="monitor" className={styles.icon} />
                  </span>
                ) : (
                  <span aria-hidden="true" className={styles.preview} data-palette={value} />
                )}
                <span>{t(`settings.themes.${value}`)}</span>
                {theme === value && <Icon name="check" className={styles.check} />}
              </button>
            )),
          )}
          <div className={styles.separator} role="separator" />
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            data-first=""
            className={styles.item}
            onClick={() => {
              close(false);
              onOpenProfile();
            }}
          >
            <Icon name="user" className={styles.icon} />
            <span>{t('settings.profile')}</span>
          </button>
        </div>
      )}
    </div>
  );
}
