/**
 * Contrato con el backend: tipos de la API y su mapeo a tipos de la aplicación.
 *
 * Único módulo que conoce los nombres de campo del servidor. Si el formato de
 * `/api/me/` o del login cambia, solo se toca aquí (y sus pruebas).
 *
 * Formato actual (backend/apps/core/serializers.py, MeSerializer; D-111):
 *   { id, email, full_name, company: { id, name, subdomain, base_currency }, role,
 *     can_view_dashboard }
 * La empresa es la del Host de la petición (`<subdominio>.<dominio base>`): no hay
 * cabecera de empresa ni lista de empresas. Sin membresía activa en ella, 403; en el
 * dominio raíz, 401. No incluye el ejercicio: se pide a `/api/accounting/fiscal-years/`.
 */
import { compareDecimals } from '../format/decimalMath';
import { todayIn } from '../format/today';
import { apiConfig } from './config';
import { subdomainProblem } from '../tenant/subdomain';

export const ROLES = ['admin', 'accountant', 'viewer', 'hr'] as const;
export type Role = (typeof ROLES)[number];

function isRole(value: unknown): value is Role {
  return typeof value === 'string' && (ROLES as readonly string[]).includes(value);
}

/** La empresa de la sesión (la de la dirección) y el rol del usuario en ella. */
export interface CompanyMembership {
  /** Id de la empresa como texto; va en las claves de caché (`['company', id, …]`). */
  id: string;
  name: string;
  /** Subdominio de la empresa: el de la dirección por la que se ha entrado. */
  subdomain: string;
  role: Role;
  /** Código ISO 4217 de la moneda base (XAF, EUR…). */
  currency: string;
}

export interface CurrentUser {
  today?: string;
  localDayAtLogin?: string;
  /**
   * Acceso EFECTIVO al dashboard de Inicio (D-186; `can_view_dashboard` de `/api/me/`):
   * siempre true para un administrador; para los demás, si un administrador se lo ha
   * concedido. Ausente se trata como sin acceso (Inicio de siempre): el backend vuelve a
   * exigirlo en `/api/dashboard/`.
   */
  canManagePayroll?: boolean;
  canViewDashboard?: boolean;
  id: string;
  email: string;
  fullName: string;
  company: CompanyMembership;
  /** Verificación en dos pasos en esta empresa. Ausente: no se avisa ni se exige nada. */
  twoFactor?: TwoFactorSummary;
}

/** `two_factor` de `/api/me/`. La exigencia la decide y la aplica el servidor. */
export interface TwoFactorSummary {
  enabled: boolean;
  /** El rol (o el permiso de nóminas) obliga a tenerla. */
  required: boolean;
  /** Instante ISO en que acaba el plazo para configurarla; null si no corre ninguno. */
  deadline: string | null;
  /** El plazo ha vencido: el servidor rechaza todo lo demás hasta configurarla. */
  setupRequired: boolean;
}

export class ContractError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ContractError';
  }
}

/**
 * `/api/me/` devuelve una empresa distinta de la de la dirección de la página. No debería
 * ocurrir nunca (el backend resuelve la empresa por el Host): indica un proxy que reescribe
 * el Host o una sesión ajena. La sesión no vale.
 */
