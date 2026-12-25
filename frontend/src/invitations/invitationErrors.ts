import type { TFunction } from 'i18next';
import { isApiError } from '../api/errors';
import { userErrorInfo, type UserErrorCode } from '../api/usersContract';
import { MAX_SHOWN_RETRY_WAIT_SECONDS } from '../data/queryClient';

/** Código de error conocido de una invitación (`{ code }` de un 400), o null. */
export function invitationErrorCode(error: unknown): UserErrorCode | null {
  if (!isApiError(error) || error.kind !== 'validation') return null;
  return userErrorInfo(error.body)?.code ?? null;
}

/**
 * Mensaje general de la página pública de invitación para los errores sin código propio.
 * El límite de intentos, la falta de conexión y el servidor ocupado usan los textos del
 * login (los límites son los mismos).
 */
export function publicErrorMessage(error: unknown, t: TFunction): string {
  if (!isApiError(error)) return t('invitation.errors.unexpected');
  switch (error.kind) {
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
    case 'forbidden':
      // `LoginOriginCheck`: la página no se ha abierto desde la dirección de la empresa.
      return t('invitation.errors.forbidden');
    case 'validation':
      return t('invitation.errors.rejected');
    default:
      return t('invitation.errors.unexpected');
  }
}
