/**
 * Contrato de la gestión de usuarios de la empresa (D-152): accesos (membresías) e
 * invitaciones por email. Único módulo que conoce sus nombres de campo.
 *
 * Formatos (backend/apps/core/memberships.py e invitations.py):
 *   GET memberships/?page= (solo admin; paginación de DRF de 50):
 *     { id, email, full_name, role, last_login_at, user_is_active, can_view_dashboard,
 *       two_factor_enabled }
 *     `can_view_dashboard`: acceso al dashboard guardado (para un administrador no cuenta).
 *     `last_login_at`: último inicio de sesión EN ESTA EMPRESA (null si nunca).
 *     `user_is_active`: false si la cuenta está desactivada en toda la plataforma.
 *     Solo en la lista (D-195): `last_seen_at` (instante ISO o null: última petición a la
 *     API de esta empresa, resolución de 60 s) y `has_open_session` (bool); y en la página,
 *     junto a `count` y `results`, `server_time` (instante ISO del servidor).
 *   PATCH memberships/{id}/ { role } → el miembro. DELETE memberships/{id}/ → 204 (retira
 *     el acceso; el historial se conserva). Error `last_admin` si la empresa se quedaría
 *     sin administrador activo.
 *   POST memberships/{id}/reset-two-factor/ → 204 (móvil perdido; nunca la propia).
 *   GET invitations/?page= (solo admin): pendientes y vigentes
 *     { id, email, role, language, created_at, expires_at, last_sent_at, invited_by }
 *   POST invitations/ { email, role: accountant|viewer|hr, language: es|fr|en } → 201.
 *     Errores: already_member, invitation_pending, invitation_limit, role_not_invitable,
 *     invalid_language, invalid_email (con `field` si va a un campo), los topes de envío
 *     (company_send_limit) y 429.
 *   POST invitations/{id}/resend/ {} → la invitación (token y caducidad nuevos). Topes:
 *     invitation_send_limit (intentos por invitación), invitation_resend_too_soon (uno por
 *     minuto) y company_send_limit (intentos de la empresa en 24 horas).
 *   Al quitar el rol de administrador o el acceso a alguien, el backend cancela sus
 *     invitaciones abiertas (y, con la baja, las dirigidas a su email).
 *   DELETE invitations/{id}/ → 204 (la cancela).
 *   Públicos, sin sesión (en el subdominio de la empresa):
 *     POST invitations/lookup/ { token } → { company_name, email, role, expires_at,
 *       account_exists }
 *     POST invitations/accept/ { token, password, full_name? } → { company_name, email,
 *       role }. Errores: invalid_invitation, invalid_credentials (campo password),
 *       invitation_retry, validación de la contraseña (`{ password: [mensajes] }`) y 429.
 */
import { LANGUAGES, type Language } from '../i18n/languages';
import {
  ContractError,
  type CountedPage,
  isRecord,
  parseCountedPage,
  requireBoolean,
  requireId,
  requireString,
  ROLES,
  type Role,
} from './contract';

/** Roles con los que se puede invitar: un administrador se nombra después (D-152). */
export const INVITABLE_ROLES = ['accountant', 'viewer', 'hr'] as const satisfies readonly Role[];
export type InvitableRole = (typeof INVITABLE_ROLES)[number];

/** Idiomas del correo de invitación (`InvitationLanguage`): los de la interfaz. */
export const INVITATION_LANGUAGES: readonly Language[] = LANGUAGES;

/** Ruta de la pantalla pública que acepta la invitación (`INVITATION_PATH` del backend). */
export const INVITATION_PATH = '/invitacion';

/** Longitudes máximas de los serializers (`InvitationInput`, `AcceptInput`). */
export const INVITATION_EMAIL_MAX_LENGTH = 254;
export const FULL_NAME_MAX_LENGTH = 200;
export const PASSWORD_MAX_LENGTH = 1024;
/** `MinimumLengthValidator` de AUTH_PASSWORD_VALIDATORS (config/settings/base.py). */
export const PASSWORD_MIN_LENGTH = 12;

export interface Member {
  /** Id de la membresía (no del usuario). */
  id: string;
  email: string;
  fullName: string;
  role: Role;
  /** Instante ISO del último inicio de sesión en esta empresa; null si nunca. */
  lastLoginAt: string | null;
  /** false: la cuenta está desactivada en toda la plataforma (no puede entrar). */
  userIsActive: boolean;
  /**
   * Acceso al dashboard de Inicio guardado para la persona (D-186). Para un administrador
   * no se usa: lo tiene siempre. Ausente (respuesta antigua) se trata como sin acceso.
   */
  canViewDashboard?: boolean;
  /** Tiene activa la verificación en dos pasos en esta empresa. */
  twoFactorEnabled?: boolean;
}