export class TenantMismatchError extends ContractError {
  constructor() {
    super('La empresa de la sesión no es la de la dirección');
    this.name = 'TenantMismatchError';
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function requireString(record: Record<string, unknown>, key: string): string {
  const value = record[key];
  if (typeof value !== 'string') throw new ContractError(`Campo «${key}» no es texto`);
  return value;
}

export function requireId(record: Record<string, unknown>, key: string): string {
  const value = record[key];
  if (typeof value === 'number' && Number.isInteger(value)) return String(value);
  if (typeof value === 'string' && value !== '') return value;
  throw new ContractError(`Campo «${key}» no es un identificador`);
}

function requireRole(record: Record<string, unknown>): Role {
  const value = record['role'];
  if (!isRole(value)) throw new ContractError('Rol desconocido');
  return value;
}

/** Respuesta del login y del refresh: el access token en el cuerpo (el refresh va en cookie). */
export function parseAccessToken(body: unknown): string {
  if (!isRecord(body)) throw new ContractError('Respuesta sin cuerpo JSON');
  const access = requireString(body, 'access');
  if (access === '') throw new ContractError('Access token vacío');
  return access;
}

/**
 * Id del usuario (`user_id`, como lo emite SimpleJWT) leído del payload de un access
 * token, sin verificar la firma (lo verifica el servidor). Solo sirve para detectar que
 * la sesión ha cambiado de usuario. Null si el token no tiene esa forma.
 */
export function accessTokenUserId(token: string): string | null {
  const payload = token.split('.')[1];
  if (payload === undefined || payload === '') return null;
  try {
    const base64 = payload.replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
    const bytes = Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
    const claims: unknown = JSON.parse(new TextDecoder().decode(bytes));
    if (!isRecord(claims)) return null;
    const id = claims['user_id'];
    if (typeof id === 'number' && Number.isSafeInteger(id)) return String(id);
    if (typeof id === 'string' && id !== '') return id;
    return null;
  } catch {
    return null;
  }
}

export const CURRENCY_CODE = /^[A-Z]{3}$/;

/**
 * Moneda base: código ISO 4217 de tres letras mayúsculas que `Intl.NumberFormat`
 * acepte. Un código mal formado haría que Intl lanzase RangeError al formatear importes.
 */
function requireCurrency(record: Record<string, unknown>): string {
  const value = requireString(record, 'base_currency');
  if (!CURRENCY_CODE.test(value)) throw new ContractError('Moneda base no es un código ISO 4217');
  try {
    new Intl.NumberFormat('es', { style: 'currency', currency: value });
  } catch {
    throw new ContractError('Moneda base no admitida');
  }
  return value;
}

/** Subdominio con la regla de formato del backend (y no reservado). */
function requireSubdomain(record: Record<string, unknown>): string {
  const value = requireString(record, 'subdomain');
  if (subdomainProblem(value) !== null) throw new ContractError('Subdominio no válido');
  return value;
}

/**
 * `/api/me/`. `expectedSubdomain` es el de la dirección de la página. Lo primero, antes
 * de validar nada más, se compara el subdominio de la respuesta con él: cualquier valor
 * distinto (otra empresa, ausente, mal formado, reservado, en mayúsculas, empresa vacía o
 * null, cuerpo que no es un objeto) lanza `TenantMismatchError` (la sesión no vale). Solo
 * con la empresa de la dirección, un campo roto lanza `ContractError`.
 */
export function parseTwoFactorSummary(raw: unknown): TwoFactorSummary {
  if (!isRecord(raw)) throw new ContractError('Verificación en dos pasos no válida');
  const deadline = raw['deadline'];
  if (deadline !== null && (typeof deadline !== 'string' || Number.isNaN(Date.parse(deadline)))) {
    throw new ContractError('Campo «deadline» no es un instante');
  }
  return {
    enabled: requireBoolean(raw, 'enabled'),
    required: requireBoolean(raw, 'required'),
    deadline,
    setupRequired: requireBoolean(raw, 'setup_required'),
  };
}

export function parseMe(body: unknown, expectedSubdomain: string): CurrentUser {
  const company = isRecord(body) ? body['company'] : undefined;
  const received = isRecord(company) ? company['subdomain'] : undefined;
  if (received !== expectedSubdomain || !isRecord(body) || !isRecord(company)) {
    throw new TenantMismatchError();
  }
  const subdomain = requireSubdomain(company);
  const parsed: CurrentUser = {
    ...(body['today'] !== undefined
      ? { today: requireDate(body, 'today'), localDayAtLogin: todayIn(apiConfig.businessTimeZone) }
      : {}),
    ...(body['can_manage_payroll'] === true ? { canManagePayroll: true } : {}),
    ...(body['can_view_dashboard'] !== undefined
      ? { canViewDashboard: requireBoolean(body, 'can_view_dashboard') }
      : {}),
    id: requireId(body, 'id'),
    email: requireString(body, 'email'),
    fullName: typeof body['full_name'] === 'string' ? body['full_name'] : '',
    company: {
      id: requireId(company, 'id'),
      name: requireString(company, 'name'),
      subdomain,
      role: requireRole(body),
      currency: requireCurrency(company),
    },
    ...(body['two_factor'] !== undefined
      ? { twoFactor: parseTwoFactorSummary(body['two_factor']) }
      : {}),
  };
  return parsed;
}

/**
 * Respuesta del login: null si la sesión ya está abierta, o el desafío (opaco, de unos
 * minutos) si falta el código de la verificación en dos pasos.
 */
export function parseLoginChallenge(body: unknown): string | null {
  if (!isRecord(body) || body['two_factor'] === undefined) return null;
  const pending = body['two_factor'];
  if (!isRecord(pending)) throw new ContractError('Segundo paso del login no válido');
  const challenge = requireString(pending, 'challenge');
  if (challenge === '') throw new ContractError('Desafío vacío');
  return challenge;
}

/** Cuerpo del login. */
export function loginRequestBody(email: string, password: string): Record<string, string> {
  return { email, password };
}

// ---------------------------------------------------------------------------------
// Contabilidad: plan de cuentas, ejercicios y periodos (backend/apps/accounting).
//
// Formatos (serializers.py):
//   AccountSerializer: { id, code, name, parent, parent_code, is_active, allows_posting,
//     requires_party, accepts_entries, created_at }
//   FiscalYearSerializer: { id, start_date, end_date, created_at, created_by_email?,
//     periods: [PeriodSerializer] }  (el lector no recibe created_by_email)
//   PeriodSerializer: { id, fiscal_year, label, start_date, end_date, status,
//     status_changed_at, status_changed_by_email?, close_deadline, close_overdue }
//   Listas paginadas (PageNumberPagination, 50 por página):
//     { count, next, previous, results }
// El nombre de la cuenta es un único texto: la plantilla se carga en un idioma y no
// cambia con el idioma de la interfaz.

export interface Account {
  id: string;
  /** Solo dígitos; inmutable. */
  code: string;
  name: string;
  parentId: string | null;
  parentCode: string | null;
  isActive: boolean;
  /** false: cuenta solo de agrupación. */
  allowsPosting: boolean;
  requiresParty: boolean;
  /** Admite movimientos ahora: activa, no solo de agrupación y sin subcuentas. */
  acceptsEntries: boolean;
  hasEntries?: boolean;
}

export const PERIOD_STATUSES = ['open', 'locked', 'closed'] as const;
export type PeriodStatus = (typeof PERIOD_STATUSES)[number];

export interface Period {
  id: string;
  fiscalYearId: string;
  /** AAAA-MM. */
  label: string;
  startDate: string;
  endDate: string;
  status: PeriodStatus;
  /** Fecha límite orientativa de cierre (AUDCIF art. 22). */
  closeDeadline: string;
  closeOverdue: boolean;
}

export interface FiscalYear {
  id: string;
  startDate: string;
  endDate: string;
  periods: Period[];
}

/** PAGE_SIZE de DRF (config/settings/base.py): elementos por página de las listas. */
export const LIST_PAGE_SIZE = 50;

export interface Page<T> {
  results: T[];
  hasNext: boolean;
}

export interface ChartTemplateLoadResult {
  accountsCreated: number;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** «AAAA-MM-DD» que existe en el calendario (rechaza 2026-02-30 o el mes 13). */
function isCalendarDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  const [year, month, day] = value.split('-').map(Number) as [number, number, number];
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
  );
}

export function requireBoolean(record: Record<string, unknown>, key: string): boolean {
  const value = record[key];
  if (typeof value !== 'boolean') throw new ContractError(`Campo «${key}» no es booleano`);
  return value;
}

export function requireDate(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (!isCalendarDate(value)) throw new ContractError(`Campo «${key}» no es una fecha ISO`);
  return value;
}

export function optionalId(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : requireId(record, key);
}

export function optionalString(record: Record<string, unknown>, key: string): string | null {
  return record[key] === null || record[key] === undefined ? null : requireString(record, key);
}

export function parsePage<T>(body: unknown, parseItem: (raw: unknown) => T): Page<T> {
  if (!isRecord(body) || !Array.isArray(body['results'])) {
    throw new ContractError('Lista paginada no válida');
  }
  const next = body['next'];
  return { results: body['results'].map(parseItem), hasNext: typeof next === 'string' };
}

export function parseAccount(raw: unknown): Account {
  if (!isRecord(raw)) throw new ContractError('Cuenta no válida');
  const code = requireString(raw, 'code');
  if (!/^\d+$/.test(code)) throw new ContractError('Código de cuenta no válido');
  return {
    id: requireId(raw, 'id'),
    code,
    name: requireString(raw, 'name'),
    parentId: optionalId(raw, 'parent'),
    parentCode: optionalString(raw, 'parent_code'),
    isActive: requireBoolean(raw, 'is_active'),
    allowsPosting: requireBoolean(raw, 'allows_posting'),
    requiresParty: requireBoolean(raw, 'requires_party'),
    acceptsEntries: requireBoolean(raw, 'accepts_entries'),
    ...(raw['has_entries'] === undefined ? {} : { hasEntries: requireBoolean(raw, 'has_entries') }),
  };
}

function isPeriodStatus(value: unknown): value is PeriodStatus {
  return typeof value === 'string' && (PERIOD_STATUSES as readonly string[]).includes(value);
}

export function parsePeriod(raw: unknown): Period {
  if (!isRecord(raw)) throw new ContractError('Periodo no válido');
  const status = raw['status'];
  if (!isPeriodStatus(status)) throw new ContractError('Estado de periodo desconocido');
  return {
    id: requireId(raw, 'id'),
    fiscalYearId: requireId(raw, 'fiscal_year'),
    label: requireString(raw, 'label'),
    startDate: requireDate(raw, 'start_date'),
    endDate: requireDate(raw, 'end_date'),
    status,
    closeDeadline: requireDate(raw, 'close_deadline'),
    closeOverdue: requireBoolean(raw, 'close_overdue'),
  };
}

export function parseFiscalYear(raw: unknown): FiscalYear {
  if (!isRecord(raw)) throw new ContractError('Ejercicio no válido');
  const periods = raw['periods'];
  if (!Array.isArray(periods)) throw new ContractError('Faltan los periodos del ejercicio');
  return {
    id: requireId(raw, 'id'),
    startDate: requireDate(raw, 'start_date'),
    endDate: requireDate(raw, 'end_date'),
    periods: periods.map(parsePeriod),
  };
}

export function parseChartTemplateLoad(body: unknown): ChartTemplateLoadResult {
  if (!isRecord(body)) throw new ContractError('Respuesta de la carga de la plantilla no válida');
  const created = body['accounts_created'];
  if (typeof created !== 'number' || !Number.isInteger(created)) {
    throw new ContractError('Campo «accounts_created» no es un entero');
  }
  return { accountsCreated: created };
}

/** Por qué una cuenta de la empresa no recibe las subcuentas oficiales. */
export type SkippedReason = 'entries' | 'inactive' | 'posting';

export interface SkippedBranch {
  code: string;
  name: string;
  reason: SkippedReason;
  /** Códigos oficiales que no se añaden. */
  omitted: string[];
}

/** Cuenta de la empresa que pasaría a colgar de una oficial nueva. */
export interface MovedAccount {
  code: string;
  name: string;
  parentCode: string;
  parentName: string;
}

export interface ChartCompletion {
  missing: number;
  omitted: number;
  skipped: SkippedBranch[];
  moved: MovedAccount[];
}

function isSkippedReason(value: unknown): value is SkippedReason {
  return value === 'entries' || value === 'inactive' || value === 'posting';
}

export function parseChartCompletion(body: unknown): ChartCompletion {
  if (!isRecord(body)) throw new ContractError('Respuesta de las cuentas oficiales no válida');
  const missing = body['accounts_missing'];
  const omitted = body['accounts_omitted'];
  const skipped = body['skipped'];
  const moved = body['moved'];
  if (
    typeof missing !== 'number' ||
    !Number.isInteger(missing) ||
    typeof omitted !== 'number' ||
    !Number.isInteger(omitted) ||
    !Array.isArray(skipped) ||
    !Array.isArray(moved)
  ) {
    throw new ContractError('Respuesta de las cuentas oficiales no válida');
  }
  return {
    missing,
    omitted,
    skipped: skipped.map((raw: unknown) => {
      if (!isRecord(raw)) throw new ContractError('Cuenta omitida no válida');
      const { code, name, reason } = raw;
      const codes = raw['omitted'];
      if (
        typeof code !== 'string' ||
        typeof name !== 'string' ||
        !isSkippedReason(reason) ||
        !Array.isArray(codes) ||
        !codes.every((item): item is string => typeof item === 'string')
      ) {
        throw new ContractError('Cuenta omitida no válida');
      }
      return { code, name, reason, omitted: codes };
    }),
    moved: moved.map((raw: unknown) => {
      if (!isRecord(raw)) throw new ContractError('Cuenta recolocada no válida');
      const { code, name, parent_code: parentCode, parent_name: parentName } = raw;
      if (
        typeof code !== 'string' ||
        typeof name !== 'string' ||
        typeof parentCode !== 'string' ||
        typeof parentName !== 'string'
      ) {
        throw new ContractError('Cuenta recolocada no válida');
      }
      return { code, name, parentCode, parentName };
    }),
  };
}

export interface AccountCreateInput {
  code: string;
  name: string;
  allowsPosting: boolean;
  requiresParty: boolean;
}

/** AccountCreateSerializer: los indicadores solo se envían si no son los de por defecto
 * (crear una cuenta de agrupación o que exige tercero solo puede el administrador). */
export function accountCreateBody(input: AccountCreateInput): Record<string, unknown> {
  const body: Record<string, unknown> = { code: input.code, name: input.name };
  if (!input.allowsPosting) body['allows_posting'] = false;
  if (input.requiresParty) body['requires_party'] = true;
  return body;
}

export function accountRenameBody(name: string): Record<string, string> {
  return { name };
}

export function chartTemplateLoadBody(language: string): Record<string, string> {
  return { language };
}

export interface FiscalYearCreateInput {
  startDate: string;
  /** Solo para el primer ejercicio largo; si falta, el backend usa el 31-dic. */
  endDate?: string | undefined;
}

export function fiscalYearCreateBody(input: FiscalYearCreateInput): Record<string, string> {
  const body: Record<string, string> = { start_date: input.startDate };
  if (input.endDate) body['end_date'] = input.endDate;
  return body;
}

/** Campos de los formularios de contabilidad, con su nombre en el servidor. */
const FORM_FIELDS = {
  code: 'code',
  name: 'name',
  allows_posting: 'allowsPosting',
  requires_party: 'requiresParty',
  start_date: 'startDate',
  end_date: 'endDate',
  language: 'language',
  // Terceros (PartyWriteSerializer).
  trade_name: 'tradeName',
  kind: 'kind',
  is_customer: 'isCustomer',
  is_supplier: 'isSupplier',
  tax_id: 'taxId',
  country: 'country',
  legal_form: 'legalForm',
  trade_register_number: 'tradeRegisterNumber',
  anif_code: 'anifCode',
  address: 'address',
  city: 'city',
  email: 'email',
  phone: 'phone',
  notes: 'notes',
  payment_term_days: 'paymentTermDays',
  // Periodo de los informes (PeriodParamsSerializer).
  date_from: 'dateFrom',
  date_to: 'dateTo',
} as const;

export type FormField = (typeof FORM_FIELDS)[keyof typeof FORM_FIELDS];

export interface ValidationErrors {
  /** Mensajes por campo del formulario (los del servidor, en español). */
  fields: Partial<Record<FormField, string>>;
  /** Mensajes generales: `detail`, `non_field_errors` o campos desconocidos. */
  general: string[];
}

/** Convierte errores de dominio al formato de los validadores. Los códigos son
 * metadatos, no mensajes. Los servidores anteriores siguen enviando solo detail. */
export function validationEntries(
  body: Record<string, unknown>,
  nestedLines = false,
): [string, unknown][] {
  const message = body['detail'];
  if (typeof message !== 'string' || typeof body['code'] !== 'string') {
    return Object.entries(body);
  }
  const field = body['field'];
  if (typeof field !== 'string') return [['detail', message]];
  const line = /^lines[.](\d{1,4})(?:[.]([a-z_]+))?$/.exec(field);
  if (line && !nestedLines) return [['detail', message]];
  if (line?.[1]) return [['lines', { [line[1]]: { [line[2] ?? 'line']: [message] } }]];
  return [[field, message]];
}

function messagesOf(value: unknown): string[] {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.filter((item): item is string => typeof item === 'string');
  return [];
}

/**
 * Cuerpo de un 400/403/409 de DRF: `{ detail }` (reglas de negocio y permisos) o
 * `{ campo: [mensajes] }` (validación de forma).
 */
export function parseValidationErrors(body: unknown): ValidationErrors {
  const result: ValidationErrors = { fields: {}, general: [] };
  if (!isRecord(body)) return result;
  for (const [key, value] of validationEntries(body)) {
    const messages = messagesOf(value);
    if (messages.length === 0) continue;
    const field = (FORM_FIELDS as Record<string, FormField | undefined>)[key];
    if (field) result.fields[field] = messages.join(' ');
    else result.general.push(...messages);
  }
  return result;
}

/**
 * Errores de una pantalla concreta: como `parseValidationErrors`, y además los mensajes
 * generales (`detail`) que una regla del servidor asigna a un campo se mueven a ese campo.
 */
export type ValidationErrorParser = (body: unknown) => ValidationErrors;

// ---------------------------------------------------------------------------------
// Terceros (backend/apps/parties).
//
// Formatos (serializers.py):
//   PartySerializer (administrador y contador): { id, code, name, trade_name, kind,
//     is_customer, is_supplier, tax_id, country, legal_form, trade_register_number,
//     anif_code (todos los roles; texto libre, formato POR VERIFICAR), address, city, email, phone, notes, payment_term_days, is_active, created_at,
//     created_by_email }
//   PartyPublicSerializer (lector, D-065): lo mismo SIN address, email, phone, notes ni
//     created_by_email. La ficha muestra lo que llega: nunca espera esos campos.
//   Lista: paginación de DRF (50 por página) con filtros `is_customer`, `is_supplier`,
//     `is_active` (true | false) y `search` (razón social, nombre comercial, código y NIF).
//   Escritura: POST `parties/` (Idempotency-Key opcional), POST `parties/{id}/edit/`
//     (solo los campos que cambian), POST `parties/{id}/activate/` y `/deactivate/`.

export const PARTY_KINDS = ['company', 'individual'] as const;
export type PartyKind = (typeof PARTY_KINDS)[number];

/** Datos de contacto: solo los reciben el administrador y el contador (D-065). */
export interface PartyContact {
  address: string;
  email: string;
  phone: string;
  notes: string;
}

export interface Party {
  id: string;
  /** Código corto opcional (CLI001…), en mayúsculas; '' si no tiene. */
  code: string;
  name: string;
  tradeName: string;
  kind: PartyKind;
  isCustomer: boolean;
  isSupplier: boolean;
  /** NIF normalizado (sin espacios, en mayúsculas); '' si no tiene. */
  taxId: string;
  /** ISO 3166-1 alfa-2. */
  country: string;
  legalForm: string;
  tradeRegisterNumber: string;
  /**
   * Código ANIF (Agencia Nacional de Investigación Financiera), distinto del NIF. Texto
   * libre, formato POR VERIFICAR; '' si no tiene. Lo reciben todos los roles.
   */
  anifCode: string;
  city: string;
  /** Plazo de pago por defecto en días (0 a 999); null si no tiene. */
  paymentTermDays: number | null;
  isActive: boolean;
  /** null: el rol no recibe los datos de contacto. */
  contact: PartyContact | null;
  /** Usuario que lo creó; null si el rol no ve los emails internos. */
  createdByEmail: string | null;
}

const PARTY_CONTACT_KEYS = ['address', 'email', 'phone', 'notes'] as const;
/** models.PAYMENT_TERM_MAX_DAYS */
export const PAYMENT_TERM_MAX_DAYS = 999;

function isPartyKind(value: unknown): value is PartyKind {
  return typeof value === 'string' && (PARTY_KINDS as readonly string[]).includes(value);
}

function parsePartyContact(raw: Record<string, unknown>): PartyContact | null {
  const present = PARTY_CONTACT_KEYS.filter((key) => key in raw);
  if (present.length === 0) return null;
  if (present.length !== PARTY_CONTACT_KEYS.length) {
    throw new ContractError('Datos de contacto del tercero incompletos');
  }
  return {
    address: requireString(raw, 'address'),
    email: requireString(raw, 'email'),
    phone: requireString(raw, 'phone'),
    notes: requireString(raw, 'notes'),
  };
}

function optionalPaymentTerm(raw: Record<string, unknown>): number | null {
  const value = raw['payment_term_days'];
  if (value === null) return null;
  if (
    typeof value !== 'number' ||
    !Number.isInteger(value) ||
    value < 0 ||
    value > PAYMENT_TERM_MAX_DAYS
  ) {
    throw new ContractError('Campo «payment_term_days» no es un plazo válido');
  }
  return value;
}

export function parseParty(raw: unknown): Party {
  if (!isRecord(raw)) throw new ContractError('Tercero no válido');
  const kind = raw['kind'];
  if (!isPartyKind(kind)) throw new ContractError('Tipo de tercero desconocido');
  const country = requireString(raw, 'country');
  if (!/^[A-Z]{2}$/.test(country)) throw new ContractError('País del tercero no válido');
  return {
    id: requireId(raw, 'id'),
    code: requireString(raw, 'code'),
    name: requireString(raw, 'name'),
    tradeName: requireString(raw, 'trade_name'),
    kind,
    isCustomer: requireBoolean(raw, 'is_customer'),
    isSupplier: requireBoolean(raw, 'is_supplier'),
    taxId: requireString(raw, 'tax_id'),
    country,
    legalForm: requireString(raw, 'legal_form'),
    tradeRegisterNumber: requireString(raw, 'trade_register_number'),
    anifCode: requireString(raw, 'anif_code'),
    city: requireString(raw, 'city'),
    paymentTermDays: optionalPaymentTerm(raw),
    isActive: requireBoolean(raw, 'is_active'),
    contact: parsePartyContact(raw),
    createdByEmail: optionalString(raw, 'created_by_email'),
  };
}

/** Lista paginada con el total (`count`) y si hay página anterior o siguiente. */
export interface CountedPage<T> extends Page<T> {
  count: number;
  hasPrevious: boolean;
}

export function parseCountedPage<T>(body: unknown, parseItem: (raw: unknown) => T): CountedPage<T> {
  const page = parsePage(body, parseItem);
  if (!isRecord(body)) throw new ContractError('Lista paginada no válida');
  const count = body['count'];
  if (typeof count !== 'number' || !Number.isInteger(count) || count < 0) {
    throw new ContractError('Campo «count» no es un entero');
  }
  return { ...page, count, hasPrevious: typeof body['previous'] === 'string' };
}

/** Tipo de tercero del filtro: las marcas `is_customer` e `is_supplier` del modelo. */
export const PARTY_TYPE_FILTERS = ['all', 'customers', 'suppliers', 'both', 'neither'] as const;
export type PartyTypeFilter = (typeof PARTY_TYPE_FILTERS)[number];
export const PARTY_STATUS_FILTERS = ['all', 'active', 'inactive'] as const;
export type PartyStatusFilter = (typeof PARTY_STATUS_FILTERS)[number];

export interface PartyListQuery {
  /** Texto buscado por el servidor (como mucho 100 caracteres). */
  search: string;
  type: PartyTypeFilter;
  status: PartyStatusFilter;
  page: number;
}

/** PartyFilterSerializer.search: max_length=100. */
export const PARTY_SEARCH_MAX_LENGTH = 100;

const TYPE_FLAGS: Record<PartyTypeFilter, { is_customer?: boolean; is_supplier?: boolean }> = {
  all: {},
  customers: { is_customer: true },
  suppliers: { is_supplier: true },
  both: { is_customer: true, is_supplier: true },
  neither: { is_customer: false, is_supplier: false },
};

/** Parámetros de `GET parties/` (estrictos: solo los que el backend conoce, sin repetir). */
export function partyListParams(query: PartyListQuery): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(TYPE_FLAGS[query.type])) {
    params.set(key, value ? 'true' : 'false');
  }
  if (query.status !== 'all') params.set('is_active', query.status === 'active' ? 'true' : 'false');
  const search = query.search.trim();
  if (search !== '') params.set('search', search);
  params.set('page', String(query.page));
  return params;
}

