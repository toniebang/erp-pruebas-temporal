/**
 * Llamadas del dashboard de Inicio (función C). La empresa es la del Host (D-111).
 */
import type { ApiClient } from './client';
import { apiConfig } from './config';
import {
  type ActivityPage,
  activityParams,
  type Dashboard,
  type DashboardWindow,
  parseActivityPage,
  parseDashboard,
} from './dashboardContract';
import { dashboardAccessBody, type Member, parseMember } from './usersContract';

/** Cifras del ejercicio en curso. 403 si el usuario no tiene acceso al dashboard. */
export async function fetchDashboard(
  client: ApiClient,
  currency: string,
  signal?: AbortSignal,
  window: DashboardWindow = 'year',
): Promise<Dashboard> {
  const body = await client.request(
    apiConfig.endpoints.dashboard + (window === 'year' ? '' : '?window=' + window),
    signal ? { signal } : {},
  );
  return parseDashboard(body, currency, window);
}

/** Una página de la actividad reciente (solo administradores). */
export async function fetchActivity(
  client: ApiClient,
  before: string | null,
  signal?: AbortSignal,
): Promise<ActivityPage> {
  const body = await client.request(
    apiConfig.endpoints.dashboardActivity + activityParams(before),
    signal ? { signal } : {},
  );
  return parseActivityPage(body);
}

/** Concede o retira el acceso al dashboard (solo administradores; nunca a otro admin). */
export async function setDashboardAccess(
  client: ApiClient,
  memberId: string,
  canViewDashboard: boolean,
): Promise<Member> {
  if (!/^[1-9]\d*$/.test(memberId)) throw new Error('Id no válido');
  const body = await client.request(
    `${apiConfig.endpoints.memberships}${encodeURIComponent(memberId)}/dashboard-access/`,
    { method: 'PATCH', body: dashboardAccessBody(canViewDashboard) },
  );
  return parseMember(body);
}
