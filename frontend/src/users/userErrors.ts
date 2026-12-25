import type { TFunction } from 'i18next';
import { isApiError } from '../api/errors';
import { userErrorInfo } from '../api/usersContract';

/** Códigos de las escrituras del administrador con texto propio (`users.errors.*`). */
const ADMIN_ERROR_CODES = [
  'last_admin',
  'admin_always_has_dashboard',
  'own_two_factor',
  'two_factor_not_enabled',
  'already_member',
  'invitation_pending',
  'invitation_limit',
  'role_not_invitable',
  'invalid_language',
  'invalid_email',
  'invitation_send_limit',
  'invitation_resend_too_soon',
  'company_send_limit',
] as const;
type AdminErrorCode = (typeof ADMIN_ERROR_CODES)[number];

export interface UserError {
  message: string;
  /** Campo del formulario al que va (`email`, `role`, `language`), si el servidor lo indica. */
  field: string | null;
}

/**
 * Texto traducido de un error de la gestión de usuarios con código conocido (o del
 * límite de frecuencia); null para el resto, que muestra `ApiErrorNotice`.
 */
export function userErrorMessage(error: unknown, t: TFunction): UserError | null {
  if (!isApiError(error)) return null;
  if (error.kind === 'rateLimited') return { message: t('users.errors.rateLimited'), field: null };
  if (error.kind !== 'validation') return null;
  const info = userErrorInfo(error.body);
  if (info === null || !(ADMIN_ERROR_CODES as readonly string[]).includes(info.code)) return null;
  return { message: t(`users.errors.${info.code as AdminErrorCode}`), field: info.field };
}