/** Campos editables de un tercero, ya limpios (sin espacios sobrantes). */
export interface PartyInput {
  code: string;
  name: string;
  tradeName: string;
  kind: PartyKind;
  isCustomer: boolean;
  isSupplier: boolean;
  taxId: string;
  country: string;
  legalForm: string;
  tradeRegisterNumber: string;
  anifCode: string;
  city: string;
  paymentTermDays: number | null;
  /** Solo si el rol ve y edita los datos de contacto. */
  contact: PartyContact | null;
}

function partyFields(input: PartyInput): Record<string, unknown> {
  const body: Record<string, unknown> = {
    code: input.code,
    name: input.name,
    trade_name: input.tradeName,
    kind: input.kind,
    is_customer: input.isCustomer,
    is_supplier: input.isSupplier,
    tax_id: input.taxId,
    country: input.country,
    legal_form: input.legalForm,
    trade_register_number: input.tradeRegisterNumber,
    anif_code: input.anifCode,
    city: input.city,
    payment_term_days: input.paymentTermDays,
  };
  if (input.contact) {
    for (const key of PARTY_CONTACT_KEYS) body[key] = input.contact[key];
  }
  return body;
}

/** PartyCreateSerializer: todos los campos del formulario. */
export function partyCreateBody(input: PartyInput): Record<string, unknown> {
  return partyFields(input);
}

