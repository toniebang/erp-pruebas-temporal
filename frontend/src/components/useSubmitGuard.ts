import { useCallback, useRef } from 'react';

/**
 * Guarda síncrona contra envíos dobles. `isPending` de TanStack refleja el último render:
 * dos envíos procesados antes de repintar lo verían en `false` y mandarían dos peticiones.
 * Esta guarda se marca en el mismo instante del primer envío y se libera al terminar.
 */
export function useSubmitGuard() {
  const inFlight = useRef(false);
  /** Devuelve `true` si se puede enviar (y marca el envío en curso). */
  const acquire = useCallback(() => {
    if (inFlight.current) return false;
    inFlight.current = true;
    return true;
  }, []);
  const release = useCallback(() => {
    inFlight.current = false;
  }, []);
  return { acquire, release };
}
