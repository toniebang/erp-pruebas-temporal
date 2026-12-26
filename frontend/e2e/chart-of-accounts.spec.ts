import { expect, test } from '@playwright/test';

import { isTenantRequest, mockSession } from './fakeSession';

/**
 * Plan de cuentas con la API simulada (page.route): sin backend ni credenciales y sin
 * escribir en ninguna base. Comprueba también que la petición va al subdominio de la
 * empresa y no lleva X-Company.
 */
const ACCOUNTS = [
  {
    id: 1,
    code: '4',
    name: 'Cuentas de terceros',
    parent: null,
    parent_code: null,
    is_active: true,
    allows_posting: false,
    requires_party: false,
    accepts_entries: false,
    created_at: '2026-12-01T10:00:00Z',
  },
  {
    id: 2,
    code: '41',
    name: 'Clientes y cuentas asociadas',
    parent: 1,
    parent_code: '4',
    is_active: true,
    allows_posting: false,
    requires_party: false,
    accepts_entries: false,
    created_at: '2026-12-01T10:00:00Z',
  },
  {
    id: 3,
    code: '411',
    name: 'Clientes',
    parent: 2,
    parent_code: '41',
    is_active: true,
    allows_posting: true,
    requires_party: true,
    accepts_entries: true,
    created_at: '2026-12-01T10:00:00Z',
  },
];

test.beforeEach(async ({ page }) => {
  await mockSession(page);
  await page.route('**/api/accounting/accounts/**', (route) => {
    if (!isTenantRequest(route.request().headers(), route.request().url())) {
      return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
    }
    return route.fulfill({
      status: 200,
      json: { count: ACCOUNTS.length, next: null, previous: null, results: ACCOUNTS },
    });
  });
});

test('abre el plan de cuentas desde el menú y busca una cuenta (API simulada)', async ({
  page,
}) => {
  await page.goto('/ledger');
  const nav = page.getByRole('navigation', { name: 'Menú principal' });
  await nav.getByRole('link', { name: 'Plan de cuentas' }).click();

  await expect(page.getByRole('heading', { level: 1, name: 'Plan de cuentas' })).toBeVisible();
  const table = page.getByRole('table', { name: 'Cuentas del plan' });
  await expect(table.getByRole('row')).toHaveCount(4);
  await expect(nav.getByRole('link', { name: 'Plan de cuentas' })).toHaveAttribute(
    'aria-current',
    'page',
  );

  await page.getByLabel('Buscar por código o nombre').fill('411');
  await expect(table.getByRole('row')).toHaveCount(2);
  await expect(table.getByRole('cell', { name: 'Clientes', exact: true })).toBeVisible();

  // Foco en una acción de la fila: la fila se resalta y el diálogo se abre y cierra.
  await page.getByRole('button', { name: 'Editar la cuenta 411 Clientes' }).click();
  await expect(page.getByRole('dialog', { name: 'Editar la cuenta 411' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();
});

test('recuerda el inglés y conserva los nombres de cuentas guardados', async ({ page }) => {
  await page.goto('/ledger');
  await page.getByRole('button', { name: /^(Ajustes|Settings|Paramètres)$/ }).click();
  await page.getByRole('menuitem', { name: /^(Idioma|Language|Langue)/ }).click();
  await page.getByRole('menuitemradio', { name: /English/ }).click();
  // El cambio se aplica detrás del velo de transición: esperar a que esté hecho antes de
  // recargar, o la recarga puede llegar antes de que se guarde el idioma.
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await page.reload();
  const nav = page.getByRole('navigation', { name: 'Main menu' });
  await nav.getByRole('link', { name: 'Chart of accounts' }).click();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  const table = page.getByRole('table', { name: 'Chart of accounts' });
  await expect(table.getByText('Clientes y cuentas asociadas')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Create account' })).toBeVisible();
});