/**
 * PartyEditSerializer: solo los campos que cambian (los demás no se tocan). Un cuerpo
 * vacío significa que no hay nada que guardar. Los datos de contacto solo se comparan
 * si el tercero los trae (el rol los ve).
 */
export function partyEditBody(current: Party, input: PartyInput): Record<string, unknown> {
  const before = partyFields({ ...partyToInput(current), contact: current.contact });
  const after = partyFields({ ...input, contact: current.contact ? input.contact : null });
  const body: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(after)) {
    if (before[key] !== value) body[key] = value;
  }
  return body;
}

export function partyToInput(party: Party): PartyInput {
  return {
    code: party.code,
    name: party.name,
    tradeName: party.tradeName,
    kind: party.kind,
    isCustomer: party.isCustomer,
    isSupplier: party.isSupplier,
    taxId: party.taxId,
    country: party.country,
    legalForm: party.legalForm,
    tradeRegisterNumber: party.tradeRegisterNumber,
    anifCode: party.anifCode,
    city: party.city,
    paymentTermDays: party.paymentTermDays,
    contact: party.contact,
  };
}

/**
 * Reglas de `apps/parties/services.py` que llegan como `detail` (sin campo): cada
 * mensaje empieza por el nombre del campo. Así el error se muestra debajo de su campo.
 * El backend aún no envía códigos de error; `partiesContract.test.ts` comprueba que cada
 * prefijo sigue apareciendo en services.py.
 */
