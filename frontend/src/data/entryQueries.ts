/**
 * Consultas y escrituras de asientos, diarios y de los informes «Libro diario» y
 * «Centralización». `companyId` es el de la empresa de la sesión (la de la dirección):
 * solo sirve para la clave de caché; la petición no lo envía.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReportPeriod } from '../api/contract';
import {
  createEntry,
  fetchCentralization,
  fetchEntries,
  fetchEntry,
  fetchGeneralJournal,
  fetchJournals,
  reverseEntry,
} from '../api/entries';
import type {
  EntryDetail,
  EntryInput,
  EntryListQuery,
  GeneralJournalQuery,
  ReverseInput,
} from '../api/entryContract';
import { useServices } from '../app/servicesContext';
import { apiConfig } from '../api/config';
import { clearPostedDraft } from '../entries/useEntryDraft';
import { todayIn } from '../format/today';
import { queryKeys } from './queryKeys';

export function useJournals(companyId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.journals(companyId),
    queryFn: ({ signal }) => fetchJournals(client, signal),
  });
}

/** Una página de la lista. Mientras llega la siguiente se ve la anterior. */
export function useEntries(companyId: string, query: EntryListQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.entryList(companyId, query),
    queryFn: ({ signal }) => fetchEntries(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useEntry(companyId: string, entryId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.entry(companyId, entryId),
    queryFn: ({ signal }) => fetchEntry(client, entryId, signal),
  });
}

export function useGeneralJournal(companyId: string, query: GeneralJournalQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.generalJournal(companyId, query),
    queryFn: ({ signal }) => fetchGeneralJournal(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useCentralization(companyId: string, period: ReportPeriod | null) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.centralization(companyId, period),
    queryFn: ({ signal }) => fetchCentralization(client, period, signal),
  });
}

/**
 * Tras contabilizar, cambian la lista de asientos, los informes y los mayores y saldos
 * por tercero de esa empresa: se vuelven a pedir. La marca de la sesión (época y
 * usuario) se captura al llamar a `mutate` (`onMutate`): si al terminar la sesión ha
 * terminado, es de otro usuario o de otra empresa, la caché ya no es de esa sesión y no
 * se toca.
 */
export interface PostingContext {
  session: string | null;
}

/**
 * Para las pantallas: ¿la escritura que termina (su `context`) es de la sesión actual
 * (misma empresa, época y usuario)? Si no, la pantalla no debe tocar el borrador.
 */
export function useIsCurrentSession(companyId: string) {
  const { client } = useServices();
  return (context: PostingContext | undefined) =>
    client.companyId() === companyId &&
    context !== undefined &&
    context.session !== null &&
    client.sessionMarker() === context.session;
}

function useAfterPosting(companyId: string) {
  const queryClient = useQueryClient();
  const { client } = useServices();
  const stillActive = useIsCurrentSession(companyId);
  return {
    capture: (): PostingContext => ({ session: client.sessionMarker() }),
    stillActive,
    remember: (entry: EntryDetail, context: PostingContext | undefined) => {
      if (!stillActive(context)) return;
      queryClient.setQueryData(queryKeys.entry(companyId, entry.id), entry);
    },
    invalidate: async (context: PostingContext | undefined) => {
      if (!stillActive(context)) return;
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.entries(companyId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.dashboard(companyId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.accounts(companyId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.journalReports(companyId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.parties(companyId) }),
      ]);
    },
  };
}

export function useCreateEntry(companyId: string) {
  const { client } = useServices();
  const queryClient = useQueryClient();
  const after = useAfterPosting(companyId);
  return useMutation({
    mutationKey: [...queryKeys.entries(companyId), 'create'],
    mutationFn: ({ input, idempotencyKey }: { input: EntryInput; idempotencyKey: string }) =>
      createEntry(client, input, idempotencyKey),
    onMutate: after.capture,
    onSuccess: (entry, { idempotencyKey }, context) => {
      if (!after.stillActive(context)) return;
      after.remember(entry, context);
      // El borrador se vacía aquí, no en la pantalla: también si ya se ha cerrado.
      clearPostedDraft(queryClient, companyId, idempotencyKey, todayIn(apiConfig.businessTimeZone));
    },
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useReverseEntry(companyId: string) {
  const { client } = useServices();
  const after = useAfterPosting(companyId);
  return useMutation({
    mutationKey: [...queryKeys.entries(companyId), 'reverse'],
    mutationFn: ({
      entryId,
      input,
      idempotencyKey,
    }: {
      entryId: string;
      input: ReverseInput;
      idempotencyKey: string;
    }) => reverseEntry(client, entryId, input, idempotencyKey),
    onMutate: after.capture,
    onSuccess: (entry, _variables, context) => after.remember(entry, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}
