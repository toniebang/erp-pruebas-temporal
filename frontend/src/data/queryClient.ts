/**
 * Caché de datos del servidor (TanStack Query).
 *
 * Reglas:
 * - Toda clave de datos de empresa empieza por `['company', idEmpresa, …]`
 *   (`queryKeys.ts`), con el id de la empresa de la sesión (`/api/me/`). La empresa es la
 *   de la dirección (D-111): cada empresa tiene su propio origen y, con él, su propia
 *   caché en memoria; no se cambia de empresa dentro de una pestaña.
 * - Al cerrar sesión (o al terminar la sesión) se borra todo.
 * - Solo se reintentan los fallos transitorios (sin conexión, servidor ocupado, 5xx y
 *   429, decisión del usuario del 2026-12-09); un 400/403/404 no mejora al repetirlo. Si
 *   el servidor indica `Retry-After`, el reintento espera ese tiempo (1 s como mínimo); si pide esperar más
 *   de un minuto, no se reintenta solo (el usuario ve el aviso y pulsa «Reintentar»).
 *   Las escrituras no se reintentan solas: el usuario ve el error y decide (el
 *   formulario conserva lo escrito).
 */
import { QueryClient } from '@tanstack/react-query';
import type { ApiClient } from '../api/client';
import { type ApiErrorKind, isApiError } from '../api/errors';

const TRANSIENT: ReadonlySet<ApiErrorKind> = new Set([
  'network',
  'serverBusy',
  'server',
  'rateLimited',
]);
const MAX_RETRIES = 3;
/** Espera máxima de un reintento automático (`Retry-After` mayor: no se reintenta solo). */
export const MAX_AUTO_RETRY_WAIT_SECONDS = 60;

/**
 * Fallo transitorio (sin conexión, servidor ocupado, 5xx, 429): puede salir bien al
 * repetir, y los datos ya cargados se siguen mostrando con un aviso.
 */
export function isTransientError(error: unknown): boolean {
  return isApiError(error) && TRANSIENT.has(error.kind);
}

export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (!isApiError(error) || !isTransientError(error) || failureCount >= MAX_RETRIES) return false;
  const wait = error.retryAfterSeconds;
  return wait === null || wait <= MAX_AUTO_RETRY_WAIT_SECONDS;
}

/** Espera mínima de un reintento con `Retry-After` (un 0 no provoca ráfagas). */
export const MIN_AUTO_RETRY_WAIT_SECONDS = 1;
/** Un `Retry-After` mayor (una hora) se muestra como «más tarde», no en segundos. */
export const MAX_SHOWN_RETRY_WAIT_SECONDS = 3600;

export function retryDelay(attempt: number, error: unknown): number {
  if (isApiError(error) && error.retryAfterSeconds !== null) {
    const seconds = Math.min(error.retryAfterSeconds, MAX_AUTO_RETRY_WAIT_SECONDS);
    return Math.max(MIN_AUTO_RETRY_WAIT_SECONDS, seconds) * 1000;
  }
  return Math.min(1000 * 2 ** attempt, 15_000);
}

export function createQueryClient(options: { retry?: boolean } = {}): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: options.retry === false ? false : shouldRetry,
        retryDelay,
        staleTime: 30_000,
      },
      mutations: { retry: false },
    },
  });
}

/** Liga la caché a la sesión. Devuelve la función que deshace la suscripción. */
export function bindQueryClient(queryClient: QueryClient, client: ApiClient): () => void {
  return client.subscribe((event) => {
    if (event.type === 'ended') queryClient.clear();
  });
}
