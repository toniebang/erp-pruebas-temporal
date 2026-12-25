/**
 * Contraseña olvidada y cambio de contraseña (backend/apps/core/password_reset.py, D-266).
 *   POST auth/password/forgot/ { email, language } → 202 siempre, exista o no la cuenta
 *   POST auth/password/reset/  { token, password, language } → 204 (no inicia sesión)
 *   POST auth/password/change/ { current_password, password, language } → { access }
 *     (`ApiClient.changePassword`: cambia el token de la sesión)
 */
import type { Language } from '../i18n/languages';
import type { ApiClient } from './client';
import { apiConfig } from './config';
import { isRecord } from './contract';
import { isApiError } from './errors';

/** Pantalla del enlace del correo (`RESET_PATH` del backend). */
export const RESET_PASSWORD_PATH = '/nueva-contrasena';
export const FORGOT_PASSWORD_PATH = '/recuperar-contrasena';

const PASSWORD_ERROR_CODES = ['invalid_reset_link', 'invalid_password', 'same_password'] as const;
export type PasswordErrorCode = (typeof PASSWORD_ERROR_CODES)[number];

/** Motivo de un rechazo; null si es otro error. */
export function passwordErrorCode(error: unknown): PasswordErrorCode | null {
  if (!isApiError(error) || !isRecord(error.body)) return null;
  const code = error.body['code'];
  return PASSWORD_ERROR_CODES.find((known) => known === code) ?? null;
}

export async function requestPasswordReset(
  client: ApiClient,
  email: string,
  language: Language,
): Promise<void> {
  await client.publicPost(apiConfig.endpoints.passwordForgot, { email, language });
}

export async function resetPassword(
  client: ApiClient,
  token: string,
  password: string,
  language: Language,
): Promise<void> {
  await client.publicPost(apiConfig.endpoints.passwordReset, { token, password, language });
}
