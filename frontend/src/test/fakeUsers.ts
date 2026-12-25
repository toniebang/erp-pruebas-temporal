/**
 * Backend falso de la gestión de usuarios (D-152) para las pruebas: `/api/memberships/`,
 * `/api/invitations/` (con `resend/`) y los públicos `invitations/lookup/` y `accept/`,
 * por empresa (según el Host), con la forma de los serializers reales
 * (backend/apps/core/memberships.py e invitations.py) y las reglas que usan las
 * pantallas: solo administradores (403 `NO_ROLE_MESSAGE`; sin membresía activa, 403
 * `NO_ACCESS_MESSAGE`), campos desconocidos rechazados, paginación de 50, siempre un
 * administrador activo (`last_admin`), una invitación abierta por email
 * (`invitation_pending`, la caducada se sustituye), ya miembro (`already_member`), tope
 * de pendientes (`invitation_limit`), reenvío con token y caducidad nuevos, cancelación,
 * invitaciones canceladas cuando quien las envió deja de ser administrador o se va,
 * consulta y aceptación con el mismo error para todo token no utilizable
 * (`invalid_invitation`), contraseña de la cuenta existente (`invalid_credentials`) y
 * validación de la contraseña nueva. La lista lleva la actividad de cada miembro
 * (`last_seen_at`, `has_open_session`) y la hora del servidor (`server_time`, de `now`),
 * D-195; el PATCH no. `fakeUsersFidelity.test.ts` comprueba cada regla.
 *
 * `/me/` también sale de aquí (`meRoute`): el rol de la sesión es el de su membresía,
 * así un cambio de rol propio se ve al conciliar. No reproduce los límites de
 * frecuencia de la API, la normalización completa del
 * email (`apps.core.emails`), ni el envío de correos.
 */
import {
  companyIdForHost,
  hostScoped,
  json,
  meBody,
  type RecordedRequest,
  type TestCompanyId,
} from './fakeApi';

type Role = 'admin' | 'accountant' | 'viewer';
type Handler = (request: RecordedRequest) => Response;

export const NO_ROLE_MESSAGE = 'Tu rol no permite esta acción.';
export const NO_ACCESS_MESSAGE = 'No tienes acceso a esta empresa.';
export const LAST_ADMIN_MESSAGE = 'La empresa debe conservar al menos un administrador activo.';
export const INVALID_INVITATION_MESSAGE = 'El enlace de invitación no es válido o ha caducado.';
export const INVALID_CREDENTIALS_MESSAGE =
  'La contraseña no es correcta o la cuenta no está activa.';
export const ALREADY_MEMBER_MESSAGE = 'Esa persona ya tiene acceso a esta empresa.';
export const INVITATION_PENDING_MESSAGE =
  'Ya hay una invitación pendiente para ese email. Puedes reenviarla.';
export const UNKNOWN_FIELD_MESSAGE = 'Campo no admitido.';
export const ADMIN_ALWAYS_DASHBOARD_MESSAGE =
  'Los administradores tienen siempre acceso al dashboard.';
export const INVITATION_TTL_MS = 72 * 3600 * 1000;
const PAGE_SIZE = 50;
const TOKEN_RE = /^[A-Za-z0-9_-]{20,128}$/;

export interface RawMember {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  last_login_at: string | null;
  user_is_active: boolean;
  /** Última petición a la API de la empresa (D-195); null si no consta. */
  last_seen_at: string | null;
  /** Algún refresh vigente de la empresa (`users_with_open_session`). */
  has_open_session: boolean;
  /** Membresía activa (las retiradas no se listan). */
  is_active: boolean;
  /** Acceso al dashboard guardado (D-186); un administrador lo tiene siempre. */
  can_view_dashboard: boolean;
}

export interface RawInvitation {
  id: number;
  email: string;
  role: 'accountant' | 'viewer';
  language: 'es' | 'fr' | 'en';
  created_at: string;
  expires_at: string;
  last_sent_at: string | null;
  invited_by: string;
  token: string;
  accepted: boolean;
  revoked: boolean;
}

let nextId = 9000;
const newId = () => (nextId += 1);
let tokenSerial = 0;

/** Token con el formato de `secrets.token_urlsafe(32)` (43 caracteres). */
export function newToken(): string {
  tokenSerial += 1;
  return `tok${String(tokenSerial).padStart(6, '0')}${'x'.repeat(34)}`;
}

