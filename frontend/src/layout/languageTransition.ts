import { useSyncExternalStore } from 'react';
import i18n, { changeLanguage } from '../i18n';
import { asLanguage, type Language } from '../i18n/languages';

/**
 * Transición al cambiar el idioma dentro de la aplicación (decisión del usuario): una
 * pantalla de carga de unos 3 segundos. El idioma se cambia detrás del velo, cuando ya
 * es opaco, y el velo se retira al final.
 */
export const LANGUAGE_TRANSITION_MS = 3000;
/** Tiempo hasta que el velo es opaco: entonces se cambia el idioma por debajo. */
export const LANGUAGE_SWAP_DELAY_MS = 250;

type State = { target: Language | null };

let state: State = { target: null };
const listeners = new Set<() => void>();

function setState(next: State) {
  state = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Cambia el idioma con la transición. No hace nada si ya está en ese idioma o si hay
 * otra transición en curso. */
export function switchLanguage(language: Language): void {
  if (state.target !== null || asLanguage(i18n.language) === language) return;
  setState({ target: language });
  window.setTimeout(() => void changeLanguage(language), LANGUAGE_SWAP_DELAY_MS);
  window.setTimeout(() => setState({ target: null }), LANGUAGE_TRANSITION_MS);
}

/** Idioma de destino mientras dura la transición; ``null`` si no hay ninguna. */
export function useLanguageTransition(): Language | null {
  return useSyncExternalStore(subscribe, () => state.target);
}
