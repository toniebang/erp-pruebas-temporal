/**
 * Consultas y escrituras de contabilidad. `companyId` es el de la empresa de la sesión
 * (la de la dirección): solo sirve para la clave de caché; la petición no lo envía.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  type AccountAction,
  completeChartTemplate,
  createAccount,
  createFiscalYear,
  fetchAccounts,
  fetchChartCompletion,
  fetchFiscalYears,
  loadChartTemplate,
  renameAccount,
  runAccountAction,
} from '../api/accounting';
import type { AccountCreateInput, FiscalYearCreateInput } from '../api/contract';
import { useServices } from '../app/servicesContext';
import { queryKeys } from './queryKeys';

export function useAccounts(companyId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.accounts(companyId),
    queryFn: ({ signal }) => fetchAccounts(client, signal),
  });
}

export function useFiscalYears(companyId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.fiscalYears(companyId),
    queryFn: ({ signal }) => fetchFiscalYears(client, signal),
  });
}

/** Tras escribir, la lista de esa empresa se vuelve a pedir (también si falló a medias). */
function useInvalidate(key: ReturnType<typeof queryKeys.accounts | typeof queryKeys.fiscalYears>) {
  const queryClient = useQueryClient();
  return async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: key }),
      queryClient.invalidateQueries({ queryKey: queryKeys.journalReports(key[1]) }),
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard(key[1]) }),
      queryClient.invalidateQueries({ queryKey: queryKeys.notices(key[1]) }),
    ]);
  };
}

export function useCreateAccount(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidate(queryKeys.accounts(companyId));
  return useMutation({
    mutationFn: (input: AccountCreateInput) => createAccount(client, input),
    onSettled: invalidate,
  });
}

export interface AccountChange {
  accountId: string;
  /** Nombre nuevo (si cambia). */
  name?: string | undefined;
  /** Acciones de indicadores, en orden. */
  actions?: readonly AccountAction[];
}

/**
 * Edita una cuenta: nombre y después cada indicador, una petición por cambio (el
 * backend no tiene una edición conjunta). Se detiene en el primer error; lo que ya se
 * guardó queda guardado y la lista se recarga.
 */
export function useEditAccount(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidate(queryKeys.accounts(companyId));
  return useMutation({
    mutationFn: async (change: AccountChange) => {
      let done = 0;
      try {
        if (change.name !== undefined) {
          await renameAccount(client, change.accountId, change.name);
          done += 1;
        }
        for (const action of change.actions ?? []) {
          await runAccountAction(client, change.accountId, action);
          done += 1;
        }
      } catch (error) {
        throw new PartialChangeError(error, done);
      }
      return done;
    },
    onSettled: invalidate,
  });
}

/** Error de una edición en varios pasos: `done` dice cuántos se guardaron antes. */
export class PartialChangeError extends Error {
  readonly original: unknown;
  readonly done: number;
  constructor(original: unknown, done: number) {
    super('partial change');
    this.name = 'PartialChangeError';
    this.original = original;
    this.done = done;
  }
}

export function useSetAccountActive(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidate(queryKeys.accounts(companyId));
  return useMutation({
    mutationFn: ({ accountId, active }: { accountId: string; active: boolean }) =>
      runAccountAction(client, accountId, active ? 'activate' : 'deactivate'),
    onSettled: invalidate,
  });
}

export function useLoadChartTemplate(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidate(queryKeys.accounts(companyId));
  return useMutation({
    mutationFn: (language: string) => loadChartTemplate(client, language),
    onSettled: invalidate,
  });
}

/** Cuentas oficiales que faltan en el plan. `enabled`: solo el administrador puede pedirlo. */
export function useChartCompletion(companyId: string, language: string, enabled: boolean) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.chartCompletion(companyId, language),
    queryFn: ({ signal }) => fetchChartCompletion(client, language, signal),
    enabled,
  });
}

export function useCompleteChartTemplate(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidate(queryKeys.accounts(companyId));
  return useMutation({
    mutationFn: (language: string) => completeChartTemplate(client, language),
    onSettled: invalidate,
  });
}

export function useCreateFiscalYear(companyId: string) {
  const { client } = useServices();
  const invalidate = useInvalidate(queryKeys.fiscalYears(companyId));
  return useMutation({
    mutationFn: (input: FiscalYearCreateInput) => createFiscalYear(client, input),
    onSettled: invalidate,
  });
}
