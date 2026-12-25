import { describe, expect, it } from 'vitest';
import { ApiError } from '../api/errors';
import {
  isTransientError,
  MAX_AUTO_RETRY_WAIT_SECONDS,
  retryDelay,
  shouldRetry,
} from './queryClient';

const error = (
  kind: ConstructorParameters<typeof ApiError>[0],
  retryAfterSeconds: number | null = null,
) => new ApiError(kind, { retryAfterSeconds });

describe('errores transitorios y reintentos de las consultas', () => {
  it('el 429 es transitorio (decisión del usuario): los datos cargados se siguen viendo', () => {
    expect(isTransientError(error('rateLimited'))).toBe(true);
    for (const kind of ['network', 'serverBusy', 'server'] as const) {
      expect(isTransientError(error(kind)), kind).toBe(true);
    }
    for (const kind of [
      'forbidden',
      'notFound',
      'validation',
      'conflict',
      'sessionExpired',
    ] as const) {
      expect(isTransientError(error(kind)), kind).toBe(false);
    }
    expect(isTransientError(new Error('x'))).toBe(false);
  });

  it('el 429 se reintenta hasta 3 veces si la espera pedida cabe en un minuto', () => {
    expect(shouldRetry(0, error('rateLimited', 9))).toBe(true);
    expect(shouldRetry(2, error('rateLimited'))).toBe(true);
    expect(shouldRetry(3, error('rateLimited', 9))).toBe(false);
    expect(shouldRetry(0, error('rateLimited', MAX_AUTO_RETRY_WAIT_SECONDS))).toBe(true);
    expect(shouldRetry(0, error('rateLimited', MAX_AUTO_RETRY_WAIT_SECONDS + 1))).toBe(false);
    expect(shouldRetry(0, error('forbidden'))).toBe(false);
  });

  it('el reintento espera exactamente lo que dice Retry-After', () => {
    expect(retryDelay(1, error('rateLimited', 9))).toBe(9_000);
    expect(retryDelay(1, error('serverBusy', 60))).toBe(60_000);
    // Retry-After 0: espera mínima de 1 s (nunca ráfagas de reintentos inmediatos).
    expect(retryDelay(1, error('rateLimited', 0))).toBe(1_000);
    // Sin Retry-After: espera creciente con tope.
    expect(retryDelay(1, error('rateLimited'))).toBe(2_000);
    expect(retryDelay(10, error('network'))).toBe(15_000);
  });
});
