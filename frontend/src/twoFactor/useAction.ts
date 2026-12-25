import { useCallback, useState } from 'react';
import { useSubmitGuard } from '../components/useSubmitGuard';

/**
 * Una petición en curso con su error. No es una escritura de TanStack Query a propósito:
 * la contraseña, el secreto y los códigos no deben quedar en su caché.
 */
export function useAction() {
  const { acquire, release } = useSubmitGuard();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const run = useCallback(
    async <T>(work: () => Promise<T>, onSuccess: (result: T) => void) => {
      if (!acquire()) return;
      setBusy(true);
      setError(null);
      try {
        onSuccess(await work());
      } catch (failure) {
        setError(failure);
      } finally {
        release();
        setBusy(false);
      }
    },
    [acquire, release],
  );
  const clearError = useCallback(() => setError(null), []);
  return { busy, error, run, clearError };
}

export type Action = ReturnType<typeof useAction>;
