import { createContext, useContext } from 'react';
import type { CurrentUser } from '../api/contract';

export type LoginNotice =
  | 'sessionExpired'
  | 'loggedOutElsewhere'
  | 'loggedOut'
  | 'restoreFailed'
  | 'restoreError'
  | 'invalidSession';

export type AuthState =
  | { status: 'loading' }
  | { status: 'anonymous'; notice: LoginNotice | null }
  /**
   * Sesión abierta, pero `/api/me/` responde 403: el usuario no tiene acceso activo a la
   * empresa de esta dirección (membresía retirada o empresa desactivada). Solo se ofrece
   * cerrar sesión; no se reintenta.
   */
  | { status: 'noAccess' }
  | { status: 'authenticated'; user: CurrentUser };

export interface AuthContextValue {
  state: AuthState;
  /** Lanza ApiError (credenciales, límite de intentos, red…) para que la pantalla lo muestre. */
  /** Devuelve el desafío del segundo paso, o null si la sesión ya está abierta. */
  login: (email: string, password: string) => Promise<string | null>;
  /** Segundo paso del inicio de sesión (verificación en dos pasos). */
  verifyLogin: (challenge: string, code: string, remember: boolean) => Promise<void>;
  logout: () => Promise<void>;
  /**
   * Vuelve a pedir `/api/me/` y concilia la sesión (otro rol, o sin acceso: `noAccess`).
   * Para cuando una pantalla sabe que la membresía propia ha cambiado.
   */
  reconcile: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error('useAuth fuera de AuthProvider');
  return value;
}

/** Usuario de la sesión. Solo dentro de las rutas protegidas. */
export function useCurrentUser(): CurrentUser {
  const { state } = useAuth();
  if (state.status !== 'authenticated') throw new Error('useCurrentUser sin sesión');
  return state.user;
}
