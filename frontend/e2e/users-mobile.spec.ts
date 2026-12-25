import { expect, test } from '@playwright/test';
import { mockSession } from './fakeSession';

const MEMBER = {
  id: 1,
  email: 'ana@example.com',
  full_name: 'Ana Nsue',
  role: 'admin',
  user_is_active: true,
  last_login_at: '2026-12-24T08:00:00+01:00',
  last_seen_at: null,
  has_open_session: false,
  is_online: false,
  two_factor_enabled: true,
};

test('en un móvil, la tabla de usuarios se desplaza sin ensanchar la página', async ({ page }) => {
  // Lo que no se simula no llega al backend, aunque esté encendido en local.
  await page.route(/^https?:\/\/[^/]+\/api\//, (route) =>
    route.fulfill({ status: 503, json: { detail: 'x' } }),
  );
  await mockSession(page);
  const list = { count: 1, next: null, previous: null, server_time: '2026-12-24T09:00:00+01:00' };
  await page.route('**/api/memberships/**', (route) =>
    route.fulfill({ status: 200, json: { ...list, results: [MEMBER] } }),
  );
  await page.route('**/api/invitations/**', (route) =>
    route.fulfill({ status: 200, json: { ...list, count: 0, results: [] } }),
  );
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/users');
  await expect(page.getByRole('cell', { name: 'ana@example.com' })).toBeAttached();
  const overflow = await page.evaluate<number>(
    'document.documentElement.scrollWidth - document.documentElement.clientWidth',
  );
  expect(overflow).toBeLessThanOrEqual(0);
});