export const PARTY_DETAIL_FIELD_PREFIXES: readonly (readonly [string, FormField])[] = [
  ['La razón social o nombre', 'name'],
  ['El nombre comercial', 'tradeName'],
  ['El código del tercero', 'code'],
  ['Ya existe un tercero con el código', 'code'],
  ['Ya existe un tercero con el NIF', 'taxId'],
  ['El NIF', 'taxId'],
  ['El país', 'country'],
  ['La forma jurídica', 'legalForm'],
  ['El número RCCM', 'tradeRegisterNumber'],
  ['El código ANIF', 'anifCode'],
  ['La dirección', 'address'],
  ['La ciudad', 'city'],
  ['El email', 'email'],
  ['El teléfono', 'phone'],
  ['Las notas', 'notes'],
  ['El plazo de pago', 'paymentTermDays'],
  ['El tipo de persona', 'kind'],
];

export const parsePartyValidationErrors: ValidationErrorParser = (body) => {
  const parsed = parseValidationErrors(body);
  const general: string[] = [];
  for (const message of parsed.general) {
    const match = PARTY_DETAIL_FIELD_PREFIXES.find(([prefix]) => message.startsWith(prefix));
    if (!match) {
      general.push(message);
      continue;
    }
    const field = match[1];
    const previous = parsed.fields[field];
    parsed.fields[field] = previous ? `${previous} ${message}` : message;
  }
  return { fields: parsed.fields, general };
};

