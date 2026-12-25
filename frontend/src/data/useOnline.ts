import { onlineManager } from '@tanstack/react-query';
import { useSyncExternalStore } from 'react';

/** Si el navegador cree tener conexión (el mismo dato que usa la caché para pausar). */
export function useOnline(): boolean {
  return useSyncExternalStore(
    (listener) => onlineManager.subscribe(listener),
    () => onlineManager.isOnline(),
  );
}
