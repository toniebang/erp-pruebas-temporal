/**
 * Consultas y escrituras de facturas de venta. `companyId` solo sirve para la clave de
 * caché (la empresa la da el Host). Como en compras, la marca de la sesión se captura al
 * llamar a `mutate`: si al terminar la sesión ya no es la misma, la caché no se toca.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type {
  SalesInvoiceInput,
  SalesInvoiceListQuery,
  SalesInvoiceWriteResult,
} from '../api/salesInvoiceContract';
import {
  createSalesInvoice,
  deleteSalesInvoice,
  editSalesInvoice,
  fetchInvoicingSettings,
  fetchSalesInvoice,
  fetchSalesInvoices,
  issueSalesInvoice,
} from '../api/salesInvoices';
import { useServices } from '../app/servicesContext';
import { type PostingContext, useIsCurrentSession } from './entryQueries';
import { queryKeys } from './queryKeys';
import { forgetDocument } from './recentDocuments';

export function useSalesInvoices(companyId: string, query: SalesInvoiceListQuery) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.salesInvoiceList(companyId, query),
    queryFn: ({ signal }) => fetchSalesInvoices(client, query, signal),
    placeholderData: keepPreviousData,
  });
}

export function useSalesInvoice(companyId: string, invoiceId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.salesInvoice(companyId, invoiceId),
    queryFn: ({ signal }) => fetchSalesInvoice(client, invoiceId, signal),
  });
}

/**
 * La factura leída de nuevo del servidor (para confirmar la emisión): clave propia y sin
 * caché, así un fallo no toca la consulta del detalle y nunca se usa un dato antiguo.
 */
export function useFreshSalesInvoice(companyId: string, invoiceId: string) {
  const { client } = useServices();
  return useQuery({
    queryKey: [...queryKeys.salesInvoice(companyId, invoiceId), 'fresh'],
    queryFn: ({ signal }) => fetchSalesInvoice(client, invoiceId, signal),
    gcTime: 0,
    staleTime: 0,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}

/** Configuración de facturación (solo lectura; `enabled` para no pedirla sin uso). */
export function useInvoicingSettings(companyId: string, enabled = true) {
  const { client } = useServices();
  return useQuery({
    queryKey: queryKeys.invoicingSettings(companyId),
    queryFn: ({ signal }) => fetchInvoicingSettings(client, signal),
    enabled,
  });
}

/**
 * Vuelve a pedir una factura de venta (el detalle y la copia recién leída de los diálogos)
 * tras un 409 `version_conflict`. Resuelve cuando han terminado las consultas activas.
 */
export function useReloadSalesInvoice(companyId: string) {
  const queryClient = useQueryClient();
  return (invoiceId: string) =>
    queryClient.invalidateQueries({ queryKey: queryKeys.salesInvoice(companyId, invoiceId) });
}

function useAfterWrite(companyId: string, { posted }: { posted: boolean }) {
  const queryClient = useQueryClient();
  const { client } = useServices();
  const stillActive = useIsCurrentSession(companyId);
  return {
    capture: (): PostingContext => ({ session: client.sessionMarker() }),
    stillActive,
    remember: (result: SalesInvoiceWriteResult, context: PostingContext | undefined) => {
      if (!stillActive(context)) return;
      queryClient.setQueryData(
        queryKeys.salesInvoice(companyId, result.invoice.id),
        result.invoice,
      );
    },
    invalidate: async (context: PostingContext | undefined) => {
      if (!stillActive(context)) return;
      // Los borradores cuentan en las tareas de cierre.
      const keys: (readonly unknown[])[] = [
        queryKeys.sales(companyId),
        queryKeys.dashboard(companyId),
        queryKeys.closing(companyId),
      ];
      // Emitir contabiliza un asiento: cambian asientos, informes y saldos por tercero.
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

export function useCreateSalesInvoice(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId, { posted: false });
  return useMutation({
    mutationKey: [...queryKeys.sales(companyId), 'create'],
    mutationFn: ({ input, idempotencyKey }: { input: SalesInvoiceInput; idempotencyKey: string }) =>
      createSalesInvoice(client, input, idempotencyKey),
    onMutate: after.capture,
    onSuccess: (result, _variables, context) => after.remember(result, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useEditSalesInvoice(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId, { posted: false });
  return useMutation({
    mutationKey: [...queryKeys.sales(companyId), 'edit'],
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
    }) => editSalesInvoice(client, invoiceId, expectedVersion, changes, editToken),
    onMutate: after.capture,
    onSuccess: (result, _variables, context) => after.remember(result, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useIssueSalesInvoice(companyId: string) {
  const { client } = useServices();
  const after = useAfterWrite(companyId, { posted: true });
  return useMutation({
    mutationKey: [...queryKeys.sales(companyId), 'issue'],
    mutationFn: ({
      invoiceId,
      idempotencyKey,
      expectedVersion,
      confirmedIssueDate,
    }: {
      invoiceId: string;
      idempotencyKey: string;
      expectedVersion: number;
      confirmedIssueDate?: string | undefined;
    }) => issueSalesInvoice(client, invoiceId, idempotencyKey, expectedVersion, confirmedIssueDate),
    onMutate: after.capture,
    onSuccess: (result, _variables, context) => after.remember(result, context),
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}

export function useDeleteSalesInvoice(companyId: string) {
  const { client } = useServices();
  const queryClient = useQueryClient();
  const after = useAfterWrite(companyId, { posted: false });
  return useMutation({
    mutationKey: [...queryKeys.sales(companyId), 'delete'],
    mutationFn: ({ invoiceId, expectedVersion }: { invoiceId: string; expectedVersion: number }) =>
      deleteSalesInvoice(client, invoiceId, expectedVersion),
    onMutate: after.capture,
    onSuccess: (_data, { invoiceId }, context) => {
      if (!after.stillActive(context)) return;
      queryClient.removeQueries({ queryKey: queryKeys.salesInvoice(companyId, invoiceId) });
      forgetDocument(queryClient, companyId, 'sales', invoiceId);
    },
    onSettled: (_data, _error, _variables, context) => after.invalidate(context),
  });
}