// ---------------------------------------------------------------------------------
// Informes por tercero (backend/apps/accounting/report_views.py, función 5).
//
//   party-ledger/?party=&date_from=&date_to=&page= (100 líneas por página):
//     { date_from, date_to, currency, last_posting_number, last_registration_number
//       (alias del anterior), generated_at,
//       party: {id, code, name, tax_id, is_customer, is_supplier, is_active},
//       account: null | {...}, opening_balance, totals: {debit, credit}, closing_balance,
//       count, page, page_size, num_pages, results: [línea de mayor] }
//   party-balance/?date_from=&date_to=&is_customer=&is_supplier=&page=&page_size=
//     (paginado por terceros, ordenados por razón social e id; sin filtro por tercero):
//     { …cabecera, count, page, page_size, num_pages,
//       results: [{ party, accounts: [{account, code, name, …6 columnas}], totals }],
//       totals, without_party }
// Importes: texto decimal con los decimales de la moneda base. Saldos con signo:
// positivo = deudor, negativo = acreedor. Los totales los calcula el servidor.
// Storno (migración 0021): la corrección de un asiento repite sus líneas en la misma
// columna con los importes en negativo, así que el Debe y el Haber de una línea de
// corrección, y los movimientos del periodo (netos de correcciones), pueden ser negativos.

