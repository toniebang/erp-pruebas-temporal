import { useState } from 'react';

/**
 * Menú lateral plegado o desplegado (D-192). Se recuerda en este navegador (no es un dato
 * sensible ni depende del usuario): `"1"` plegado; cualquier otra cosa, desplegado.
 */
export const NAV_COLLAPSED_STORAGE_KEY = 'ohadaerp.navCollapsed';

export function readNavCollapsed(): boolean {
  try {
    return window.localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

export function useNavCollapsed(): [boolean, () => void] {
  const [collapsed, setCollapsed] = useState(readNavCollapsed);
  const toggle = () => {
    const next = !collapsed;
    setCollapsed(next);
    try {
      if (next) window.localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, '1');
      else window.localStorage.removeItem(NAV_COLLAPSED_STORAGE_KEY);
    } catch {
      // En modo privado estricto, solo durante esta visita.
    }
  };
  return [collapsed, toggle];
}
