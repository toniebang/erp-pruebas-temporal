import { expect, test } from '@playwright/test';
import statements from '../src/test/financialStatements.json' with { type: 'json' };
import { ME_BODY, mockSession } from './fakeSession';

const year = (id: number, value: string) => ({
  id,
  start_date: `${value}-01-01`,
  end_date: `${value}-12-31`,
  created_at: `${value}-01-01T08:00:00Z`,
  periods: [],
});

test('balance y cuenta de resultados: abrir una línea, cambiar de pestaña y móvil', async ({
  page,
}, testInfo) => {
  await mockSession(page);
  await page.route('**/api/me/', (route) =>
    route.fulfill({ json: { ...ME_BODY, today: '2026-12-09' } }),
  );
  await page.route('**/api/accounting/fiscal-years/**', (route) =>
    route.fulfill({
      json: { count: 2, next: null, previous: null, results: [year(1, '2025'), year(2, '2026')] },
    }),
  );
  await page.route('**/api/accounting/reports/financial-statements/**', (route) =>
    route.fulfill({ json: statements }),
  );
  // Después de la ruta general: la última registrada tiene preferencia.
  await page.route('**/api/accounting/reports/financial-statements/export/**', (route) =>
    route.fulfill({
      body: 'xlsx',
      headers: {
        'content-type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'content-disposition': 'attachment; filename="demo_estados-financieros.xlsx"',
      },
    }),
  );
  await page.goto('/financial-statements');
  const assets = page.getByRole('table', { name: /^Activo al 31\/12\/2026/ });
  await expect(assets).toBeVisible({ timeout: 15000 });
  await page.getByRole('button', { name: 'Cuentas de «Clientes»' }).click();
  await expect(assets.getByRole('link', { name: '4111 Clientes' })).toHaveAttribute(
    'href',
    '/ledger?date_from=2026-01-01&date_to=2026-12-31&account_code=4111',
  );
  await page.screenshot({ path: testInfo.outputPath('balance.png'), fullPage: true });
  // El menú se cierra al desplazar la página: primero arriba.
  await page.evaluate('window.scrollTo(0, 0)');
  await page.getByRole('button', { name: 'Descargar' }).click();
  await expect(page.getByRole('menuitem')).toHaveCount(2);
  await page.screenshot({ path: testInfo.outputPath('descargar.png') });
  const download = page.waitForEvent('download');
  await page.getByRole('menuitem', { name: /^Excel/ }).click();
  expect((await download).suggestedFilename()).toBe('demo_estados-financieros.xlsx');
  await page.getByRole('tab', { name: 'Cuenta de resultados' }).click();
  await expect(page.getByRole('row', { name: /Resultado neto/ })).toBeVisible();
  await expect(page).toHaveURL(/tab=income/);
  await page.screenshot({ path: testInfo.outputPath('resultados.png'), fullPage: true });
  await page.getByRole('tab', { name: 'Flujos de tesorería' }).click();
  await expect(page.getByRole('row', { name: /Tesorería neta al cierre/ })).toBeVisible();
  await expect(page).toHaveURL(/tab=cash/);
  await page.screenshot({ path: testInfo.outputPath('flujos.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: testInfo.outputPath('movil.png') });
  const width = await page
    .locator('body')
    .evaluate((el: { scrollWidth: number }) => el.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);
});