/**
 * Fila de la lista de miembros (D-195). Solo la lista lo trae: el PATCH responde con el
 * miembro sin actividad (`MemberSerializer`).
 */
export interface MemberRow extends Member {
  /** Última petición a la API de esta empresa (resolución de 60 s); null si no consta. */
  lastSeenAt: string | null;
  /** Tiene una sesión sin cerrar en esta empresa (un refresh vigente). */
  hasOpenSession: boolean;
}

/** Página de la lista de miembros con la hora del servidor (`server_time`). */
export interface MemberPage extends CountedPage<MemberRow> {
  /** Instante ISO del servidor al responder: base de «en línea» y «visto hace». */
  serverTime: string;
}

export interface Invitation {
  id: string;
  email: string;
  role: InvitableRole;
  language: Language;
  createdAt: string;
  expiresAt: string;
  /** Último correo enviado con éxito; null si aún no consta ninguno. */
  lastSentAt: string | null;
  /** Email del administrador que invitó. */
  invitedBy: string;
}

export interface InvitationInput {
  email: string;
  role: InvitableRole;
  language: Language;
}

export interface InvitationDetails {
  companyName: string;
  email: string;
  role: Role;
  expiresAt: string;
  /** La persona ya tiene cuenta en la plataforma: confirma con su contraseña. */
  accountExists: boolean;
}

export interface AcceptInvitationInput {
  token: string;
  password: string;
  /** Solo para crear la cuenta (sin cuenta previa). */
  fullName?: string | undefined;
}

export interface AcceptedInvitation {
  companyName: string;
  email: string;
  role: Role;
}

function isRole(value: unknown): value is Role {
  return typeof value === 'string' && (ROLES as readonly string[]).includes(value);
}

function isInvitableRole(value: unknown): value is InvitableRole {
  return typeof value === 'string' && (INVITABLE_ROLES as readonly string[]).includes(value);
}

function isInvitationLanguage(value: unknown): value is Language {
  return typeof value === 'string' && (INVITATION_LANGUAGES as readonly string[]).includes(value);
}

function role(record: Record<string, unknown>): Role {
  const value = record['role'];
  if (!isRole(value)) throw new ContractError('Rol desconocido');
  return value;
}

function nonEmpty(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (value.trim() === '') throw new ContractError(`Campo «${key}» vacío`);
  return value;
}

function instant(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (Number.isNaN(new Date(value).getTime())) {
    throw new ContractError(`Campo «${key}» no es un instante`);
  }
  return value;
}

function optionalInstant(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : instant(record, key);
}

export function parseMember(raw: unknown): Member {
  if (!isRecord(raw)) throw new ContractError('Miembro no válido');
  return {
    id: requireId(raw, 'id'),
    email: nonEmpty(raw, 'email'),
    fullName: requireString(raw, 'full_name'),
    role: role(raw),
    lastLoginAt: optionalInstant(raw, 'last_login_at'),
    userIsActive: requireBoolean(raw, 'user_is_active'),
    ...(raw['can_view_dashboard'] !== undefined
      ? { canViewDashboard: requireBoolean(raw, 'can_view_dashboard') }
      : {}),
    ...(raw['two_factor_enabled'] !== undefined
      ? { twoFactorEnabled: requireBoolean(raw, 'two_factor_enabled') }
      : {}),
  };
}

/** Cuerpo de `PATCH memberships/{id}/dashboard-access/` (solo administradores). */
export function dashboardAccessBody(canViewDashboard: boolean): Record<string, boolean> {
  return { can_view_dashboard: canViewDashboard };
}

/**
 * Instante ISO 8601 con hora y zona, como lo escribe DRF («2026-12-19T10:15:00.123456+01:00»
 * o con «Z»), y con una fecha y hora que existen: `Date` acepta formatos libres y pasa el
 * 31 de febrero al 3 de marzo, así que no basta con que lo entienda.
 */
const ISO_INSTANT =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:\d{2})$/;

export function isIsoInstant(value: string): boolean {
  const match = ISO_INSTANT.exec(value);
  if (!match) return false;
  // Los segundos son opcionales: su grupo llega como undefined.
  const groups = match.slice(1, 7) as (string | undefined)[];
  const [year, month, day, hour, minute, second] = groups.map((part) => Number(part ?? 0)) as [
    number,
    number,
    number,
    number,
    number,
    number,
  ];
  const date = new Date(Date.UTC(year, month - 1, day, hour, minute, second));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day &&
    date.getUTCHours() === hour &&
    date.getUTCMinutes() === minute &&
    date.getUTCSeconds() === second &&
    !Number.isNaN(Date.parse(value))
  );
}

