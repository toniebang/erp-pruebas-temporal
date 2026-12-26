import { useState } from 'react';

/**
 * Menú lateral plegado o desplegado (D-192). Se recuerda en este navegador (no es un dato
 * sensible ni depende del usuario): `"1"` plegado; cualquier otra cosa, desplegado.
 */
export const NAV_COLLAPSED_STORAGE_KEY = 'ohadaerp.navCollapsed';

/** Sección «Administración» plegada (D-295): misma forma de recordarlo. */
export const NAV_SYSTEM_CLOSED_STORAGE_KEY = 'ohadaerp.navSystemClosed';

function readFlag(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === '1';
  } catch {
    return false;
  }
}

export const readNavCollapsed = () => readFlag(NAV_COLLAPSED_STORAGE_KEY);

function useStoredFlag(key: string): [boolean, () => void] {
  const [on, setOn] = useState(() => readFlag(key));
  const toggle = () => {
    const next = !on;
    setOn(next);
    try {
      if (next) window.localStorage.setItem(key, '1');
      else window.localStorage.removeItem(key);
    } catch {
      // En modo privado estricto, solo durante esta visita.
    }
  };
  return [on, toggle];
}

export const useNavCollapsed = () => useStoredFlag(NAV_COLLAPSED_STORAGE_KEY);
export const useNavSystemClosed = () => useStoredFlag(NAV_SYSTEM_CLOSED_STORAGE_KEY);
