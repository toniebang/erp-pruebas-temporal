/**
 * Consultas del dashboard de Inicio (función C). Sin refresco en bucle (docs/dashboard.md
 * §4.12). Las cifras (`useDashboard`) se consideran al día 90 s y NO se piden de nuevo al
 * volver a la pestaña (revisión de seguridad, M1: GET /api/dashboard/ es caro; el servidor
 * además lo guarda en caché); la actividad sigue como el resto.
 */

/** Tiempo en que las cifras del dashboard se consideran al día (1-2 min, M1). */
export const DASHBOARD_STALE_TIME_MS = 90_000;
import {
  useInfiniteQuery,
  useIsFetching,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { fetchActivity, fetchDashboard, setDashboardAccess } from '../api/dashboard';
import type { ActivityPage, DashboardWindow } from '../api/dashboardContract';
import { useServices } from '../app/servicesContext';
import type { CompanyMembership } from '../api/contract';
import { queryKeys } from './queryKeys';

export function useRefreshDashboard(companyId: string) {
  const client = useQueryClient();
  // La actividad comparte el prefijo. Solo se vuelven a pedir las consultas visibles.
  const filters = { queryKey: queryKeys.dashboard(companyId) };
  const refreshing = useIsFetching(filters) > 0;
  return {
    refreshing,
    refresh: () => client.invalidateQueries(filters, { cancelRefetch: false }),
  };
}

export function useDashboard(company: CompanyMembership, window: DashboardWindow = 'year') {
  const { client } = useServices();
  return useQuery({
    queryKey:
      window === 'year'
        ? queryKeys.dashboard(company.id)
        : [...queryKeys.dashboard(company.id), 'window', window],
    queryFn: ({ signal }) => fetchDashboard(client, company.currency, signal, window),
    staleTime: DASHBOARD_STALE_TIME_MS,
    refetchOnWindowFocus: false,
  });
}

/** Actividad reciente, por páginas de 20 con «Cargar más» (cursor `before`). */
export function useDashboardActivity(companyId: string, enabled: boolean) {
  const { client } = useServices();
  return useInfiniteQuery({
    queryKey: queryKeys.dashboardActivity(companyId),
    queryFn: ({ pageParam, signal }) => fetchActivity(client, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last: ActivityPage) => last.nextBefore,
    enabled,
  });
}

/**
 * Concede o retira el acceso al dashboard de una persona. Después (también si falla)
 * se vuelve a pedir la lista de usuarios. Con `mutationKey` de empresa: un 403 concilia
 * `/api/me/` (el administrador puede haber dejado de serlo).
 */
export function useSetDashboardAccess(companyId: string) {
  const { client } = useServices();
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: [...queryKeys.users(companyId), 'dashboard-access'],
    mutationFn: ({ memberId, canView }: { memberId: string; canView: boolean }) =>
      setDashboardAccess(client, memberId, canView),
    onSettled: async () => {
      if (client.companyId() !== companyId) return;
      await queryClient.invalidateQueries({ queryKey: queryKeys.users(companyId) });
    },
  });
}
