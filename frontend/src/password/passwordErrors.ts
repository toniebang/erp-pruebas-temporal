import type { TFunction } from 'i18next';
import { isApiError } from '../api/errors';
import { loginErrorMessage } from '../pages/loginErrors';

/** Mensaje de un error que no va bajo un campo. Los comunes son los del acceso. */
export function passwordErrorMessage(error: unknown, t: TFunction): string {
  if (isApiError(error)) {
    if (['rateLimited', 'network', 'server', 'serverBusy'].includes(error.kind)) {
      return loginErrorMessage(error, t);
    }
    if (error.kind === 'forbidden') return t('password.errors.forbidden');
  }
  return t('password.errors.unexpected');
}