function strictInstant(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (!isIsoInstant(value)) throw new ContractError(`Campo «${key}» no es un instante ISO`);
  return value;
}

/** Presente y null, o un instante ISO: un campo que falta es un contrato roto. */
function nullableStrictInstant(record: Record<string, unknown>, key: string): string | null {
  if (!(key in record)) throw new ContractError(`Falta el campo «${key}»`);
  return record[key] === null ? null : strictInstant(record, key);
}

/** Fila de la lista (solo administradores): el miembro y su actividad (D-195). */
export function parseMemberRow(raw: unknown): MemberRow {
  const base = parseMember(raw);
  const record = raw as Record<string, unknown>;
  return {
    ...base,
    lastSeenAt: nullableStrictInstant(record, 'last_seen_at'),
    hasOpenSession: requireBoolean(record, 'has_open_session'),
  };
}

export function parseMemberPage(body: unknown): MemberPage {
  const page = parseCountedPage(body, parseMemberRow);
  const record = body as Record<string, unknown>;
  return { ...page, serverTime: strictInstant(record, 'server_time') };
}

export function parseInvitation(raw: unknown): Invitation {
  if (!isRecord(raw)) throw new ContractError('Invitación no válida');
  const invitedRole = raw['role'];
  if (!isInvitableRole(invitedRole)) throw new ContractError('Rol de invitación desconocido');
  const language = raw['language'];
  if (!isInvitationLanguage(language)) throw new ContractError('Idioma de invitación desconocido');
  return {
    id: requireId(raw, 'id'),
    email: nonEmpty(raw, 'email'),
    role: invitedRole,
    language,
    createdAt: instant(raw, 'created_at'),
    expiresAt: instant(raw, 'expires_at'),
    lastSentAt: optionalInstant(raw, 'last_sent_at'),
    invitedBy: nonEmpty(raw, 'invited_by'),
  };
}

export function parseInvitationPage(body: unknown): CountedPage<Invitation> {
  return parseCountedPage(body, parseInvitation);
}

export function parseInvitationDetails(body: unknown): InvitationDetails {
  if (!isRecord(body)) throw new ContractError('Invitación no válida');
  return {
    companyName: nonEmpty(body, 'company_name'),
    email: nonEmpty(body, 'email'),
    role: role(body),
    expiresAt: instant(body, 'expires_at'),
    accountExists: requireBoolean(body, 'account_exists'),
  };
}

export function parseAcceptedInvitation(body: unknown): AcceptedInvitation {
  if (!isRecord(body)) throw new ContractError('Respuesta de la aceptación no válida');
  return {
    companyName: nonEmpty(body, 'company_name'),
    email: nonEmpty(body, 'email'),
    role: role(body),
  };
}

export function memberRoleBody(newRole: Role): Record<string, string> {
  return { role: newRole };
}

export function invitationCreateBody(input: InvitationInput): Record<string, string> {
  return { email: input.email.trim(), role: input.role, language: input.language };
}

export function invitationLookupBody(token: string): Record<string, string> {
  return { token };
}

/** El nombre solo se envía al crear la cuenta (con cuenta previa no se usa). */
export function invitationAcceptBody(input: AcceptInvitationInput): Record<string, string> {
  const body: Record<string, string> = { token: input.token, password: input.password };
  if (input.fullName !== undefined) body['full_name'] = input.fullName.trim();
  return body;
}

// ---------------------------------------------------------------------- errores

/** Códigos de error del backend que estas pantallas traducen. */
export const USER_ERROR_CODES = [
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
  'invalid_invitation',
  'invalid_credentials',
  'invitation_retry',
] as const;
export type UserErrorCode = (typeof USER_ERROR_CODES)[number];

export interface UserErrorInfo {
  code: UserErrorCode;
  /** Campo del formulario al que va el error (`field` del backend), si lo indica. */
  field: string | null;
}

/** Código conocido de un cuerpo de error `{ detail, code, field? }`; null si no lo hay. */
export function userErrorInfo(body: unknown): UserErrorInfo | null {
  if (!isRecord(body)) return null;
  const code = body['code'];
  if (typeof code !== 'string' || !(USER_ERROR_CODES as readonly string[]).includes(code)) {
    return null;
  }
  const field = body['field'];
  return { code: code as UserErrorCode, field: typeof field === 'string' ? field : null };
}

/** Mensajes de validación de un campo (`{ campo: [mensajes] }` de DRF). */
export function fieldMessages(body: unknown, field: string): string[] {
  if (!isRecord(body)) return [];
  const value = body[field];
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.filter((item): item is string => typeof item === 'string');
  return [];
}
