/**
 * Token del enlace de un correo (`…#token=…&lang=…`): invitaciones (D-152 y D-193) y
 * contraseña olvidada (D-266).
 *
 * El backend lo pone en el fragmento: el navegador no lo envía al servidor ni en
 * `Referer`. Aquí se lee una sola vez y se quita de la dirección en el acto con
 * `history.replaceState` (no queda en el historial, en los marcadores ni en una captura
 * de pantalla). Solo vive en la memoria de esta pestaña: nunca en localStorage,
 * sessionStorage, la caché de datos ni los registros. Al recargar la página se pierde y
 * hay que volver a abrir el enlace del correo.
 *
 * `lang` es el idioma del correo (D-193): la página se abre en él si es uno de los
 * admitidos (comparación exacta con `LANGUAGES`; cualquier otro valor se ignora y nunca se
 * pinta ni se guarda).
 */
import { isLanguage, type Language } from '../i18n/languages';

/** Lo mínimo de `window` que hace falta (las pruebas pasan uno falso). */
export interface UrlWindow {
  location: Pick<Location, 'hash' | 'pathname' | 'search'>;
  history: Pick<History, 'replaceState' | 'state'>;
}

function fragmentValue(hash: string, name: string): string | null {
  return new URLSearchParams(hash.startsWith('#') ? hash.slice(1) : hash).get(name);
}

/** Idioma del fragmento (`&lang=…`), o null si no hay o no es uno de los admitidos. */
export function languageFromHash(hash: string): Language | null {
  const value = fragmentValue(hash, 'lang');
  return isLanguage(value) ? value : null;
}

export interface LinkToken {
  /** Token del fragmento (`#token=…`), o null si no hay o no tiene el formato. */
  fromHash: (hash: string) => string | null;
  /**
   * Lee el token del fragmento de la dirección y lo quita de ella (conserva la ruta, la
   * consulta y el estado del historial del enrutador). Idempotente: si ya se leyó,
   * devuelve el que se guardó en memoria (el modo estricto de React llama dos veces a los
   * inicializadores). Cualquier fragmento se quita, válido o no.
   */
  capture: (win?: UrlWindow) => string | null;
  /** Idioma del último enlace leído por `capture`, o null. Se llama después de leerlo. */
  language: () => Language | null;
  /** Olvida el token (ya usado o pantalla abandonada). */
  forget: () => void;
}

/** Lector del token de un tipo de enlace, con el formato que admite el backend. */
export function createLinkToken(pattern: RegExp): LinkToken {
  let captured: string | null = null;
  let capturedLanguage: Language | null = null;
  const fromHash = (hash: string) => {
    const value = fragmentValue(hash, 'token');
    return value !== null && pattern.test(value) ? value : null;
  };
  return {
    fromHash,
    capture: (win = window) => {
      const { hash, pathname, search } = win.location;
      if (hash !== '') {
        win.history.replaceState(win.history.state, '', `${pathname}${search}`);
        // Un enlace nuevo sustituye al anterior, también si está mal copiado.
        captured = fromHash(hash);
        capturedLanguage = languageFromHash(hash);
      }
      return captured;
    },
    language: () => capturedLanguage,
    forget: () => {
      captured = null;
      capturedLanguage = null;
    },
  };
}