export function member(
  id: number,
  email: string,
  role: Role,
  options: Partial<Omit<RawMember, 'id' | 'email' | 'role'>> = {},
): RawMember {
  return {
    id,
    email,
    full_name: '',
    role,
    last_login_at: null,
    user_is_active: true,
    last_seen_at: null,
    has_open_session: false,
    is_active: true,
    can_view_dashboard: false,
    ...options,
  };
}

export function invitation(
  id: number,
  email: string,
  options: Partial<Omit<RawInvitation, 'id' | 'email'>> = {},
  now = Date.now(),
): RawInvitation {
  return {
    id,
    email,
    role: 'viewer',
    language: 'es',
    created_at: new Date(now - 3600_000).toISOString(),
    expires_at: new Date(now + INVITATION_TTL_MS - 3600_000).toISOString(),
    last_sent_at: new Date(now - 3600_000).toISOString(),
    invited_by: 'ana@example.com',
    token: newToken(),
    accepted: false,
    revoked: false,
    ...options,
  };
}

/** Miembros de Alfa: Ana (sesión, admin), Bea (contadora) y Carlos (consulta, desactivado). */
export function sampleMembers(): RawMember[] {
  return [
    member(1, 'ana@example.com', 'admin', {
      full_name: 'Ana Nguema',
      last_login_at: '2026-12-15T09:30:00+00:00',
    }),
    member(2, 'bea@example.com', 'accountant', {
      full_name: 'Bea Obiang',
      last_login_at: '2026-12-10T16:05:00+00:00',
    }),
    member(3, 'carlos@example.com', 'viewer', { full_name: 'Carlos Mba', user_is_active: false }),
  ];
}

function publicMember(raw: RawMember) {
  return {
    id: raw.id,
    email: raw.email,
    full_name: raw.full_name,
    role: raw.role,
    last_login_at: raw.last_login_at,
    user_is_active: raw.user_is_active,
    can_view_dashboard: raw.can_view_dashboard,
  };
}

/** Fila de la lista (`MemberListSerializer`): el miembro y su actividad (D-195). */
function listedMember(raw: RawMember) {
  return {
    ...publicMember(raw),
    last_seen_at: raw.last_seen_at,
    has_open_session: raw.has_open_session,
  };
}

function publicInvitation(raw: RawInvitation) {
  return {
    id: raw.id,
    email: raw.email,
    role: raw.role,
    language: raw.language,
    created_at: raw.created_at,
    expires_at: raw.expires_at,
    last_sent_at: raw.last_sent_at,
    invited_by: raw.invited_by,
  };
}

