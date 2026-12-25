/**
 * Consultas y escrituras de terceros. `companyId` es el de la empresa de la sesión (la de
 * la dirección): solo sirve para la clave de caché; la petición no lo envía.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { Party, PartyInput, PartyListQuery, ReportPeriod } from '../api/contract';
import {
  createParty,
  editParty,
  fetchParties,
  fetchParty,
  fetchPartyLedger,
  findPartyBalance,
  type PartyLedgerQuery,
  setPartyActive,
} from '../api/parties';
import { useServices } from '../app/servicesContext';
import { queryKeys } from './queryKeys';

/** Una página de la lista. Mientras llega la siguiente búsqueda se ve la anterior. */
export function useParties(companyId: string, query: PartyListQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.partyList(companyId, query),
    queryFn: ({ signal }) => fetchParties(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useParty(companyId: string, partyId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.party(companyId, partyId),
    queryFn: ({ signal }) => fetchParty(client, partyId, signal),
  });
}

export function usePartyLedger(companyId: string, partyId: string, query: PartyLedgerQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.partyLedger(companyId, partyId, query),
    queryFn: ({ signal }) => fetchPartyLedger(client, partyId, query, signal),
    placeholderData: keepPreviousData,
  });
}

/** Tiempo que el saldo localizado se da por bueno sin volver a recorrer el informe. */
export const PARTY_BALANCE_STALE_MS = 5 * 60_000;

export function usePartyBalance(
  companyId: string,
  party: Pick<Party, 'id' | 'isCustomer' | 'isSupplier'>,
  period: ReportPeriod,
) {
  const { client } = useServices();
  const flags = { isCustomer: party.isCustomer, isSupplier: party.isSupplier };
  return useQuery({
    queryKey: queryKeys.partyBalance(companyId, party.id, period, flags),
    queryFn: ({ signal }) => findPartyBalance(client, { id: party.id, ...flags }, period, signal),
    // Cada intento recorre varias páginas de un informe pesado: no se repite solo (el
    // usuario ve el error y pulsa «Reintentar»), ni al volver a la ventana, y el
    // resultado vale unos minutos.
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: PARTY_BALANCE_STALE_MS,
  });
}

/**
 * Tras escribir, todo lo de terceros de esa empresa se vuelve a pedir. Si mientras
 * tanto la sesión ha terminado (o es otra), la caché ya no es de esa sesión: no se toca
 * (no se guarda nada de ella ni se pide nada en su nombre).
 */
function useAfterWrite(companyId: string) {
  const queryClient = useQueryClient();
  const { client } = useServices();
  const stillActive = () => client.companyId() === companyId;
  return {
    remember: (party: Party) => {
      if (!stillActive()) return;
      queryClient.setQueryData(queryKeys.party(companyId, party.id), party);
    },
    invalidate: async () => {
      if (!stillActive()) return;
      await queryClient.invalidateQueries({ queryKey: queryKeys.parties(companyId) });
    },
  };
}

export function useCreateParty(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId);
  return useMutation({
    mutationKey: [...queryKeys.parties(companyId), 'create'],
    mutationFn: ({ input, idempotencyKey }: { input: PartyInput; idempotencyKey: string }) =>
      createParty(client, input, idempotencyKey),
    onSuccess: after.remember,
    onSettled: after.invalidate,
  });
}

export function useEditParty(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId);
  return useMutation({
    mutationKey: [...queryKeys.parties(companyId), 'edit'],
    mutationFn: ({ partyId, changes }: { partyId: string; changes: Record<string, unknown> }) =>
      editParty(client, partyId, changes),
    onSuccess: after.remember,
    onSettled: after.invalidate,
  });
}

export function useSetPartyActive(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId);
  return useMutation({
    mutationKey: [...queryKeys.parties(companyId), 'set-active'],
    mutationFn: ({ partyId, active }: { partyId: string; active: boolean }) =>
      setPartyActive(client, partyId, active),
    onSuccess: after.remember,
    onSettled: after.invalidate,
  });
}
