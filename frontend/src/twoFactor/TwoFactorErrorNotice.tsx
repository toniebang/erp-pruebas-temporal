import { useTranslation } from 'react-i18next';
import { isApiError } from '../api/errors';
import { twoFactorErrorCode } from '../api/twoFactor';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Notice } from '../components/Notice';
import { loginErrorMessage } from '../pages/loginErrors';

/** Error de la verificación en dos pasos que no va bajo un campo. */
export function TwoFactorErrorNotice({
  error,
  omitFieldErrors = true,
}: {
  error: unknown;
  /** Como en `ApiErrorNotice`. */
  omitFieldErrors?: boolean;
}) {
  const { t } = useTranslation();
  if (error === null) return null;
  const code = twoFactorErrorCode(error);
  if (code === 'invalid_code' || code === 'invalid_password') return null;
  if (code !== null && code !== 'challenge_expired') {
    return <Notice variant="error">{t(`twoFactor.errors.${code}`)}</Notice>;
  }
  // Demasiados códigos fallidos: con el tiempo que hay que esperar.
  if (isApiError(error) && error.kind === 'rateLimited') {
    return <Notice variant="error">{loginErrorMessage(error, t)}</Notice>;
  }
  return <ApiErrorNotice error={error} omitFieldErrors={omitFieldErrors} />;
}
