import { act, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { ApiClient } from '../api/client';
import { AppRoutes } from '../app/AppRoutes';
import { type RouterProbe, RouterSpy } from './RouterSpy';
import { ServicesProvider } from '../app/services';
import type { Services } from '../app/servicesContext';
import { AuthProvider } from '../auth/AuthProvider';
import { bindQueryClient, createQueryClient } from '../data/queryClient';
import {
  createFakeFetch,
  hostFor,
  TEST_BASE_DOMAIN,
  TEST_COMPANIES,
  type TestCompanyId,
} from './fakeApi';

/**
 * Monta la aplicación completa con un backend falso, abierta en la dirección de la
 * empresa `company` (por defecto Alfa: `alfa.localhost:5173`).
 */
export function renderApp(
  routes: Parameters<typeof createFakeFetch>[0],
  initialPath = '/',
  options: { company?: TestCompanyId } = {},
) {
  const company = options.company ?? '1';
  const fake = createFakeFetch(routes, { host: hostFor(company) });
  const tenant = TEST_COMPANIES[company].subdomain;
  const client = new ApiClient({ tenant, fetch: fake.fetch, locks: null, channel: null });
  // Sin reintentos: un error de la API se ve en el acto.
  const queryClient = createQueryClient({ retry: false });
  bindQueryClient(queryClient, client);
  const services: Services = { client, queryClient, tenant, baseDomain: TEST_BASE_DOMAIN };
  let probe: RouterProbe = { location: null, navigate: null };
  const track = (next: RouterProbe) => {
    probe = next;
  };
  const view = render(
    <ServicesProvider services={services}>
      <AuthProvider>
        <MemoryRouter initialEntries={[initialPath]}>
          <AppRoutes />
          <RouterSpy onChange={track} />
        </MemoryRouter>
      </AuthProvider>
    </ServicesProvider>,
  );
  /** Dirección actual (ruta + parámetros), p. ej. `/purchase-invoices?invoice=501`. */
  const currentUrl = () => (probe.location ? probe.location.pathname + probe.location.search : '');
  /** El botón Atrás del navegador. */
  const goBack = async () => {
    await act(async () => {
      await probe.navigate?.(-1);
    });
  };
  return { ...view, ...fake, services, currentUrl, goBack };
}
