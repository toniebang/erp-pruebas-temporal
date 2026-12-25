import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ApiClient } from '../api/client';
import { ContractError, type CurrentUser } from '../api/contract';
import { isApiError } from '../api/errors';
import { useServices } from '../app/servicesContext';
import { dropChangedMemberships, watchAccessLoss } from '../data/accessLoss';
import { AuthContext, type AuthContextValue, type AuthState } from './authContext';

/** Recupera la sesión con la cookie del refresh y carga el usuario. */
async function resolveSession(client: ApiClient): Promise<AuthState> {
  try {
    if (!(await client.restoreSession())) return { status: 'anonymous', notice: null };
    return await loadUser(client);
  } catch (error) {
    if (isApiError(error) && error.kind === 'sessionExpired') {
      // 403 del refresh (anti-CSRF u Origin): la sesión no se ha podido comprobar.
      return { status: 'anonymous', notice: error.status === 403 ? 'restoreError' : null };
    }
    if (isApiError(error) && error.kind === 'invalidSession') {
      return { status: 'anonymous', notice: 'invalidSession' };
    }
    const offline = isApiError(error) && error.kind === 'network';
    return { status: 'anonymous', notice: offline ? 'restoreFailed' : 'restoreError' };
  }
}

/**
 * Carga el usuario con la sesión ya abierta. Un 403 de `/api/me/` (sin acceso activo a la
 * empresa de esta dirección) no es un error que se reintente: es el estado `noAccess`.
 */
async function loadUser(client: ApiClient): Promise<AuthState> {
  try {
    return { status: 'authenticated', user: await client.getMe() };
  } catch (error) {
    if (isApiError(error) && error.kind === 'forbidden') return { status: 'noAccess' };
    throw error;
  }
}

/** Estado de la sesión: la recupera al cargar y reacciona a su fin. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const { client, queryClient } = useServices();
  const [state, setState] = useState<AuthState>({ status: 'loading' });
  const stateRef = useRef(state);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  // Cada vez que se concilia /api/me/ con la sesión abierta: si la membresía ha cambiado
  // (otro rol), sus datos en caché se borran antes de mostrar nada con el usuario nuevo.
  // Sin acceso a la empresa, no queda nada de ella en la caché.
  const commit = useCallback(
    (next: AuthState) => {
      const before = stateRef.current;
      if (before.status === 'authenticated' && next.status === 'authenticated') {
        dropChangedMemberships(queryClient, before.user, next.user);
      }
      if (next.status === 'noAccess') queryClient.clear();
      stateRef.current = next;
      setState(next);
    },
    [queryClient],
  );

  useEffect(() => {
    let cancelled = false;
    void resolveSession(client).then((next) => {
      if (!cancelled) commit(next);
    });
    return () => {
      cancelled = true;
    };
  }, [client, commit]);

  useEffect(
    () =>
      client.subscribe((event) => {
        if (event.type === 'ended') {
          queryClient.clear();
          commit({ status: 'anonymous', notice: event.reason });
        } else if (event.type === 'userChanged') {
          // Otra persona ha entrado con la misma cookie: nada de lo cargado vale.
          queryClient.clear();
          commit({ status: 'loading' });
          void resolveSession(client).then(commit);
        } else {
          // Se ha iniciado sesión en otra pestaña: se recupera aquí también.
          void resolveSession(client).then(commit);
        }
      }),
    [client, queryClient, commit],
  );

  // 403/404 en datos de la empresa: se vuelve a pedir /me/ (una petición a la vez) para
  // conciliar el rol. Si ha cambiado, se borran todos los datos de la empresa
  // (`commit`); si /me/ también da 403, el usuario ya no tiene acceso a la empresa
  // («No tienes acceso a esta empresa»); si nada cambia, se queda el error con
  // «Reintentar».
  const reconcileRef = useRef<() => void>(() => undefined);
  useEffect(() => {
    let inFlight = false;
    let pending = false;
    // Función (no comparación en línea): el estado cambia mientras se espera a /me/.
    const authenticated = () => stateRef.current.status === 'authenticated';
    const reload = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        while (pending) {
          pending = false;
          if (!authenticated()) return;
          let user: CurrentUser;
          try {
            user = await client.getMe();
          } catch (error) {
            if (isApiError(error) && error.kind === 'forbidden') {
              if (authenticated()) commit({ status: 'noAccess' });
            }
            // Sin conexión o sesión terminada (la gestiona el evento `ended`).
            return;
          }
          if (!authenticated()) return;
          commit({ status: 'authenticated', user });
        }
      } finally {
        inFlight = false;
        pending = false;
      }
    };
    const request = () => {
      pending = true;
      void reload();
    };
    reconcileRef.current = request;
    const stop = watchAccessLoss(queryClient, request);
    return () => {
      stop();
      reconcileRef.current = () => undefined;
    };
  }, [client, queryClient, commit]);

  // Conciliación pedida por una pantalla (p. ej. el administrador ha cambiado su propio
  // rol o se ha retirado el acceso): la misma que tras un 403/404.
  const reconcile = useCallback(() => reconcileRef.current(), []);

  /** Con la sesión recién abierta en el servidor: carga el usuario y entra. */
  const enter = useCallback(async () => {
    let next: AuthState;
    try {
      next = await loadUser(client);
    } catch (error) {
      // Sesión abierta en el servidor pero sin usuario utilizable (red, 5xx, 401…): no
      // se deja viva. Si /me/ era de otra empresa o no cumplía el contrato, getMe ya la
      // cerró en el servidor.
      const closed =
        error instanceof ContractError || (isApiError(error) && error.kind === 'invalidSession');
      if (!closed) await client.logout({ reason: 'restoreError' });
      throw error;
    }
    commit(next);
  }, [client, commit]);

  const login = useCallback(
    async (email: string, password: string) => {
      const challenge = await client.login(email, password);
      if (challenge === null) await enter();
      return challenge;
    },
    [client, enter],
  );

  const verifyLogin = useCallback(
    async (challenge: string, code: string, remember: boolean) => {
      await client.verifyLogin(challenge, code, remember);
      await enter();
    },
    [client, enter],
  );

  const logout = useCallback(async () => {
    // Antes de esperar a la red: ningún dato queda a la vista mientras tanto.
    queryClient.clear();
    try {
      await client.logout();
    } finally {
      queryClient.clear();
      commit({ status: 'anonymous', notice: 'loggedOut' });
    }
  }, [client, queryClient, commit]);

  const value = useMemo<AuthContextValue>(
    () => ({ state, login, verifyLogin, logout, reconcile }),
    [state, login, verifyLogin, logout, reconcile],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