const DECIMAL = /^-?\d+(\.\d+)?$/;

export function requireDecimal(record: Record<string, unknown>, key: string): string {
  const value = requireString(record, key);
  if (!DECIMAL.test(value)) throw new ContractError(`Campo «${key}» no es un importe decimal`);
  return value;
}

/** Importe estrictamente menor que cero («-0.00» no lo es). */
export function isNegativeDecimal(value: string): boolean {
  return compareDecimals(value, '0') < 0;
}

/**
 * Foto fija de un informe (backend/apps/accounting/report_views.py, `_snapshot`): el
 * último número de CONTABILIZACIÓN incluido (`last_posting_number`, serie global de la
 * empresa que no se reinicia). `last_registration_number` es un alias con el mismo valor;
 * si llega distinto, el contrato no se cumple.
 */
export function requireLastPostingNumber(body: Record<string, unknown>): number {
  const value = requireInteger(body, 'last_posting_number');
  if (value < 0) throw new ContractError('Campo «last_posting_number» negativo');
  if (
    body['last_registration_number'] !== undefined &&
    requireInteger(body, 'last_registration_number') !== value
  ) {
    throw new ContractError('«last_registration_number» no coincide con «last_posting_number»');
  }
  return value;
}

/** Id del ejercicio (`fiscal_year`): entero positivo. */
export function requireFiscalYearId(record: Record<string, unknown>, key = 'fiscal_year'): string {
  const value = record[key];
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 1) {
    throw new ContractError(`Campo «${key}» no es un ejercicio`);
  }
  return String(value);
}

export function requireInteger(record: Record<string, unknown>, key: string): number {
  const value = record[key];
  if (typeof value !== 'number' || !Number.isSafeInteger(value)) {
    throw new ContractError(`Campo «${key}» no es un entero`);
  }
  return value;
}

export function requireRecord(
  record: Record<string, unknown>,
  key: string,
): Record<string, unknown> {
  const value = record[key];
  if (!isRecord(value)) throw new ContractError(`Campo «${key}» no es un objeto`);
  return value;
}

export function requireArray(record: Record<string, unknown>, key: string): unknown[] {
  const value = record[key];
  if (!Array.isArray(value)) throw new ContractError(`Campo «${key}» no es una lista`);
  return value;
}

export interface ReportPeriod {
  dateFrom: string;
  dateTo: string;
}

export interface ReportPageInfo {
  count: number;
  page: number;
  pageSize: number;
  numPages: number;
}

export interface DebitCredit {
  debit: string;
  credit: string;
}

/** Tercero tal como lo dan los informes (sin datos de contacto). */
export interface ReportParty {
  id: string;
  code: string;
  name: string;
  taxId: string;
  isCustomer: boolean;
  isSupplier: boolean;
  isActive: boolean;
}

export interface LedgerLine {
  entryId: string;
  /** «VE-2026-000012». */
  entryNumber: string;
  /** Número de registro: vuelve a 1 en cada ejercicio (migración 0021). */
  registrationNumber: number;
  /** Ejercicio del asiento (id). */
  fiscalYearId: string;
  journalCode: string;
  date: string;
  documentReference: string;
  entryDescription: string;
  /** Número del asiento que revierte, si es una reversión. */
  reversalOfNumber: string | null;
  lineNo: number;
  accountId: string;
  accountCode: string;
  accountName: string;
  description: string;
  debit: string;
  credit: string;
  /** Saldo acumulado tras la línea (positivo deudor, negativo acreedor). */
  balance: string;
}

export interface PartyLedger {
  period: ReportPeriod;
  currency: string;
  party: ReportParty;
  /** Saldo anterior a `period.dateFrom` (con signo). */
  openingBalance: string;
  /** Debe y Haber de todo el periodo (todas las páginas). */
  totals: DebitCredit;
  closingBalance: string;
  page: ReportPageInfo;
  lines: LedgerLine[];
}

/** Las 6 columnas del balance: saldos inicial y final netos, movimientos en bruto. */
export interface BalanceAmounts {
  openingDebit: string;
  openingCredit: string;
  periodDebit: string;
  periodCredit: string;
  closingDebit: string;
  closingCredit: string;
}

export interface PartyBalanceAccount {
  accountId: string;
  code: string;
  name: string;
  amounts: BalanceAmounts;
}

export interface PartyBalanceRow {
  party: ReportParty;
  accounts: PartyBalanceAccount[];
  /** Suma de cada columna de sus cuentas, calculada por el servidor (sin compensar). */
  totals: BalanceAmounts;
}

export interface PartyBalancePage {
  period: ReportPeriod;
  currency: string;
  /** Último número de contabilización incluido (foto fija del informe). */
  lastPostingNumber: number;
  page: ReportPageInfo;
  rows: PartyBalanceRow[];
}

