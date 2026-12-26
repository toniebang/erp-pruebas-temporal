/**
 * Pérdida de acceso a la empresa con la aplicación abierta (membresía retirada, empresa
 * desactivada, rol cambiado). El backend responde 403 a toda consulta de esa empresa
 * (404 si deja de existir lo consultado). Los datos que ya estaban en caché no deben
 * seguir a la vista: se quitan los que nadie está mostrando y la pantalla
 * (QueryBoundary) oculta los del error en curso; después hay que volver a pedir
 * `/api/me/` para conciliar el rol (o, con un 403 también en `/me/`, mostrar «No tienes
 * acceso a esta empresa»).
 */
import type { QueryClient } from '@tanstack/react-query';
import type { CurrentUser } from '../api/contract';
import { type ApiErrorKind, isApiError } from '../api/errors';
import { COMPANY_SCOPE, queryKeys } from './queryKeys';

const ACCESS_LOST: ReadonlySet<ApiErrorKind> = new Set(['forbidden', 'notFound']);

export function isAccessLossError(error: unknown): boolean {
  return isApiError(error) && ACCESS_LOST.has(error.kind);
}

function companyOf(queryKey: readonly unknown[]): string | null {
  const [scope, companyId] = queryKey;
  return (scope === COMPANY_SCOPE || scope === 'payroll') && typeof companyId === 'string'
    ? companyId
    : null;
}

/**
 * Escucha los errores de las consultas de empresa. Ante 403/404 borra de la caché los
 * datos de esa empresa que no estén a la vista y llama a `onAccessLost(empresa)`.
 * Devuelve la función que deja de escuchar.
 */
export function watchAccessLoss(
  queryClient: QueryClient,
  onAccessLost: (companyId: string) => void,
): () => void {
  const offQueries = queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== 'updated' || event.action.type !== 'error') return;
    const queryKey = event.query.queryKey as readonly unknown[];
    const companyId = companyOf(queryKey);
    const error: unknown = event.action.error;
    if (companyId === null || !isAccessLossError(error)) return;
    // Una consulta de fondo (`meta.background`) no dice nada de la pantalla: su error no puede
    // borrar los borradores sin guardar. Con un 403 se pregunta a /me/, que es quien decide.
    if (event.query.meta?.['background'] === true) {
      if (isApiError(error) && error.kind === 'forbidden') onAccessLost(companyId);
      return;
    }
    // Las consultas a la vista se quedan (con el error, sin mostrar sus datos): quitarlas
    // haría que se volvieran a pedir en bucle mientras dure el 403.
    queryClient.removeQueries({
      queryKey: queryKeys.company(companyId),
      predicate: (query) => query.getObserversCount() === 0,
    });
    onAccessLost(companyId);
  });
  // Un 403 al escribir (p. ej. un administrador al que han bajado a lector intenta editar)
  // también obliga a conciliar /me/: si el rol ha cambiado, `dropChangedMemberships`
  // borra lo cargado con el rol anterior. Solo las escrituras con `mutationKey` de
  // empresa (`queryKeys.company(id)` + …) se tienen en cuenta.
  const offMutations = queryClient.getMutationCache().subscribe((event) => {
    if (event.type !== 'updated' || event.action.type !== 'error') return;
    const mutationKey = event.mutation.options.mutationKey;
    const companyId = mutationKey ? companyOf(mutationKey) : null;
    const error: unknown = event.action.error;
    if (companyId === null || !isApiError(error) || error.kind !== 'forbidden') return;
    onAccessLost(companyId);
  });
  return () => {
    offQueries();
    offMutations();
  };
}

/**
 * Empresas cuya membresía es distinta entre `before` y `after`: otro rol, u otra empresa
 * (no debería pasar en la misma dirección; si pasa, nada de la anterior vale).
 */
export function changedMemberships(before: CurrentUser, after: CurrentUser): string[] {
  const a = before.company;
  const b = after.company;
  if (a.id !== b.id) return [a.id, b.id];
  return a.role === b.role ? [] : [a.id];
}

/**
 * Tras conciliar `/api/me/`: borra de la caché todos los datos de la empresa si la
 * membresía ha cambiado (otro rol). Lo cargado con el rol anterior no vale: un
 * administrador que pasa a lector no debe seguir viendo, p. ej., el contacto de un
 * tercero ni «Creado por». Lo que esté a la vista se vuelve a pedir con el rol nuevo.
 */
export function dropChangedMemberships(
  queryClient: QueryClient,
  before: CurrentUser,
  after: CurrentUser,
): void {
  if (
    changedMemberships(before, after).length ||
    before.canManagePayroll !== after.canManagePayroll
  ) {
    const queryKey = ['payroll', before.company.id];
    void queryClient.cancelQueries({ queryKey });
    queryClient.removeQueries({ queryKey });
  }
  const keys = changedMemberships(before, after).map(queryKeys.company);
  // Un permiso de Inicio puede cambiar sin cambiar de rol. Conservar los borradores.
  const dashboardChanged = (before.canViewDashboard === true) !== (after.canViewDashboard === true);
  const targets =
    keys.length === 0 && dashboardChanged ? [queryKeys.dashboard(after.company.id)] : keys;
  for (const queryKey of targets) {
    void queryClient.cancelQueries({ queryKey });
    queryClient.removeQueries({ queryKey });
  }
}
