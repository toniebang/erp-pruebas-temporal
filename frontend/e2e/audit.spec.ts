import { expect, test } from '@playwright/test';
import { mockSession } from './fakeSession';

const SHOTS = process.env['E2E_SHOTS'];
const ANA = { id: 1, full_name: 'Ana Nsue Obiang', email: 'ana@example.com' };
const base = { names: {}, user: ANA, object_id: '7' };
const RESULTS = [
  {
    ...base,
    id: 90,
    action: 'update',
    area: 'users',
    kind: 'membership',
    object_type: 'core.Membership',
    reference: 'Bea Mangue Ndong',
    changes: {
      role: ['viewer', 'accountant'],
      can_view_dashboard: [false, true],
      can_manage_payroll: [true, false],
      is_active: [false, true],
      user: 4,
    },
    names: { user: { '4': 'Bea Mangue Ndong' } },
    created_at: '2026-12-24T09:30:00+01:00',
  },
  {
    ...base,
    id: 89,
    action: 'update',
    area: 'users',
    kind: 'user',
    object_type: 'core.User',
    reference: 'Bea Mangue Ndong',
    user: null,
    changes: { email: ['bea.antigua@example.com', 'bea@example.com'], source: 'admin' },
    created_at: '2026-12-23T18:02:00+01:00',
  },
  {
    ...base,
    id: 88,
    action: 'issue',
    area: 'sales',
    kind: 'sales_invoice',
    object_type: 'invoicing.Invoice',
    reference: 'FV-2026-000005',
    changes: {
      status: ['draft', 'issued'],
      total: '425000',
      issue_date: '2026-12-20',
      customer: { id: 5, name: 'Comercial Bahía Norte SL', tax_id: 'C03' },
    },
    created_at: '2026-12-20T11:15:00+01:00',
  },
];

test.beforeEach(async ({ page }) => {
  // Lo que no se simula no llega al backend, aunque esté encendido en local.
  await page.route(/^https?:\/\/[^/]+\/api\//, (route) =>
    route.fulfill({ status: 503, json: { detail: 'x' } }),
  );
  await mockSession(page);
  await page.route('**/api/audit-log/?**', (route) =>
    route.fulfill({
      status: 200,
      json: { count: 3, next: null, previous: null, results: RESULTS },
    }),
  );
  await page.route('**/api/audit-log/people/', (route) =>
    route.fulfill({ status: 200, json: { results: [ANA] } }),
  );
});

for (const [name, width, height] of [
  ['escritorio', 1280, 800],
  ['móvil', 360, 740],
] as const) {
  test(`la auditoría se lee y se abre en ${name}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto('/audit');
    const opener = page.getByRole('button', { name: /^Acceso de usuario/ });
    await expect(opener).toBeAttached();
    const overflow = () =>
      page.evaluate<number>(
        'document.documentElement.scrollWidth - document.documentElement.clientWidth',
      );
    expect(await overflow()).toBeLessThanOrEqual(0);
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/audit-${String(width)}.png` });
    await opener.click();
    const panel = page.getByRole('dialog');
    await expect(panel).toContainText('Contador');
    const inner = await page.evaluate<number>(
      "(({ scrollWidth, clientWidth }) => scrollWidth - clientWidth)(document.querySelector('dialog[open]'))",
    );
    expect(inner).toBeLessThanOrEqual(0);
    await page.waitForTimeout(350); // la entrada del panel
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/audit-${String(width)}-panel.png` });
    await page.keyboard.press('Escape');
    await expect(panel).toBeHidden();
    await expect(opener).toBeFocused();
  });
}
