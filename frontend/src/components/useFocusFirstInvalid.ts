import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Tras validar, lleva el foco al primer campo con error (`aria-invalid`), una vez
 * pintados los mensajes. Devuelve la referencia del formulario y la función que lo pide.
 */
export function useFocusFirstInvalid() {
  const formRef = useRef<HTMLFormElement>(null);
  const [request, setRequest] = useState(0);
  useEffect(() => {
    if (request === 0) return;
    formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [request]);
  const focusFirstInvalid = useCallback(() => setRequest((value) => value + 1), []);
  return { formRef, focusFirstInvalid };
}
