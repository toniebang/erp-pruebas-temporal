/**
 * Llamadas de la gestión de usuarios (D-152): accesos de la empresa e invitaciones.
 *
 * La empresa es la del Host de la página (D-111): ninguna función la recibe. La consulta
 * y la aceptación de una invitación son públicas (sin sesión) y llevan el token del
 * enlace solo en el cuerpo de la petición: nunca en la URL ni en una clave de caché.
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import type { CountedPage, Role } from './contract';
import {
  type AcceptedInvitation,
  type AcceptInvitationInput,
  type Invitation,
  invitationAcceptBody,
  invitationCreateBody,
  type InvitationDetails,
  type InvitationInput,
  invitationLookupBody,
  type Member,
  type MemberPage,
  memberRoleBody,
  parseAcceptedInvitation,
  parseInvitation,
  parseInvitationDetails,
  parseInvitationPage,
  parseMember,
  parseMemberPage,
} from './usersContract';

function options(signal?: AbortSignal) {
  return signal ? { signal } : {};
}

/** Id de la base: entero positivo sin ceros a la izquierda (nunca se envía otra cosa). */
function requireId(id: string): string {
  if (!/^[1-9]\d*$/.test(id)) throw new Error('Id no válido');
  return encodeURIComponent(id);
}

const memberPath = (id: string) => `${apiConfig.endpoints.memberships}${requireId(id)}/`;
const invitationPath = (id: string) => `${apiConfig.endpoints.invitations}${requireId(id)}/`;

function pageParams(page: number): string {
  return new URLSearchParams({ page: String(page) }).toString();
}

export async function fetchMembers(
  client: ApiClient,
  page: number,
  signal?: AbortSignal,
  search = '',
): Promise<MemberPage> {
  const params = new URLSearchParams({ page: String(page) });
  if (search) params.set('search', search);
  const path = `${apiConfig.endpoints.memberships}?${params.toString()}`;
  return parseMemberPage(await client.request(path, options(signal)));
}

export async function changeMemberRole(
  client: ApiClient,
  memberId: string,
  role: Role,
): Promise<Member> {
  const body = await client.request(memberPath(memberId), {
    method: 'PATCH',
    body: memberRoleBody(role),
  });
  return parseMember(body);
}

/** Retira el acceso a la empresa (la cuenta y su historial se conservan). */
export async function removeMember(client: ApiClient, memberId: string): Promise<void> {
  await client.request(memberPath(memberId), { method: 'DELETE' });
}

/** Móvil perdido: borra la verificación en dos pasos de otra persona y cierra sus sesiones. */
export async function resetMemberTwoFactor(client: ApiClient, memberId: string): Promise<void> {
  await client.request(`${memberPath(memberId)}reset-two-factor/`, { method: 'POST', body: {} });
}

export async function fetchInvitations(
  client: ApiClient,
  page: number,
  signal?: AbortSignal,
): Promise<CountedPage<Invitation>> {
  const path = `${apiConfig.endpoints.invitations}?${pageParams(page)}`;
  return parseInvitationPage(await client.request(path, options(signal)));
}

export async function createInvitation(
  client: ApiClient,
  input: InvitationInput,
): Promise<Invitation> {
  const body = await client.request(apiConfig.endpoints.invitations, {
    method: 'POST',
    body: invitationCreateBody(input),
  });
  return parseInvitation(body);
}

/** Nuevo correo con un enlace nuevo: el anterior deja de valer. */
export async function resendInvitation(
  client: ApiClient,
  invitationId: string,
): Promise<Invitation> {
  const body = await client.request(`${invitationPath(invitationId)}resend/`, {
    method: 'POST',
    body: {},
  });
  return parseInvitation(body);
}

/** Cancela la invitación: su enlace deja de valer. */
export async function revokeInvitation(client: ApiClient, invitationId: string): Promise<void> {
  await client.request(invitationPath(invitationId), { method: 'DELETE' });
}

/** Pública: datos de la invitación del enlace (empresa, email, rol, si ya hay cuenta). */
export async function lookupInvitation(
  client: ApiClient,
  token: string,
): Promise<InvitationDetails> {
  const body = await client.publicPost(
    apiConfig.endpoints.invitationLookup,
    invitationLookupBody(token),
  );
  return parseInvitationDetails(body);
}

/** Pública: acepta la invitación. No inicia sesión: después se entra por el login. */
export async function acceptInvitation(
  client: ApiClient,
  input: AcceptInvitationInput,
): Promise<AcceptedInvitation> {
  const body = await client.publicPost(
    apiConfig.endpoints.invitationAccept,
    invitationAcceptBody(input),
  );
  return parseAcceptedInvitation(body);
}