function parseBody(request: RecordedRequest): unknown {
  if (request.body === null) return {};
  try {
    return JSON.parse(request.body) as unknown;
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function unknownFields(body: Record<string, unknown>, allowed: readonly string[]) {
  const unknown = Object.keys(body)
    .filter((key) => !allowed.includes(key))
    .sort();
  return unknown.length === 0
    ? null
    : json(Object.fromEntries(unknown.map((key) => [key, [UNKNOWN_FIELD_MESSAGE]])), 400);
}

function domainError(detail: string, code: string, field?: string): Response {
  return json({ detail, code, ...(field ? { field } : {}) }, 400);
}

/** Valor recibido tal como lo citaría DRF en el mensaje. */
function shown(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value);
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export class FakeUsers {
  readonly members = new Map<string, RawMember[]>();
  readonly invitations = new Map<string, RawInvitation[]>();
  /** Cuentas de la plataforma (identidad global): email → contraseña. */
  readonly accounts = new Map<string, string>();
  /** Email del usuario de la sesión (el de `meBody`). */
  sessionEmail = 'ana@example.com';
  maxPending = 50;
  dailyLimit = 100;
  private readonly attempts = new Map<string, { id: number; time: number }[]>();
  /** «Ahora» del backend (las pruebas pueden fijarlo). */
  now = () => Date.now();

  constructor(
    init: {
      members?: Record<string, RawMember[]>;
      invitations?: Record<string, RawInvitation[]>;
      accounts?: Record<string, string>;
    } = {},
  ) {
    for (const [company, list] of Object.entries(init.members ?? {})) {
      this.members.set(company, list);
    }
    for (const [company, list] of Object.entries(init.invitations ?? {})) {
      this.invitations.set(company, list);
      this.attempts.set(
        company,
        list.map((item) => ({
          id: item.id,
          time: Date.parse(item.last_sent_at ?? item.created_at),
        })),
      );
    }
    for (const list of this.members.values()) {
      for (const raw of list) this.accounts.set(raw.email, 'contraseña-de-prueba');
    }
    for (const [email, password] of Object.entries(init.accounts ?? {})) {
      this.accounts.set(email, password);
    }
  }

  routes(): Record<string, Handler> {
    return {
      ...hostScoped({
        '/me/': (request) => this.me(request),
        '/memberships/': (request) => this.listMembers(request),
        '/memberships/*/': (request) => this.memberDetail(request),
        '/memberships/*/dashboard-access/': (request) => this.dashboardAccess(request),
        '/invitations/': (request) =>
          request.method === 'POST' ? this.invite(request) : this.listInvitations(request),
        '/invitations/*/': (request) => this.revoke(request),
        '/invitations/*/resend/': (request) => this.resend(request),
      }),
      // Públicos: sin token de sesión; en un Host sin empresa, el mismo error genérico.
      '/invitations/lookup/': (request) => this.lookup(request),
      '/invitations/accept/': (request) => this.accept(request),
    };
  }

  // ------------------------------------------------------------------ ayudas

  private company(request: RecordedRequest): TestCompanyId {
    const company = companyIdForHost(request.host);
    if (company === null) throw new Error('Host sin empresa en una ruta con sesión');
    return company;
  }

  private membersOf(company: string): RawMember[] {
    let list = this.members.get(company);
    if (!list) {
      list = [];
      this.members.set(company, list);
    }
    return list;
  }

  private invitationsOf(company: string): RawInvitation[] {
    let list = this.invitations.get(company);
    if (!list) {
      list = [];
      this.invitations.set(company, list);
    }
    return list;
  }

  private activeMembers(company: string): RawMember[] {
    return this.membersOf(company).filter((raw) => raw.is_active);
  }

  /** Rol de la sesión en la empresa, o null sin membresía activa. */
  roleOf(company: string): Role | null {
    const own = this.activeMembers(company).find(
      (raw) => raw.email.toLowerCase() === this.sessionEmail.toLowerCase(),
    );
    return own?.role ?? null;
  }

  /** `CompanyScopedMixin`: membresía activa (si no, 403) y rol admin (si no, 403). */
  private adminCheck(company: string): Response | null {
    const role = this.roleOf(company);
    if (role === null) return json({ detail: NO_ACCESS_MESSAGE }, 403);
    if (role !== 'admin') return json({ detail: NO_ROLE_MESSAGE }, 403);
    return null;
  }

  private pending(company: string): RawInvitation[] {
    const now = this.now();
    return this.open(company).filter((raw) => Date.parse(raw.expires_at) > now);
  }

  private open(company: string): RawInvitation[] {
    return this.invitationsOf(company).filter((raw) => !raw.accepted && !raw.revoked);
  }

  private page<T>(
    request: RecordedRequest,
    items: T[],
    serialize: (item: T) => unknown,
    extra: Record<string, unknown> = {},
  ) {
    const url = new URL(request.url, 'http://x');
    for (const key of url.searchParams.keys()) {
      if (key !== 'page') return json({ [key]: ['Parámetro no admitido.'] }, 400);
    }
    const raw = url.searchParams.get('page') ?? '1';
    if (!/^[0-9]{1,19}$/.test(raw)) {
      return json({ page: ['El número de página debe ser un entero.'] }, 400);
    }
    const page = Number(raw);
    const pages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
    if (page < 1 || page > pages) return json({ detail: 'Página inválida.' }, 404);
    const results = items.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map(serialize);
    const link = (n: number) => `http://testserver${url.pathname}?page=${String(n)}`;
    return json({
      count: items.length,
      next: page < pages ? link(page + 1) : null,
      previous: page > 1 ? link(page - 1) : null,
      results,
      ...extra,
    });
  }

  /** Id de la ruta: `/api/<recurso>/<id>/…`. */
  private idFrom(request: RecordedRequest): number {
    const segments = new URL(request.url, 'http://x').pathname.split('/').filter(Boolean);
    return Number(segments[2]);
  }

  // ------------------------------------------------- acceso al dashboard (D-186)

  /** `PATCH memberships/{id}/dashboard-access/` (`DashboardAccessView`). */
  private dashboardAccess(request: RecordedRequest): Response {
    if (request.method !== 'PATCH') return json({ detail: 'Método no permitido.' }, 405);
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    const body = parseBody(request);
    if (!isRecord(body)) return json({ non_field_errors: ['Datos no válidos.'] }, 400);
    const unknown = unknownFields(body, ['can_view_dashboard']);
    if (unknown) return unknown;
    const value = body['can_view_dashboard'];
    if (typeof value !== 'boolean') {
      return json({ can_view_dashboard: ['Debe ser un valor booleano.'] }, 400);
    }
    const target = this.activeMembers(company).find((raw) => raw.id === this.idFrom(request));
    if (!target) return json({ detail: 'No encontrado.' }, 404);
    if (target.role === 'admin') {
      return domainError(ADMIN_ALWAYS_DASHBOARD_MESSAGE, 'admin_always_has_dashboard');
    }
    target.can_view_dashboard = value;
    return json(publicMember(target));
  }

  // ------------------------------------------------------------------ /me/

  private me(request: RecordedRequest): Response {
    const company = this.company(request);
    const role = this.roleOf(company);
    if (role === null) return json({ detail: NO_ACCESS_MESSAGE }, 403);
    return json(meBody(company, role));
  }

  // ------------------------------------------------------------------ miembros

  private listMembers(request: RecordedRequest): Response {
    if (request.method !== 'GET') return json({ detail: 'Método no permitido.' }, 405);
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    const list = [...this.activeMembers(company)].sort((a, b) =>
      a.email === b.email ? a.id - b.id : a.email < b.email ? -1 : 1,
    );
    // `server_time` como DRF: ISO con «Z» en UTC.
    const serverTime = new Date(this.now()).toISOString().replace('.000Z', 'Z');
    return this.page(request, list, listedMember, { server_time: serverTime });
  }

  private leavesNoAdmin(company: string, target: RawMember, role: Role | null): boolean {
    if (target.role !== 'admin' || role === 'admin') return false;
    return !this.activeMembers(company).some(
      (raw) => raw !== target && raw.role === 'admin' && raw.user_is_active,
    );
  }

  private memberDetail(request: RecordedRequest): Response {
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    let role: Role | null = null;
    if (request.method === 'PATCH') {
      const body = parseBody(request);
      if (!isRecord(body)) return json({ non_field_errors: ['Datos no válidos.'] }, 400);
      const unknown = unknownFields(body, ['role']);
      if (unknown) return unknown;
      const value = body['role'];
      if (value !== 'admin' && value !== 'accountant' && value !== 'viewer') {
        return json({ role: [`"${shown(value)}" no es una elección válida.`] }, 400);
      }
      role = value;
    } else if (request.method !== 'DELETE') {
      return json({ detail: 'Método no permitido.' }, 405);
    }
    const id = this.idFrom(request);
    const target = this.activeMembers(company).find((raw) => raw.id === id);
    if (!target) return json({ detail: 'No encontrado.' }, 404);
    if (role === target.role) return json(publicMember(target));
    if (this.leavesNoAdmin(company, target, role)) {
      return domainError(LAST_ADMIN_MESSAGE, 'last_admin');
    }
    // Deja de ser administrador o se va: sus invitaciones abiertas dejan de valer; con
    // la baja, también las dirigidas a su email (`revoke_for_access_change`).
    if (target.role === 'admin' || role === null) {
      for (const raw of this.open(company)) {
        const email = target.email.toLowerCase();
        if (raw.invited_by.toLowerCase() === email) raw.revoked = true;
        else if (role === null && raw.email.toLowerCase() === email) raw.revoked = true;
      }
    }
    if (role === null) {
      target.is_active = false;
      // Al dejar de ser miembro pierde el acceso al dashboard (docs/dashboard.md §6).
      target.can_view_dashboard = false;
      return new Response(null, { status: 204 });
    }
    // Al pasar a administrador o dejar de serlo, el acceso al dashboard vuelve a false.
    if (target.role === 'admin' || role === 'admin') target.can_view_dashboard = false;
    target.role = role;
    return json(publicMember(target));
  }

  // ------------------------------------------------------------------ invitaciones

  private listInvitations(request: RecordedRequest): Response {
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    const list = [...this.pending(company)].sort((a, b) =>
      a.email === b.email ? a.id - b.id : a.email < b.email ? -1 : 1,
    );
    return this.page(request, list, publicInvitation);
  }

  private isMember(company: string, email: string): boolean {
    return this.activeMembers(company).some((raw) => raw.email.toLowerCase() === email);
  }

  private invite(request: RecordedRequest): Response {
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    const body = parseBody(request);
    if (!isRecord(body)) return json({ non_field_errors: ['Datos no válidos.'] }, 400);
    const unknown = unknownFields(body, ['email', 'role', 'language']);
    if (unknown) return unknown;
    const errors: Record<string, string[]> = {};
    const emailValue = body['email'];
    if (typeof emailValue !== 'string' || emailValue.trim() === '') {
      errors['email'] = ['Este campo es requerido.'];
    } else if (!EMAIL_RE.test(emailValue.trim()) || emailValue.length > 254) {
      errors['email'] = ['Introduzca una dirección de correo electrónico válida.'];
    }
    const role = body['role'];
    if (role !== 'accountant' && role !== 'viewer') {
      errors['role'] =
        role === undefined
          ? ['Este campo es requerido.']
          : [`"${shown(role)}" no es una elección válida.`];
    }
    const language = body['language'] ?? 'es';
    if (language !== 'es' && language !== 'fr' && language !== 'en') {
      errors['language'] = [`"${shown(language)}" no es una elección válida.`];
    }
    if (Object.keys(errors).length > 0) return json(errors, 400);
    const email = String(emailValue).trim().toLowerCase();
    if (this.isMember(company, email)) {
      return domainError(ALREADY_MEMBER_MESSAGE, 'already_member', 'email');
    }
    const now = this.now();
    const previous = this.open(company).find((raw) => raw.email.toLowerCase() === email);
    if (previous && Date.parse(previous.expires_at) > now) {
      return domainError(INVITATION_PENDING_MESSAGE, 'invitation_pending', 'email');
    }
    if (this.pending(company).length >= this.maxPending) {
      return domainError(this.limitMessage(), 'invitation_limit');
    }
    const deniedAttempt = this.reserveAttempt(company, now);
    if (deniedAttempt) return deniedAttempt;
    if (previous) previous.revoked = true;
    const created: RawInvitation = {
      id: newId(),
      email,
      role: role as 'accountant' | 'viewer',
      language: language as 'es' | 'fr' | 'en',
      created_at: new Date(now).toISOString(),
      expires_at: new Date(now + INVITATION_TTL_MS).toISOString(),
      last_sent_at: null,
      invited_by: this.sessionEmail,
      token: newToken(),
      accepted: false,
      revoked: false,
    };
    this.recordAttempt(company, created.id, now);
    this.invitationsOf(company).push(created);
    return json(publicInvitation(created), 201);
  }

  private recordAttempt(company: string, id: number, time: number) {
    const attempts = this.attempts.get(company) ?? [];
    attempts.push({ id, time });
    this.attempts.set(company, attempts);
  }

  private reserveAttempt(company: string, now: number, id?: number) {
    const attempts = this.attempts.get(company) ?? [];
    if (id !== undefined) {
      const previous = attempts.filter((item) => item.id === id);
      if (previous.length >= 5) {
        return domainError(
          'Se han realizado 5 intentos de envío de esta invitación. Revócala y crea otra si hace falta.',
          'invitation_send_limit',
        );
      }
      if (previous.some((item) => item.time > now - 60_000)) {
        return domainError(
          'Espera un minuto desde el último intento antes de reenviar la invitación.',
          'invitation_resend_too_soon',
        );
      }
    }
    if (attempts.filter((item) => item.time > now - 86_400_000).length >= this.dailyLimit) {
      return domainError(
        'La empresa ha alcanzado el límite de intentos de envío de invitaciones en las últimas 24 horas. Inténtalo más tarde.',
        'company_send_limit',
      );
    }
    return null;
  }

  limitMessage(): string {
    return (
      `La empresa ya tiene ${String(this.maxPending)} invitaciones pendientes. ` +
      'Revoca alguna o espera a que se acepten o caduquen.'
    );
  }

  private resend(request: RecordedRequest): Response {
    if (request.method !== 'POST') return json({ detail: 'Método no permitido.' }, 405);
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    const body = parseBody(request);
    if (!isRecord(body)) return json({ non_field_errors: ['Datos no válidos.'] }, 400);
    const unknown = unknownFields(body, []);
    if (unknown) return unknown;
    const id = this.idFrom(request);
    const target = this.open(company).find((raw) => raw.id === id);
    if (!target) return json({ detail: 'No encontrado.' }, 404);
    if (this.isMember(company, target.email.toLowerCase())) {
      return domainError(ALREADY_MEMBER_MESSAGE, 'already_member', 'email');
    }
    const now = this.now();
    if (Date.parse(target.expires_at) <= now && this.pending(company).length >= this.maxPending) {
      return domainError(this.limitMessage(), 'invitation_limit');
    }
    const deniedAttempt = this.reserveAttempt(company, now, target.id);
    if (deniedAttempt) return deniedAttempt;
    this.recordAttempt(company, target.id, now);
    target.last_sent_at = null;
    target.token = newToken();
    target.expires_at = new Date(now + INVITATION_TTL_MS).toISOString();
    return json(publicInvitation(target));
  }

  private revoke(request: RecordedRequest): Response {
    if (request.method !== 'DELETE') return json({ detail: 'Método no permitido.' }, 405);
    const company = this.company(request);
    const denied = this.adminCheck(company);
    if (denied) return denied;
    const id = this.idFrom(request);
    const target = this.open(company).find((raw) => raw.id === id);
    if (!target) return json({ detail: 'No encontrado.' }, 404);
    target.revoked = true;
    return new Response(null, { status: 204 });
  }

  // ------------------------------------------------------------------ públicos

  /** Invitación utilizable del token en la empresa del Host, o null (error genérico). */
  private usable(request: RecordedRequest, token: unknown): RawInvitation | null {
    const company = companyIdForHost(request.host);
    if (company === null || typeof token !== 'string' || !TOKEN_RE.test(token)) return null;
    return this.pending(company).find((raw) => raw.token === token) ?? null;
  }

  private publicBody(request: RecordedRequest, allowed: readonly string[]) {
    if (request.method !== 'POST') return json({ detail: 'Método no permitido.' }, 405);
    if ('authorization' in request.headers) {
      throw new Error('Petición pública con Authorization');
    }
    const body = parseBody(request);
    if (!isRecord(body)) return json({ non_field_errors: ['Datos no válidos.'] }, 400);
    return unknownFields(body, allowed) ?? body;
  }

  private lookup(request: RecordedRequest): Response {
    const body = this.publicBody(request, ['token']);
    if (body instanceof Response) return body;
    if (typeof body['token'] !== 'string')
      return json({ token: ['Este campo es requerido.'] }, 400);
    const found = this.usable(request, body['token']);
    if (!found) return domainError(INVALID_INVITATION_MESSAGE, 'invalid_invitation');
    const company = companyIdForHost(request.host) as TestCompanyId;
    return json({
      company_name: meBody(company).company.name,
      email: found.email,
      role: found.role,
      expires_at: found.expires_at,
      account_exists: this.accounts.has(found.email.toLowerCase()),
    });
  }

  private accept(request: RecordedRequest): Response {
    const body = this.publicBody(request, ['token', 'password', 'full_name']);
    if (body instanceof Response) return body;
    const errors: Record<string, string[]> = {};
    if (typeof body['token'] !== 'string') errors['token'] = ['Este campo es requerido.'];
    if (typeof body['password'] !== 'string') errors['password'] = ['Este campo es requerido.'];
    if (Object.keys(errors).length > 0) return json(errors, 400);
    const found = this.usable(request, body['token']);
    if (!found) return domainError(INVALID_INVITATION_MESSAGE, 'invalid_invitation');
    const company = companyIdForHost(request.host) as TestCompanyId;
    const email = found.email.toLowerCase();
    const password = String(body['password']);
    const fullName = typeof body['full_name'] === 'string' ? body['full_name'].trim() : '';
    const existing = this.accounts.get(email);
    let name = fullName;
    if (existing !== undefined) {
      if (existing !== password) {
        return domainError(INVALID_CREDENTIALS_MESSAGE, 'invalid_credentials', 'password');
      }
      name = this.membersOf(company).find((raw) => raw.email === email)?.full_name ?? '';
    } else {
      const problems: string[] = [];
      if (Array.from(password).length < 12) {
        problems.push('Esta contraseña es demasiado corta. Debe contener al menos 12 caracteres.');
      }
      if (/^\d+$/.test(password)) problems.push('Esta contraseña es completamente numérica.');
      if (problems.length > 0) return json({ password: problems }, 400);
      this.accounts.set(email, password);
    }
    const previous = this.membersOf(company).find((raw) => raw.email === email);
    if (!previous) {
      this.membersOf(company).push(member(newId(), email, found.role, { full_name: name }));
    } else if (!previous.is_active) {
      previous.is_active = true;
      previous.role = found.role;
    }
    found.accepted = true;
    const role = this.membersOf(company).find((raw) => raw.email === email)?.role ?? found.role;
    return json({ company_name: meBody(company).company.name, email, role });
  }
}
