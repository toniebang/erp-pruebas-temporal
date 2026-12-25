import type { QueryClient } from '@tanstack/react-query';
import { createContext, useContext } from 'react';
import { ApiClient } from '../api/client';
import { bindQueryClient, createQueryClient } from '../data/queryClient';
import { tenantFromHostname } from '../tenant/subdomain';

export interface Services {
  client: ApiClient;
  /** Caché de datos del servidor, ligada a la sesión. */
  queryClient: QueryClient;
  /** Subdominio de la empresa de la dirección de la página (D-111). */
  tenant: string;
  /** Dominio base de las empresas (`VITE_TENANT_BASE_DOMAIN`). */
  baseDomain: string;
}

/** Servicios de una pestaña abierta en la dirección de la empresa `tenant`. */
export function createServices(tenant: string, baseDomain: string): Services {
  const client = new ApiClient({ tenant });
  const queryClient = createQueryClient();
  bindQueryClient(queryClient, client);
  return { client, queryClient, tenant, baseDomain };
}

export const ServicesContext = createContext<Services | null>(null);

export function useServices(): Services {
  const services = useContext(ServicesContext);
  if (!services) throw new Error('useServices fuera de ServicesProvider');
  return services;
}

/**
 * Servicios de la pestaña según la dirección: los de la empresa si `hostname` es
 * `<empresa>.<dominio base>`; null en el dominio raíz o en cualquier otra dirección (ahí
 * no se crea el cliente de la API, así que no puede salir ninguna petición).
 */
export function servicesForHostname(
  hostname: string,
  baseDomain: string,
  create: (tenant: string, baseDomain: string) => Services = createServices,
): Services | null {
  const tenant = tenantFromHostname(hostname, baseDomain);
  return tenant === null ? null : create(tenant, baseDomain);
}
