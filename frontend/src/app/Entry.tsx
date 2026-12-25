import { CompanyAddressPage, type PageLocation } from '../pages/CompanyAddressPage';
import { App } from './App';
import type { Services } from './servicesContext';

/**
 * Qué se abre según la dirección (D-111, D-115): con servicios (dirección de una
 * empresa, `servicesForHostname`), la aplicación de esa empresa; sin ellos (dominio raíz
 * o cualquier dirección que no sea de una empresa), solo la página «Tu empresa»: ni
 * inicio de sesión ni pantallas, y ninguna llamada a la API.
 */
export function Entry({
  services,
  baseDomain,
  location,
}: {
  services: Services | null;
  baseDomain: string;
  location: PageLocation;
}) {
  if (services === null) return <CompanyAddressPage baseDomain={baseDomain} location={location} />;
  return <App services={services} />;
}
