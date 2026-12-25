import { useLayoutEffect, useState } from 'react';

/** Tema elegido en Ajustes. «system» sigue la preferencia del sistema operativo. */
export const THEME_PREFERENCES = ['light', 'atlantico', 'ureka', 'dark', 'system'] as const;
export type ThemePreference = (typeof THEME_PREFERENCES)[number];
export type Theme = Exclude<ThemePreference, 'system'>;

/** Clave heredada como valor inicial en este navegador. */
export const THEME_STORAGE_KEY = 'ohadaerp.theme';
const DEFAULT_PREFERENCE: ThemePreference = 'light';
const DARK_QUERY = '(prefers-color-scheme: dark)';

function isPreference(value: unknown): value is ThemePreference {
  return typeof value === 'string' && (THEME_PREFERENCES as readonly string[]).includes(value);
}

/** Lee la preferencia guardada; si el almacenamiento falla o tiene otra cosa, la de siempre. */
export function readThemePreference(key = THEME_STORAGE_KEY): ThemePreference {
  try {
    const stored =
      window.localStorage.getItem(key) ?? window.localStorage.getItem(THEME_STORAGE_KEY);
    return isPreference(stored) ? stored : DEFAULT_PREFERENCE;
  } catch {
    return DEFAULT_PREFERENCE;
  }
}

function systemPrefersDark(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches;
}

export function resolveTheme(preference: ThemePreference): Theme {
  if (preference === 'system') return systemPrefersDark() ? 'dark' : 'light';
  return preference;
}

/** Pone el tema en `<html data-theme>`: los tokens de `styles/tokens.css` hacen el resto. */
export function applyTheme(preference: ThemePreference): void {
  document.documentElement.dataset['theme'] = resolveTheme(preference);
}

// Una preferencia por usuario en el navegador del subdominio de la empresa.
export function useThemePreference(
  userId: string,
): [ThemePreference, (value: ThemePreference) => void] {
  const key = THEME_STORAGE_KEY + '.' + userId;
  const [selection, setSelection] = useState(() => ({ key, value: readThemePreference(key) }));
  const value = selection.key === key ? selection.value : readThemePreference(key);
  useLayoutEffect(() => {
    applyTheme(value);
    const media =
      value === 'system' && typeof window.matchMedia === 'function'
        ? window.matchMedia(DARK_QUERY)
        : undefined;
    const update = () => applyTheme(value);
    media?.addEventListener('change', update);
    return () => {
      media?.removeEventListener('change', update);
      applyTheme(readThemePreference());
    };
  }, [value]);
  return [
    value,
    (next) => {
      setSelection({ key, value: next });
      try {
        window.localStorage.setItem(key, next);
      } catch {
        // En modo privado estricto, solo durante esta sesión.
      }
    },
  ];
}
