import { useEffect, useRef } from 'react';

export interface Shortcut {
  /** Tecla (event.key, sin distinguir mayúsculas). */
  key: string;
  /** Ctrl en Windows/Linux; también acepta Cmd en macOS. */
  ctrl: boolean;
  /** Mayús (por defecto, sin ella). */
  shift?: boolean;
}

export function matchesShortcut(event: KeyboardEvent, shortcut: Shortcut): boolean {
  const ctrlPressed = event.ctrlKey || event.metaKey;
  return (
    ctrlPressed === shortcut.ctrl &&
    !event.altKey &&
    event.shiftKey === (shortcut.shift ?? false) &&
    event.key.toLowerCase() === shortcut.key.toLowerCase()
  );
}

/**
 * Atajo global. Se captura en la fase de captura y con preventDefault para que el
 * navegador no ejecute su propia función (Ctrl K abre la barra de búsqueda en algunos).
 */
export function useShortcut(shortcut: Shortcut, handler: () => void): void {
  const handlerRef = useRef(handler);
  useEffect(() => {
    handlerRef.current = handler;
  }, [handler]);

  const { key, ctrl, shift = false } = shortcut;
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!matchesShortcut(event, { key, ctrl, shift })) return;
      event.preventDefault();
      handlerRef.current();
    };
    window.addEventListener('keydown', onKeyDown, { capture: true });
    return () => window.removeEventListener('keydown', onKeyDown, { capture: true });
  }, [key, ctrl, shift]);
}
