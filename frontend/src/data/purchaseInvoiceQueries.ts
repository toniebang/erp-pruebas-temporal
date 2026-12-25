/**
 * Consultas y escrituras de facturas de compra. `companyId` solo sirve para la clave de
 * caché (la empresa la da el Host). Como en asientos, la marca de la sesión se captura al
 * llamar a `mutate`: si al terminar la sesión ya no es la misma, la caché no se toca.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  PurchaseInvoiceInput,
  PurchaseInvoiceListQuery,
  PurchaseInvoiceWriteResult,
  ReceivedInvoicesQuery,
} from '../api/purchaseInvoiceContract';
import {
  createPurchaseInvoice,
  deletePurchaseInvoice,
  editPurchaseInvoice,
  fetchPurchaseInvoice,
  fetchPurchaseInvoices,
  fetchPurchasingSettings,
  fetchReceivedInvoices,
  registerPurchaseInvoice,
} from '../api/purchaseInvoices';
import { useServices } from '../app/servicesContext';
import { type PostingContext, useIsCurrentSession } from './entryQueries';
import { queryKeys } from './queryKeys';
import { forgetDocument } from './recentDocuments';

export function usePurchaseInvoices(companyId: string, query: PurchaseInvoiceListQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.purchaseInvoiceList(companyId, query),
    queryFn: ({ signal }) => fetchPurchaseInvoices(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function usePurchaseInvoice(companyId: string, invoiceId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.purchaseInvoice(companyId, invoiceId),
    queryFn: ({ signal }) => fetchPurchaseInvoice(client, invoiceId, signal),
  });
}

/**
 * La factura leída de nuevo del servidor (para confirmar el registro): clave propia y sin
 * caché, así un fallo no toca la consulta del detalle y nunca se usa un dato antiguo.
 */
export function useFreshPurchaseInvoice(companyId: string, invoiceId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: [...queryKeys.purchaseInvoice(companyId, invoiceId), 'fresh'],
    queryFn: ({ signal }) => fetchPurchaseInvoice(client, invoiceId, signal),
    gcTime: 0,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}

export function usePurchasingSettings(companyId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.purchasingSettings(companyId),
    queryFn: ({ signal }) => fetchPurchasingSettings(client, signal),
  });
}

export function useReceivedInvoices(companyId: string, query: ReceivedInvoicesQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.receivedInvoices(companyId, query),
    queryFn: ({ signal }) => fetchReceivedInvoices(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

/**
 * Vuelve a pedir una factura de compra (el detalle y la copia recién leída de los diálogos)
 * tras un 409 `version_conflict`. Resuelve cuando han terminado las consultas activas.
 */
export function useReloadPurchaseInvoice(companyId: string) {
  const queryClient = useQueryClient();
  return (invoiceId: string) =>
    queryClient.invalidateQueries({ queryKey: queryKeys.purchaseInvoice(companyId, invoiceId) });
}

function useAfterWrite(companyId: string, { posted }: { posted: boolean }) {
  const queryClient = useQueryClient();
  const { client } = useServices();
  const stillActive = useIsCurrentSession(companyId);
  return {
    capture: (): PostingContext => ({ session: client.sessionMarker() }),
    stillActive,
    remember: (result: PurchaseInvoiceWriteResult, context: PostingContext | undefined) => {
      if (!stillActive(context)) return;
      queryClient.setQueryData(
        queryKeys.purchaseInvoice(companyId, result.invoice.id),
        result.invoice,
      );
    },
    invalidate: async (context: PostingContext | undefined) => {
      if (!stillActive(context)) return;
      const keys: (readonly unknown[])[] = [
        queryKeys.purchases(companyId),
        queryKeys.dashboard(companyId),
      ];
      if (!posted) keys.push(queryKeys.closing(companyId));
      // Registrar contabiliza un asiento: cambian asientos, informes y saldos por tercero.
      if (posted) {
        keys.push(
          queryKeys.entries(companyId),
          queryKeys.accounts(companyId),
          queryKeys.journalReports(companyId),
          queryKeys.parties(companyId),
        );
      }
      await Promise.all(keys.map((queryKey) => queryClient.invalidateQueries({ queryKey })));
    },
  };
}

export function useCreatePurchaseInvoice(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId, { posted: false });
  return useMutation({
    mutationKey: [...queryKeys.purchases(companyId), 'create'],
    mutationFn: ({
      input,
      idempotencyKey,
    }: {
      input: PurchaseInvoiceInput;
      idempotencyKey: string;
    }) => createPurchaseInvoice(client, input, idempotencyKey),
    onMutate: after.capture,
    onSuccess: (result, _variables, context) => after.remember(result, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useEditPurchaseInvoice(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId, { posted: false });
  return useMutation({
    mutationKey: [...queryKeys.purchases(companyId), 'edit'],
    mutationFn: ({
      invoiceId,
      expectedVersion,
      changes,
      editToken,
    }: {
      invoiceId: string;
      expectedVersion: number;
      changes: Record<string, unknown>;
      editToken?: string;
    }) => editPurchaseInvoice(client, invoiceId, expectedVersion, changes, editToken),
    onMutate: after.capture,
    onSuccess: (result, _variables, context) => after.remember(result, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useRegisterPurchaseInvoice(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId, { posted: true });
  return useMutation({
    mutationKey: [...queryKeys.purchases(companyId), 'register'],
    mutationFn: ({
      invoiceId,
      idempotencyKey,
      expectedVersion,
      expectedTotal,
      confirmedPostingDate,
    }: {
      invoiceId: string;
      idempotencyKey: string;
      expectedVersion: number;
      expectedTotal: string;
      confirmedPostingDate?: string | undefined;
    }) =>
      registerPurchaseInvoice(
        client,
        invoiceId,
        idempotencyKey,
        expectedVersion,
        expectedTotal,
        confirmedPostingDate,
      ),
    onMutate: after.capture,
    onSuccess: (result, _variables, context) => after.remember(result, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useDeletePurchaseInvoice(companyId: string) {
  const { client } = useServices();
  const queryClient = useQueryClient();
  const after = useAfterWrite(companyId, { posted: false });
  return useMutation({
    mutationKey: [...queryKeys.purchases(companyId), 'delete'],
    mutationFn: ({ invoiceId, expectedVersion }: { invoiceId: string; expectedVersion: number }) =>
      deletePurchaseInvoice(client, invoiceId, expectedVersion),
    onMutate: after.capture,
    onSuccess: (_data, { invoiceId }, context) => {
      if (!after.stillActive(context)) return;
      queryClient.removeQueries({ queryKey: queryKeys.purchaseInvoice(companyId, invoiceId) });
      forgetDocument(queryClient, companyId, 'purchases', invoiceId);
    },
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}