export function parseReportHeader(body: Record<string, unknown>) {
  const currency = requireString(body, 'currency');
  if (!CURRENCY_CODE.test(currency)) throw new ContractError('Moneda del informe no válida');
  return {
    period: { dateFrom: requireDate(body, 'date_from'), dateTo: requireDate(body, 'date_to') },
    currency,
  };
}

export function parseReportPage(body: Record<string, unknown>): ReportPageInfo {
  return {
    count: requireInteger(body, 'count'),
    page: requireInteger(body, 'page'),
    pageSize: requireInteger(body, 'page_size'),
    numPages: requireInteger(body, 'num_pages'),
  };
}

function parseReportParty(raw: unknown): ReportParty {
  if (!isRecord(raw)) throw new ContractError('Tercero del informe no válido');
  return {
    id: requireId(raw, 'id'),
    code: requireString(raw, 'code'),
    name: requireString(raw, 'name'),
    taxId: requireString(raw, 'tax_id'),
    isCustomer: requireBoolean(raw, 'is_customer'),
    isSupplier: requireBoolean(raw, 'is_supplier'),
    isActive: requireBoolean(raw, 'is_active'),
  };
}

export function parseDebitCredit(raw: Record<string, unknown>): DebitCredit {
  return { debit: requireDecimal(raw, 'debit'), credit: requireDecimal(raw, 'credit') };
}

export function parseLedgerLine(raw: unknown): LedgerLine {
  if (!isRecord(raw)) throw new ContractError('Línea del mayor no válida');
  const line = {
    entryId: requireId(raw, 'entry'),
    entryNumber: requireString(raw, 'entry_number'),
    registrationNumber: requireInteger(raw, 'registration_number'),
    fiscalYearId: requireFiscalYearId(raw),
    journalCode: requireString(raw, 'journal_code'),
    date: requireDate(raw, 'date'),
    documentReference: requireString(raw, 'document_reference'),
    entryDescription: requireString(raw, 'entry_description'),
    reversalOfNumber: optionalString(raw, 'reversal_of_number'),
    lineNo: requireInteger(raw, 'line_no'),
    accountId: requireId(raw, 'account'),
    accountCode: requireString(raw, 'account_code'),
    accountName: requireString(raw, 'account_name'),
    description: requireString(raw, 'description'),
    debit: requireDecimal(raw, 'debit'),
    credit: requireDecimal(raw, 'credit'),
    balance: requireDecimal(raw, 'balance'),
  };
  // Solo las líneas de una corrección (storno) llevan importes negativos.
  if (
    line.reversalOfNumber === null &&
    (isNegativeDecimal(line.debit) || isNegativeDecimal(line.credit))
  ) {
    throw new ContractError('Importe negativo en una línea que no es de una corrección');
  }
  return line;
}

export function parsePartyLedger(body: unknown): PartyLedger {
  if (!isRecord(body)) throw new ContractError('Mayor del tercero no válido');
  return {
    ...parseReportHeader(body),
    party: parseReportParty(body['party']),
    openingBalance: requireDecimal(body, 'opening_balance'),
    totals: parseDebitCredit(requireRecord(body, 'totals')),
    closingBalance: requireDecimal(body, 'closing_balance'),
    page: parseReportPage(body),
    lines: requireArray(body, 'results').map(parseLedgerLine),
  };
}

export function parseBalanceAmounts(raw: unknown): BalanceAmounts {
  if (!isRecord(raw)) throw new ContractError('Importes del balance no válidos');
  return {
    openingDebit: requireDecimal(raw, 'opening_debit'),
    openingCredit: requireDecimal(raw, 'opening_credit'),
    periodDebit: requireDecimal(raw, 'period_debit'),
    periodCredit: requireDecimal(raw, 'period_credit'),
    closingDebit: requireDecimal(raw, 'closing_debit'),
    closingCredit: requireDecimal(raw, 'closing_credit'),
  };
}

/**
 * Importes del balance por tercero: los saldos inicial y final son netos y van sin signo
 * en su columna (como en el balance de comprobación); solo los movimientos del periodo
 * pueden ser negativos (storno, migración 0021).
 */
function parsePartyBalanceAmounts(raw: unknown): BalanceAmounts {
  const amounts = parseBalanceAmounts(raw);
  const balances = [
    amounts.openingDebit,
    amounts.openingCredit,
    amounts.closingDebit,
    amounts.closingCredit,
  ];
  if (balances.some(isNegativeDecimal)) {
    throw new ContractError('Saldo negativo en el balance por tercero');
  }
  return amounts;
}

function parsePartyBalanceRow(raw: unknown): PartyBalanceRow {
  if (!isRecord(raw)) throw new ContractError('Fila del balance por tercero no válida');
  return {
    party: parseReportParty(raw['party']),
    accounts: requireArray(raw, 'accounts').map((item) => {
      if (!isRecord(item)) throw new ContractError('Cuenta del balance por tercero no válida');
      return {
        accountId: requireId(item, 'account'),
        code: requireString(item, 'code'),
        name: requireString(item, 'name'),
        amounts: parsePartyBalanceAmounts(item),
      };
    }),
    totals: parsePartyBalanceAmounts(raw['totals']),
  };
}

export function parsePartyBalancePage(body: unknown): PartyBalancePage {
  if (!isRecord(body)) throw new ContractError('Balance por tercero no válido');
  return {
    ...parseReportHeader(body),
    lastPostingNumber: requireLastPostingNumber(body),
    page: parseReportPage(body),
    rows: requireArray(body, 'results').map(parsePartyBalanceRow),
  };
}

/** Periodo de un informe en la URL (StrictDateField: AAAA-MM-DD). */
export function reportPeriodParams(period: ReportPeriod): URLSearchParams {
  return new URLSearchParams({ date_from: period.dateFrom, date_to: period.dateTo });
}
