/**
 * Verificación en dos pasos de la persona de la sesión, en la empresa de la dirección.
 *
 * El secreto y los códigos de recuperación solo se muestran una vez: ninguna de estas
 * respuestas pasa por la caché (salvo el estado, que no los lleva).
 *   GET  2fa/ → resumen + { recovery_codes_left, trusted_devices }
 *   POST 2fa/setup/ { password, code? } → { secret, uri, qr } (`code`: si ya está activa)
 *   POST 2fa/confirm/ { code } → { recovery_codes }
 *   POST 2fa/recovery-codes/ { code } → { recovery_codes }
 *   POST 2fa/disable/ { code } → 204; POST 2fa/forget-devices/ → 204
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  ContractError,
  isRecord,
  parseTwoFactorSummary,
  requireString,
  type TwoFactorSummary,
} from './contract';
import { isApiError } from './errors';

export interface TwoFactorDetails extends TwoFactorSummary {
  recoveryCodesLeft: number;
  trustedDevices: number;
}

export interface TwoFactorSetup {
  /** Clave en base32, para escribirla a mano si no se puede escanear. */
  secret: string;
  /** Filas del código QR: «1» es un módulo oscuro. */
  qr: string[];
}

/** Longitud máxima del campo `code` en el servidor. */
export const CODE_MAX_LENGTH = 40;

const TWO_FACTOR_ERROR_CODES = [
  'invalid_code',
  'invalid_password',
  'challenge_expired',
  'two_factor_mandatory',
  'two_factor_no_setup',
  'two_factor_not_enabled',
] as const;
export type TwoFactorErrorCode = (typeof TWO_FACTOR_ERROR_CODES)[number];

/** Motivo de un rechazo de la verificación en dos pasos; null si es otro error. */
export function twoFactorErrorCode(error: unknown): TwoFactorErrorCode | null {
  if (!isApiError(error) || !isRecord(error.body)) return null;
  const code = error.body['code'];
  return TWO_FACTOR_ERROR_CODES.find((known) => known === code) ?? null;
}

function count(record: Record<string, unknown>, key: string): number {
  const value = record[key];
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) {
    throw new ContractError(`Campo «${key}» no es un número de elementos`);
  }
  return value;
}

export function parseTwoFactorDetails(body: unknown): TwoFactorDetails {
  const summary = parseTwoFactorSummary(body);
  const record = body as Record<string, unknown>;
  return {
    ...summary,
    recoveryCodesLeft: count(record, 'recovery_codes_left'),
    trustedDevices: count(record, 'trusted_devices'),
  };
}

export function parseTwoFactorSetup(body: unknown): TwoFactorSetup {
  if (!isRecord(body)) throw new ContractError('Configuración no válida');
  const secret = requireString(body, 'secret');
  if (!/^[A-Z2-7]{16,}$/.test(secret)) throw new ContractError('Clave no válida');
  const qr = body['qr'];
  if (
    !Array.isArray(qr) ||
    qr.length < 21 ||
    !qr.every(
      (row): row is string =>
        typeof row === 'string' && row.length === qr.length && /^[01]+$/.test(row),
    )
  ) {
    throw new ContractError('Código QR no válido');
  }
  return { secret, qr };
}

export function parseRecoveryCodes(body: unknown): string[] {
  const codes = isRecord(body) ? body['recovery_codes'] : undefined;
  if (
    !Array.isArray(codes) ||
    codes.length === 0 ||
    !codes.every((code): code is string => typeof code === 'string' && code !== '')
  ) {
    throw new ContractError('Códigos de recuperación no válidos');
  }
  return codes;
}

const path = (action = '') => `${apiConfig.endpoints.twoFactor}${action}`;
const post = (client: ApiClient, action: string, body: Record<string, string> = {}) =>
  client.request(path(action), { method: 'POST', body });

export async function fetchTwoFactor(
  client: ApiClient,
  signal?: AbortSignal,
): Promise<TwoFactorDetails> {
  return parseTwoFactorDetails(await client.request(path(), signal ? { signal } : {}));
}

export async function beginTwoFactorSetup(
  client: ApiClient,
  password: string,
  code?: string,
): Promise<TwoFactorSetup> {
  return parseTwoFactorSetup(
    await post(client, 'setup/', code === undefined ? { password } : { password, code }),
  );
}

export async function confirmTwoFactorSetup(client: ApiClient, code: string): Promise<string[]> {
  return parseRecoveryCodes(await post(client, 'confirm/', { code }));
}

export async function renewRecoveryCodes(client: ApiClient, code: string): Promise<string[]> {
  return parseRecoveryCodes(await post(client, 'recovery-codes/', { code }));
}

export async function disableTwoFactor(client: ApiClient, code: string): Promise<void> {
  await post(client, 'disable/', { code });
}

export async function forgetTrustedDevices(client: ApiClient): Promise<void> {
  await post(client, 'forget-devices/');
}
