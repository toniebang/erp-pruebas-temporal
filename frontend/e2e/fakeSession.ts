import type { Page } from '@playwright/test';

/**
 * Sesión simulada para las pruebas e2e sin backend. La empresa sale del subdominio
 * (D-111): el navegador abre `empresa-demo.localhost:5173` y /api/me/ devuelve esa misma
 * empresa. Las peticiones que llevan X-Company se rechazan: el frontend ya no la envía.
 */
export const DEMO_SUBDOMAIN = 'empresa-demo';
export const DEMO_ORIGIN = `http://${DEMO_SUBDOMAIN}.localhost:5173`;
export const ROOT_ORIGIN = 'http://localhost:5173';

export const ME_BODY = {
  id: 1,
  email: 'e2e@example.com',
  full_name: 'Prueba E2E',
  company: { id: 1, name: 'Empresa Demo SA', subdomain: DEMO_SUBDOMAIN, base_currency: 'XAF' },
  role: 'admin',
};

/** La petición es válida si va al host de la empresa y no lleva X-Company. */
export function isTenantRequest(headers: Record<string, string>, url: string): boolean {
  return new URL(url).host === `${DEMO_SUBDOMAIN}.localhost:5173` && !('x-company' in headers);
}

export async function mockSession(page: Page): Promise<void> {
  await page.route('**/api/auth/refresh/', (route) =>
    route.fulfill({ status: 200, json: { access: 'e2e-access' } }),
  );
  await page.route('**/api/me/', (route) =>
    isTenantRequest(route.request().headers(), route.request().url())
      ? route.fulfill({ status: 200, json: ME_BODY })
      : route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } }),
  );
  await page.route('**/api/accounting/fiscal-years/**', (route) =>
    route.fulfill({ status: 200, json: { count: 0, next: null, previous: null, results: [] } }),
  );
}
