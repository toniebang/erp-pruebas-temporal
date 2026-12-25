/**
 * Consultas y escrituras de la gestión de usuarios (solo administradores). `companyId`
 * es el de la empresa de la sesión: solo sirve para la clave de caché.
 *
 * La consulta y la aceptación públicas de una invitación NO pasan por aquí: llevan el
 * token del enlace y no deben quedar en la caché (ni como clave ni como variables de
 * una escritura). Ver `src/invitations/InvitationPage.tsx`.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { Role } from '../api/contract';
import {
  changeMemberRole,
  createInvitation,
  fetchInvitations,
  fetchMembers,
  removeMember,
  resetMemberTwoFactor,
  resendInvitation,
  revokeInvitation,
} from '../api/users';
import type { InvitationInput } from '../api/usersContract';
import { useServices } from '../app/servicesContext';
import { queryKeys } from './queryKeys';

export function useMembers(companyId: string, page: number, search = '') {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.memberList(companyId, page, search),
    queryFn: ({ signal }) => fetchMembers(client, page, signal, search),
    placeholderData: keepPreviousData,
  });
}

export function useInvitations(companyId: string, page: number) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.invitationList(companyId, page),
    queryFn: ({ signal }) => fetchInvitations(client, page, signal),
    placeholderData: keepPreviousData,
  });
}

/**
 * Tras escribir (también si falla: otro administrador puede haber cambiado algo), se
 * vuelve a pedir todo lo de usuarios. Si la sesión ya no es la de esa empresa, la caché
 * no se toca.
 */
function useInvalidateUsers(companyId: string) {
  const queryClient = useQueryClient();
  const { client } = useServices();
  return async () => {
    if (client.companyId() !== companyId) return;
    await queryClient.invalidateQueries({ queryKey: queryKeys.users(companyId) });
  };
}

// Las escrituras llevan `mutationKey` de empresa: un 403 (rol perdido) concilia `/api/me/`.

export function useChangeMemberRole(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidateUsers(companyId);
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'change-role'],
    mutationFn: ({ memberId, role }: { memberId: string; role: Role }) =>
      changeMemberRole(client, memberId, role),
    onSettled: invalidate,
  });
}

export function useRemoveMember(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidateUsers(companyId);
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'remove'],
    mutationFn: ({ memberId }: { memberId: string }) => removeMember(client, memberId),
    onSettled: invalidate,
  });
}

export function useResetMemberTwoFactor(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidateUsers(companyId);
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'reset-two-factor'],
    mutationFn: ({ memberId }: { memberId: string }) => resetMemberTwoFactor(client, memberId),
    onSettled: invalidate,
  });
}

export function useCreateInvitation(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidateUsers(companyId);
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'invite'],
    mutationFn: (input: InvitationInput) => createInvitation(client, input),
    onSettled: invalidate,
  });
}

export function useResendInvitation(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidateUsers(companyId);
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'resend'],
    mutationFn: ({ invitationId }: { invitationId: string }) =>
      resendInvitation(client, invitationId),
    onSettled: invalidate,
  });
}

export function useRevokeInvitation(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidateUsers(companyId);
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'revoke'],
    mutationFn: ({ invitationId }: { invitationId: string }) =>
      revokeInvitation(client, invitationId),
    onSettled: invalidate,
  });
}
