import type { TFunction } from 'i18next';
import { isApiError } from '../api/errors';
import { twoFactorErrorCode } from '../api/twoFactor';
import { MAX_SHOWN_RETRY_WAIT_SECONDS } from '../data/queryClient';

/**
 * Mensaje para el usuario según el error del login. Todo 401 del login (contraseña
 * errónea, usuario sin acceso a la empresa de esta dirección, empresa inactiva) da el
 * mismo mensaje traducido (D-114): nunca se muestra el `detail` del servidor.
 */
export function loginErrorMessage(error: unknown, t: TFunction): string {
  if (!isApiError(error)) return t('login.errors.unexpected');
  const code = twoFactorErrorCode(error);
  if (code === 'invalid_code') return t('twoFactor.errors.invalid_code');
  if (code === 'challenge_expired') return t('login.twoFactor.expired');
  switch (error.kind) {
    case 'invalidCredentials':
      return t('login.errors.invalidCredentials');
    case 'invalidSession':
      return t('login.errors.invalidSession');
    case 'rateLimited':
      if (error.retryAfterSeconds === null) return t('login.errors.rateLimitedNoTime');
      if (error.retryAfterSeconds > MAX_SHOWN_RETRY_WAIT_SECONDS) {
        return t('login.errors.rateLimitedLater');
      }
      return t('login.errors.rateLimited', { count: Math.max(1, error.retryAfterSeconds) });
    case 'network':
      return t('login.errors.network');
    case 'server':
    case 'serverBusy':
      return t('login.errors.server');
    default:
      return t('login.errors.unexpected');
  }
}
