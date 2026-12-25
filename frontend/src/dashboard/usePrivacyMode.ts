import { useCallback, useState } from 'react';

/**
 * Modo privacidad del dashboard (D-188, P-C3): cifras ocultas o visibles. Se recuerda en
 * este navegador, como el menú plegado (no depende del usuario ni es un dato sensible):
 * `"1"` ocultas; cualquier otra cosa, visibles. Si se dejó oculto, arranca oculto.
 */
export const DASHBOARD_HIDDEN_STORAGE_KEY = 'ohadaerp.dashboardHidden';

/** Atajo para ocultar y mostrar las cifras: Ctrl+Mayús+H (P-C3). */
export const PRIVACY_SHORTCUT = { key: 'h', ctrl: true, shift: true } as const;

export function readDashboardHidden(): boolean {
  try {
    return window.localStorage.getItem(DASHBOARD_HIDDEN_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

export function usePrivacyMode(): [boolean, () => void] {
  const [hidden, setHidden] = useState(readDashboardHidden);
  const toggle = useCallback(() => {
    setHidden((current) => {
      const next = !current;
      try {
        if (next) window.localStorage.setItem(DASHBOARD_HIDDEN_STORAGE_KEY, '1');
        else window.localStorage.removeItem(DASHBOARD_HIDDEN_STORAGE_KEY);
      } catch {
        // En modo privado estricto, solo durante esta visita.
      }
      return next;
    });
  }, []);
  return [hidden, toggle];
}
