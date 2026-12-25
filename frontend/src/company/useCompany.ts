import type { CompanyMembership } from '../api/contract';
import { useCurrentUser } from '../auth/authContext';

/**
 * Empresa de la sesión y rol del usuario en ella. Es la de la dirección de la página
 * (D-111): fija mientras dure la sesión; no hay selector de empresa.
 */
export function useCompany(): CompanyMembership {
  return useCurrentUser().company;
}
