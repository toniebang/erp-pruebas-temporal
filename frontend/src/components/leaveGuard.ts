import { createContext, type RefObject, useContext, useEffect, useRef, useState } from 'react';

/**
 * Salir de un cuadro o panel sin perder lo escrito: `leave(accion)` ejecuta la acción si
 * no hay cambios; si los hay, primero pregunta. Fuera de un cuadro la ejecuta sin más.
 */
export const LeaveContext = createContext<(action: () => void) => void>((action) => {
  action();
});

export const useLeave = () => useContext(LeaveContext);

type FormControl = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

const valueOf = (control: FormControl) =>
  control instanceof HTMLInputElement && ['checkbox', 'radio'].includes(control.type)
    ? String(control.checked)
    : control.value;

/**
 * Compara cada campo con el valor que tenía justo antes de que el usuario lo tocara. Así
 * vale para cualquier formulario (también los que cargan datos o cambian de campos), y si
 * se deja todo como estaba no hay nada que avisar. `dirty` cubre lo que ya no está en
 * pantalla, p. ej. un paso de confirmación que sustituye a los campos. Con `keepsDraft`
 * solo se pregunta al cerrar la pestaña: la pantalla conserva lo escrito.
 */
export function useLeaveGuard(
  ref: RefObject<HTMLDialogElement | null>,
  { dirty = false, keepsDraft = false } = {},
) {
  const initial = useRef(new Map<FormControl, string>());
  const dirtyRef = useRef(dirty);
  const [pending, setPending] = useState<{ action: () => void } | null>(null);

  useEffect(() => {
    dirtyRef.current = dirty;
  }, [dirty]);

  const changed = () =>
    dirtyRef.current ||
    [...initial.current].some(
      ([control, value]) => control.isConnected && valueOf(control) !== value,
    );
  const changedRef = useRef(changed);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    const remember = () => {
      for (const control of dialog.querySelectorAll<FormControl>('input, select, textarea'))
        if (control.closest('dialog') === dialog && !initial.current.has(control))
          initial.current.set(control, valueOf(control));
    };
    // En la fase de captura: antes de que el campo cambie.
    const events = ['focusin', 'pointerdown', 'keydown', 'beforeinput'] as const;
    for (const name of events) dialog.addEventListener(name, remember, true);
    // Cerrar o recargar la pestaña: el navegador pregunta con su propio texto.
    const onUnload = (event: BeforeUnloadEvent) => {
      if (changedRef.current()) event.preventDefault();
    };
    window.addEventListener('beforeunload', onUnload);
    return () => {
      for (const name of events) dialog.removeEventListener(name, remember, true);
      window.removeEventListener('beforeunload', onUnload);
    };
  }, [ref]);

  return {
    leave: (action: () => void) => {
      if (!keepsDraft && changed()) setPending({ action });
      else action();
    },
    pending,
    stay: () => setPending(null),
    discard: () => {
      setPending(null);
      pending?.action();
    },
  };
}
