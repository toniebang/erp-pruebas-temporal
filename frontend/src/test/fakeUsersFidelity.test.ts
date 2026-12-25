/// <reference types="node" />
/**
 * Fidelidad del backend falso de usuarios (fakeUsers.ts) frente a las reglas REALES de
 * backend/apps/core/memberships.py e invitations.py (y de api.py, permissions.py y
 * fields.py para los 403 y los campos desconocidos).
 *
 * Cada prueba describe lo que hace el backend real. El último bloque comprueba que los
 * mensajes y códigos que devuelve el falso siguen escritos así en el código Python: si
 * el backend cambia uno, las pruebas de pantalla dejarían de reflejarlo.
 */
import { readFileSync } from 'node:fs';
import { URL as NodeURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import apiPy from '../../../backend/apps/core/api.py?raw';
import dashboardAccessPy from '../../../backend/apps/core/dashboard_access.py?raw';
import fieldsPy from '../../../backend/apps/core/fields.py?raw';
import invitationsPy from '../../../backend/apps/core/invitations.py?raw';
import membershipsPy from '../../../backend/apps/core/memberships.py?raw';
import permissionsPy from '../../../backend/apps/core/permissions.py?raw';
import { defined, hostFor, type RecordedRequest } from './fakeApi';
import {
  ADMIN_ALWAYS_DASHBOARD_MESSAGE,
  ALREADY_MEMBER_MESSAGE,
  FakeUsers,
  INVALID_CREDENTIALS_MESSAGE,
  INVALID_INVITATION_MESSAGE,
  invitation,
  INVITATION_PENDING_MESSAGE,
  INVITATION_TTL_MS,
  LAST_ADMIN_MESSAGE,
  member,
  NO_ACCESS_MESSAGE,
  NO_ROLE_MESSAGE,
  sampleMembers,
  UNKNOWN_FIELD_MESSAGE,
} from './fakeUsers';

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE';

function call(
  fake: FakeUsers,
  method: Method,
  url: string,
  body?: unknown,
  host = hostFor('1'),
): Response {
  const routes = fake.routes();
  const path = url.split('?')[0] ?? url;
  const segments = path.split('/').filter(Boolean);
  const request: RecordedRequest = {
    url: `/api${url}`,
    method,
    headers: {},
    body: body === undefined ? null : JSON.stringify(body),
    host,
  };
  const route =
    routes[path] ??
    (segments.length === 2 ? routes[`/${segments[0] ?? ''}/*/`] : undefined) ??
    (segments.length === 3 ? routes[`/${segments[0] ?? ''}/*/${segments[2] ?? ''}/`] : undefined);
  return defined(route)(request);
}

async function bodyOf(response: Response): Promise<Record<string, unknown>> {
  return (await response.json()) as Record<string, unknown>;
}

function fakeWith(adminRole: 'admin' | 'accountant' | 'viewer' = 'admin') {
  const members = sampleMembers();
  defined(members[0]).role = adminRole;
  return new FakeUsers({
    members: { '1': members },
    invitations: { '1': [invitation(50, 'dora@example.com', { role: 'accountant' })] },
  });
}

describe('backend falso de usuarios: miembros', () => {
  it('lista solo las membresías activas, por email, con la forma de MemberSerializer', async () => {
    const fake = fakeWith();
    defined(fake.members.get('1')).push(
      member(4, 'aaa@example.com', 'viewer', { is_active: false }),
    );
    const body = await bodyOf(call(fake, 'GET', '/memberships/?page=1'));
    expect(body['count']).toBe(3);
    const results = body['results'] as Record<string, unknown>[];
    expect(results.map((r) => r['email'])).toEqual([
      'ana@example.com',
      'bea@example.com',
      'carlos@example.com',
    ]);
    expect(Object.keys(defined(results[0])).sort()).toEqual(
      [
        'can_view_dashboard',
        'email',
        'full_name',
        'has_open_session',
        'id',
        'last_login_at',
        'last_seen_at',
        'role',
        'user_is_active',
      ].sort(),
    );
  });

  it('la lista lleva server_time (hora del servidor) junto a count y results (D-195)', async () => {
    const fake = fakeWith();
    fake.now = () => Date.parse('2026-12-19T10:15:00Z');
    defined(fake.members.get('1'))[1] = member(2, 'bea@example.com', 'accountant', {
      last_seen_at: '2026-12-19T10:12:00Z',
      has_open_session: true,
    });
    const body = await bodyOf(call(fake, 'GET', '/memberships/?page=1'));
    expect(body['server_time']).toBe('2026-12-19T10:15:00Z');
    expect(defined((body['results'] as Record<string, unknown>[])[1])).toMatchObject({
      last_seen_at: '2026-12-19T10:12:00Z',
      has_open_session: true,
    });
  });

  it('el PATCH responde sin la actividad (MemberSerializer, no el de la lista)', async () => {
    const fake = fakeWith();
    const changed = await bodyOf(call(fake, 'PATCH', '/memberships/2/', { role: 'viewer' }));
    expect(changed).not.toHaveProperty('last_seen_at');
    expect(changed).not.toHaveProperty('has_open_session');
  });

  it('solo el administrador lista y escribe (403 con el mensaje del rol); sin membresía, el de acceso', async () => {
    const fake = fakeWith('accountant');
    const denied = call(fake, 'GET', '/memberships/');
    expect(denied.status).toBe(403);
    expect((await bodyOf(denied))['detail']).toBe(NO_ROLE_MESSAGE);
    expect(call(fake, 'PATCH', '/memberships/2/', { role: 'viewer' }).status).toBe(403);
    expect(call(fake, 'DELETE', '/memberships/2/').status).toBe(403);
    expect(
      call(fake, 'POST', '/invitations/', { email: 'x@example.com', role: 'viewer' }).status,
    ).toBe(403);
    defined(defined(fake.members.get('1'))[0]).is_active = false;
    expect((await bodyOf(call(fake, 'GET', '/memberships/')))['detail']).toBe(NO_ACCESS_MESSAGE);
  });

  it('rechaza parámetros y campos desconocidos', async () => {
    const fake = fakeWith();
    expect(call(fake, 'GET', '/memberships/?search=a').status).toBe(400);
    const unknown = call(fake, 'PATCH', '/memberships/2/', { role: 'viewer', extra: 1 });
    expect(unknown.status).toBe(400);
    expect(await bodyOf(unknown)).toEqual({ extra: [UNKNOWN_FIELD_MESSAGE] });
  });

  it('cambia el rol y devuelve el miembro; el mismo rol no cambia nada', async () => {
    const fake = fakeWith();
    const changed = await bodyOf(call(fake, 'PATCH', '/memberships/2/', { role: 'viewer' }));
    expect(changed['role']).toBe('viewer');
    expect((await bodyOf(call(fake, 'PATCH', '/memberships/2/', { role: 'viewer' })))['role']).toBe(
      'viewer',
    );
  });

  it('last_admin: el único administrador activo no puede dejar de serlo ni irse', async () => {
    const fake = fakeWith();
    for (const response of [
      call(fake, 'PATCH', '/memberships/1/', { role: 'accountant' }),
      call(fake, 'DELETE', '/memberships/1/'),
    ]) {
      expect(response.status).toBe(400);
      expect(await bodyOf(response)).toEqual({ detail: LAST_ADMIN_MESSAGE, code: 'last_admin' });
    }
  });

  it('un administrador con la cuenta desactivada no cuenta como el otro administrador', () => {
    const fake = fakeWith();
    defined(fake.members.get('1')).push(
      member(5, 'zoe@example.com', 'admin', { user_is_active: false }),
    );
    expect(call(fake, 'DELETE', '/memberships/1/').status).toBe(400);
    defined(defined(fake.members.get('1'))[3]).user_is_active = true;
    expect(call(fake, 'DELETE', '/memberships/1/').status).toBe(204);
  });

  it('quien deja de ser administrador o se va pierde sus invitaciones abiertas', async () => {
    const fake = fakeWith();
    defined(fake.members.get('1'))[1] = member(2, 'bea@example.com', 'admin');
    defined(fake.invitations.get('1')).push(
      invitation(60, 'eva@example.com', { invited_by: 'bea@example.com' }),
    );
    expect(call(fake, 'PATCH', '/memberships/2/', { role: 'accountant' }).status).toBe(200);
    const emails = (
      (await bodyOf(call(fake, 'GET', '/invitations/')))['results'] as {
        email: string;
      }[]
    ).map((r) => r.email);
    expect(emails).toEqual(['dora@example.com']);
  });

  it('retirar el acceso responde 204 y la persona deja de aparecer; un id desconocido, 404', async () => {
    const fake = fakeWith();
    expect(call(fake, 'DELETE', '/memberships/2/').status).toBe(204);
    expect((await bodyOf(call(fake, 'GET', '/memberships/')))['count']).toBe(2);
    expect(call(fake, 'DELETE', '/memberships/2/').status).toBe(404);
  });
});

describe('backend falso de usuarios: invitaciones del administrador', () => {
  it('lista las pendientes y vigentes con la forma de InvitationSerializer', async () => {
    const fake = fakeWith();
    defined(fake.invitations.get('1')).push(
      invitation(51, 'caducada@example.com', {
        expires_at: new Date(Date.now() - 1000).toISOString(),
      }),
      invitation(52, 'revocada@example.com', { revoked: true }),
    );
    const body = await bodyOf(call(fake, 'GET', '/invitations/'));
    const results = body['results'] as Record<string, unknown>[];
    expect(results.map((r) => r['email'])).toEqual(['dora@example.com']);
    expect(Object.keys(defined(results[0])).sort()).toEqual(
      [
        'created_at',
        'email',
        'expires_at',
        'id',
        'invited_by',
        'language',
        'last_sent_at',
        'role',
      ].sort(),
    );
  });

  it('crea con email en minúsculas, idioma por defecto es y caducidad a 72 horas (201)', async () => {
    const fake = fakeWith();
    const response = call(fake, 'POST', '/invitations/', {
      email: ' Eva@Example.com ',
      role: 'viewer',
    });
    expect(response.status).toBe(201);
    const body = await bodyOf(response);
    expect(body['email']).toBe('eva@example.com');
    expect(body['language']).toBe('es');
    expect(body['invited_by']).toBe('ana@example.com');
    expect(Date.parse(String(body['expires_at'])) - Date.parse(String(body['created_at']))).toBe(
      INVITATION_TTL_MS,
    );
  });

  it('solo contador o consulta (validación del serializer) e idioma es|fr|en', async () => {
    const fake = fakeWith();
    const admin = call(fake, 'POST', '/invitations/', { email: 'e@example.com', role: 'admin' });
    expect(admin.status).toBe(400);
    expect(Object.keys(await bodyOf(admin))).toEqual(['role']);
    const language = call(fake, 'POST', '/invitations/', {
      email: 'e@example.com',
      role: 'viewer',
      language: 'de',
    });
    expect(Object.keys(await bodyOf(language))).toEqual(['language']);
  });

  it('already_member e invitation_pending van al campo email', async () => {
    const fake = fakeWith();
    expect(
      await bodyOf(
        call(fake, 'POST', '/invitations/', { email: 'BEA@example.com', role: 'viewer' }),
      ),
    ).toEqual({ detail: ALREADY_MEMBER_MESSAGE, code: 'already_member', field: 'email' });
    expect(
      await bodyOf(
        call(fake, 'POST', '/invitations/', { email: 'dora@example.com', role: 'viewer' }),
      ),
    ).toEqual({ detail: INVITATION_PENDING_MESSAGE, code: 'invitation_pending', field: 'email' });
  });

  it('una invitación caducada del mismo email se sustituye por la nueva', () => {
    const fake = fakeWith();
    defined(defined(fake.invitations.get('1'))[0]).expires_at = new Date(
      Date.now() - 1000,
    ).toISOString();
    expect(
      call(fake, 'POST', '/invitations/', { email: 'dora@example.com', role: 'viewer' }).status,
    ).toBe(201);
    expect(defined(defined(fake.invitations.get('1'))[0]).revoked).toBe(true);
  });

  it('invitation_limit al llegar al tope de pendientes', async () => {
    const fake = fakeWith();
    fake.maxPending = 1;
    const body = await bodyOf(
      call(fake, 'POST', '/invitations/', { email: 'eva@example.com', role: 'viewer' }),
    );
    expect(body['code']).toBe('invitation_limit');
    expect(body['detail']).toBe(fake.limitMessage());
  });

  it('reenviar cambia el token y la caducidad (el enlace anterior deja de valer); exige {}', async () => {
    const fake = fakeWith();
    const before = defined(defined(fake.invitations.get('1'))[0]);
    const oldToken = before.token;
    const oldExpiry = before.expires_at;
    expect(call(fake, 'POST', '/invitations/50/resend/', { x: 1 }).status).toBe(400);
    const response = call(fake, 'POST', '/invitations/50/resend/', {});
    expect(response.status).toBe(200);
    expect(before.last_sent_at).toBeNull();
    expect((await bodyOf(response))['last_sent_at']).toBeNull();
    expect(before.token).not.toBe(oldToken);
    expect(before.expires_at).not.toBe(oldExpiry);
    const lookup = call(fake, 'POST', '/invitations/lookup/', { token: oldToken });
    expect((await bodyOf(lookup))['code']).toBe('invalid_invitation');
  });

  it('cuenta intentos sin confirmar y conserva el enlace si rechaza el reenvío', async () => {
    const fake = fakeWith();
    let now = Date.now();
    fake.now = () => now;
    const retry = () => call(fake, 'POST', '/invitations/50/resend/', {});
    const item = defined(defined(fake.invitations.get('1'))[0]);
    expect(retry().status).toBe(200);
    const token = item.token;
    expect((await bodyOf(retry()))['code']).toBe('invitation_resend_too_soon');
    expect(item.token).toBe(token);
    for (let i = 0; i < 3; i++) {
      now += 60_000;
      expect(retry().status).toBe(200);
    }
    now += 60_000;
    expect((await bodyOf(retry()))['code']).toBe('invitation_send_limit');
  });

  it('la cuota de empresa incluye las revocadas y libera intentos a las 24 horas', async () => {
    const fake = fakeWith();
    fake.dailyLimit = 1;
    let now = Date.parse(defined(defined(fake.invitations.get('1'))[0]).created_at);
    fake.now = () => now;
    expect(call(fake, 'DELETE', '/invitations/50/').status).toBe(204);
    const invite = () =>
      call(fake, 'POST', '/invitations/', {
        email: 'otra@example.com',
        role: 'viewer',
        language: 'es',
      });
    expect((await bodyOf(invite()))['code']).toBe('company_send_limit');
    now += 86_400_000;
    expect(invite().status).toBe(201);
  });

  it('cancelar responde 204; una cerrada o desconocida, 404', () => {
    const fake = fakeWith();
    expect(call(fake, 'DELETE', '/invitations/50/').status).toBe(204);
    expect(call(fake, 'DELETE', '/invitations/50/').status).toBe(404);
    expect(call(fake, 'POST', '/invitations/50/resend/', {}).status).toBe(404);
  });
});

describe('backend falso de usuarios: consulta y aceptación públicas', () => {
  it('lookup devuelve empresa, email, rol, caducidad y si ya hay cuenta', async () => {
    const fake = fakeWith();
    const token = defined(defined(fake.invitations.get('1'))[0]).token;
    expect(await bodyOf(call(fake, 'POST', '/invitations/lookup/', { token }))).toEqual({
      company_name: 'Alfa SA',
      email: 'dora@example.com',
      role: 'accountant',
      expires_at: defined(defined(fake.invitations.get('1'))[0]).expires_at,
      account_exists: false,
    });
  });

  it('el mismo error para token mal formado, desconocido, de otra empresa, caducado o usado', async () => {
    const fake = fakeWith();
    const raw = defined(defined(fake.invitations.get('1'))[0]);
    const codes = async (token: string, host?: string) =>
      (await bodyOf(call(fake, 'POST', '/invitations/lookup/', { token }, host)))['code'];
    expect(await codes('corto')).toBe('invalid_invitation');
    expect(await codes('y'.repeat(43))).toBe('invalid_invitation');
    expect(await codes(raw.token, hostFor('2'))).toBe('invalid_invitation');
    raw.expires_at = new Date(Date.now() - 1).toISOString();
    expect(await codes(raw.token)).toBe('invalid_invitation');
    const body = await bodyOf(call(fake, 'POST', '/invitations/lookup/', { token: 'corto' }));
    expect(body['detail']).toBe(INVALID_INVITATION_MESSAGE);
  });

  it('acepta creando la cuenta: valida la contraseña nueva por campo', async () => {
    const fake = fakeWith();
    const token = defined(defined(fake.invitations.get('1'))[0]).token;
    const short = call(fake, 'POST', '/invitations/accept/', { token, password: 'corta' });
    expect(short.status).toBe(400);
    expect(Object.keys(await bodyOf(short))).toEqual(['password']);
    const ok = call(fake, 'POST', '/invitations/accept/', {
      token,
      password: 'una contraseña larga',
      full_name: ' Dora Ela ',
    });
    expect(await bodyOf(ok)).toEqual({
      company_name: 'Alfa SA',
      email: 'dora@example.com',
      role: 'accountant',
    });
    // Un solo uso.
    expect(
      (await bodyOf(call(fake, 'POST', '/invitations/accept/', { token, password: 'x' })))['code'],
    ).toBe('invalid_invitation');
  });

  it('con cuenta previa exige su contraseña (invalid_credentials en el campo password)', async () => {
    const fake = fakeWith();
    fake.accounts.set('dora@example.com', 'la buena contraseña');
    const token = defined(defined(fake.invitations.get('1'))[0]).token;
    expect(await bodyOf(call(fake, 'POST', '/invitations/lookup/', { token }))).toMatchObject({
      account_exists: true,
    });
    expect(
      await bodyOf(call(fake, 'POST', '/invitations/accept/', { token, password: 'mala' })),
    ).toEqual({
      detail: INVALID_CREDENTIALS_MESSAGE,
      code: 'invalid_credentials',
      field: 'password',
    });
    expect(
      call(fake, 'POST', '/invitations/accept/', { token, password: 'la buena contraseña' }).status,
    ).toBe(200);
  });

  it('rechaza campos desconocidos en las públicas', async () => {
    const fake = fakeWith();
    expect(await bodyOf(call(fake, 'POST', '/invitations/lookup/', { token: 'x', y: 1 }))).toEqual({
      y: [UNKNOWN_FIELD_MESSAGE],
    });
  });
});

describe('backend falso de usuarios: acceso al dashboard (D-186)', () => {
  it('el administrador concede y retira el acceso; la fila lo refleja', async () => {
    const fake = fakeWith();
    const body = await bodyOf(
      call(fake, 'PATCH', '/memberships/2/dashboard-access/', { can_view_dashboard: true }),
    );
    expect(body['can_view_dashboard']).toBe(true);
    expect(defined(defined(fake.members.get('1'))[1]).can_view_dashboard).toBe(true);
  });

  it('a un administrador: 400 admin_always_has_dashboard', async () => {
    const fake = fakeWith();
    const response = call(fake, 'PATCH', '/memberships/1/dashboard-access/', {
      can_view_dashboard: true,
    });
    expect(response.status).toBe(400);
    expect((await bodyOf(response))['code']).toBe('admin_always_has_dashboard');
  });

  it('un contador no puede: 403', () => {
    const fake = fakeWith('accountant');
    expect(
      call(fake, 'PATCH', '/memberships/2/dashboard-access/', { can_view_dashboard: true }).status,
    ).toBe(403);
  });

  it('al pasar a administrador o retirar el acceso a la empresa, vuelve a false', () => {
    const fake = fakeWith();
    const bea = defined(defined(fake.members.get('1'))[1]);
    bea.can_view_dashboard = true;
    call(fake, 'PATCH', '/memberships/2/', { role: 'admin' });
    expect(bea.can_view_dashboard).toBe(false);
  });
});

describe('los mensajes y reglas del falso siguen en el backend', () => {
  it.each([
    [NO_ROLE_MESSAGE, permissionsPy],
    [NO_ACCESS_MESSAGE, apiPy],
    [UNKNOWN_FIELD_MESSAGE, fieldsPy],
    [LAST_ADMIN_MESSAGE, membershipsPy],
    [ADMIN_ALWAYS_DASHBOARD_MESSAGE, dashboardAccessPy],
    [INVALID_INVITATION_MESSAGE, invitationsPy],
    [INVALID_CREDENTIALS_MESSAGE, invitationsPy],
    [ALREADY_MEMBER_MESSAGE, invitationsPy],
    ['Ya hay una invitación pendiente para ese email. ', invitationsPy],
    ['Puedes reenviarla.', invitationsPy],
    ['Revoca alguna o espera a que se acepten o caduquen.', invitationsPy],
  ])('«%s»', (message, source) => {
    expect(source).toContain(message);
  });

  it.each([
    ['last_admin', membershipsPy],
    ['admin_always_has_dashboard', dashboardAccessPy],
    ['already_member', invitationsPy],
    ['invitation_pending', invitationsPy],
    ['invitation_limit', invitationsPy],
    ['role_not_invitable', invitationsPy],
    ['invalid_language', invitationsPy],
    ['invalid_invitation', invitationsPy],
    ['invalid_credentials', invitationsPy],
    ['invitation_retry', invitationsPy],
    ['invalid_email', invitationsPy],
    ['invitation_send_limit', invitationsPy],
    ['invitation_resend_too_soon', invitationsPy],
    ['company_send_limit', invitationsPy],
  ])('código %s', (code, source) => {
    expect(source).toContain(`code="${code}"`);
  });

  it('caducidad de 72 horas, contraseña mínima de 12 y orden de las listas por email', () => {
    // Leer solo este archivo desde Node sin exponer la configuración al servidor de Vite.
    const settingsPy = readFileSync(
      new NodeURL('../../../backend/config/settings/base.py', import.meta.url),
      'utf8',
    );
    expect(settingsPy).toMatch(/INVITATION_TTL = timedelta\(hours=72\)/);
    expect(settingsPy).toMatch(/"min_length": 12/);
    expect(membershipsPy).toContain('order_by("user__email", "pk")');
    // D-195: actividad solo en la lista, con la hora del servidor en la página.
    expect(membershipsPy).toContain(
      'fields = (*MemberSerializer.Meta.fields, "last_seen_at", "has_open_session")',
    );
    expect(membershipsPy).toContain('response.data["server_time"]');
    expect(membershipsPy).toContain('serializer_class = MemberListSerializer');
    expect(invitationsPy).toContain('order_by("email", "pk")');
    expect(invitationsPy).toContain('class PublicCompanyView');
    expect(invitationsPy).toContain('authentication_classes: list = []');
    expect(membershipsPy).toContain('invitations.revoke_for_access_change(');
    expect(invitationsPy).toContain('reason = "creator_lost_admin"');
    expect(invitationsPy).toContain('reason = "invitee_access_removed"');
  });
});
