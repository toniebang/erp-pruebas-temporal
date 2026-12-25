import { isValidBaseDomain } from './subdomain';

/**
 * Dominio base de las empresas (`VITE_TENANT_BASE_DOMAIN`, el `TENANT_BASE_DOMAIN` del
 * backend). Por defecto `localhost` (desarrollo: `empresa-demo.localhost:5173`).
 * vite.config.ts lo valida al arrancar y al compilar; aquí se vuelve a comprobar.
 */
function readBaseDomain(): string {
  const value = import.meta.env.VITE_TENANT_BASE_DOMAIN ?? 'localhost';
  if (!isValidBaseDomain(value)) {
    throw new Error(`VITE_TENANT_BASE_DOMAIN no es un dominio válido: ${value}`);
  }
  return value;
}

export const TENANT_BASE_DOMAIN = readBaseDomain();
