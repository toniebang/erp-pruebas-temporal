import { expect, type Page, test } from '@playwright/test';

import { activityItem, closeStatusBody, dashboardBody } from '../src/test/dashboardFixtures';
import { isTenantRequest, ME_BODY, mockSession } from './fakeSession';

/**
 * Dashboard de Inicio (función C, docs/dashboard.md) con la API simulada (page.route):
 * sin backend ni credenciales. El administrador ve las cifras y la actividad; un contador
 * con acceso, las cifras sin la actividad; sin acceso, la Inicio de siempre. Ocultar las
 * cifras (botón y Ctrl+Mayús+H) las quita del DOM y se recuerda al recargar.
 */
async function mockDashboard(
  page: Page,
  me: { role: 'admin' | 'accountant' | 'viewer'; canView: boolean },
) {
  // Lo que no se simula abajo responde con una lista vacía: nunca llega a un backend real.
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    (route) =>
      route.fulfill({ status: 200, json: { count: 0, next: null, previous: null, results: [] } }),
  );
  await mockSession(page);
  await page.route('**/api/me/', (route) =>
    isTenantRequest(route.request().headers(), route.request().url())
      ? route.fulfill({
          status: 200,
          json: { ...ME_BODY, role: me.role, can_view_dashboard: me.canView },
        })
      : route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } }),
  );
  await page.route('**/api/accounting/fiscal-years/*/close-status/**', (route) =>
    route.fulfill({ status: 200, json: closeStatusBody() }),
  );
  const calls = { dashboard: 0, activity: 0 };
  await page.route(
    (url) => url.pathname === '/api/dashboard/',
    (route) => {
      calls.dashboard += 1;
      return me.canView
        ? route.fulfill({ status: 200, json: dashboardBody() })
        : route.fulfill({ status: 403, json: { detail: 'No tienes acceso al dashboard.' } });
    },
  );
  await page.route(
    (url) => url.pathname === '/api/dashboard/activity/',
    (route) => {
      calls.activity += 1;
      return me.role === 'admin'
        ? route.fulfill({
            status: 200,
            json: { results: [activityItem(5), activityItem(4)], next_before: null },
          })
        : route.fulfill({ status: 403, json: { detail: 'Tu rol no permite esta acción.' } });
    },
  );
  return calls;
}

test('el administrador ve el dashboard, la actividad y oculta las cifras', async ({ page }) => {
  const calls = await mockDashboard(page, { role: 'admin', canView: true });
  await page.goto('/inicio');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Inicio · Ejercicio 2026–2027' }),
  ).toBeVisible();
  const kpis = page.getByRole('list', { name: 'Cifras del ejercicio' });
  await expect(kpis).toContainText('23.000.000');
  const activity = page.getByRole('complementary', { name: 'Actividad del equipo' });
  await expect(activity).toContainText('FV-2026-000005');
  expect(calls.activity).toBeGreaterThanOrEqual(1);

  // Los colores de las barras salen de los tokens del tema (variables CSS resueltas).
  const bar = page.locator('.recharts-bar-rectangle path').first();
  await expect(bar).toBeVisible();
  // `var(--color-chart-revenue)` resuelto a un color del tema (no negro por defecto).
  await expect(bar).toHaveCSS('fill', /^rgb\((?!0, 0, 0\))/);

  await page.getByRole('button', { name: /Ocultar cifras/ }).click();
  await expect(page.getByRole('button', { name: /Mostrar cifras/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(kpis).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('23.000.000');
  await expect(page.locator('body')).not.toContainText('FV-2026-000005');
  await expect(page.locator('.recharts-wrapper')).toHaveCount(0);

  // Se recuerda al recargar.
  await page.reload();
  await expect(page.getByRole('button', { name: /Mostrar cifras/ })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Últimos asientos' })).toBeVisible();
  await expect(page.locator('body')).not.toContainText('23.000.000');

  // Ctrl+Mayús+H las vuelve a mostrar.
  await page.keyboard.press('Control+Shift+H');
  await expect(kpis).toContainText('23.000.000');
});

test('un contador con acceso ve las cifras sin la columna de actividad', async ({ page }) => {
  const calls = await mockDashboard(page, { role: 'accountant', canView: true });
  await page.goto('/inicio');
  await expect(page.getByRole('list', { name: 'Cifras del ejercicio' })).toContainText(
    '50.000.000',
  );
  await expect(page.getByRole('complementary', { name: 'Actividad del equipo' })).toHaveCount(0);
  expect(calls.activity).toBe(0);
});

test('un contador sin acceso ve la Inicio de siempre y no pide cifras', async ({ page }) => {
  const calls = await mockDashboard(page, { role: 'accountant', canView: false });
  await page.goto('/inicio');
  await expect(page.getByRole('heading', { name: 'Accesos directos' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Cifras del ejercicio' })).toHaveCount(0);
  expect(calls.dashboard).toBe(0);
});
