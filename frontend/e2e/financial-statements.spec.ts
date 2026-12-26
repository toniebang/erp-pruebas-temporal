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

test('notas: comentar una y declarar la conformidad, en escritorio y móvil', async ({
  page,
}, testInfo) => {
  const report = structuredClone(statements);
  const saved = { saved_at: '2026-12-09T10:00:00Z', author: 'ana@demo.test' };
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
    route.fulfill({ json: report }),
  );
  await page.route('**/api/accounting/fiscal-years/2/notes/', async (route) => {
    const input = route.request().postDataJSON() as {
      section: string;
      version: number;
      text: string;
      declared: boolean;
    };
    const target =
      report.mandatory.find((part) => part.section === input.section) ??
      report.notes.find((note) => note.code === input.section)?.text;
    const body = { ...input, ...saved, version: input.version + 1 };
    if (!target) throw new Error(`Apartado desconocido: ${input.section}`);
    Object.assign(target, body);
    if (input.section === '2A') report.declaration.valid = input.declared;
    await route.fulfill({ json: body });
  });
  await page.goto('/financial-statements?tab=notes');
  await expect(page.getByRole('heading', { name: /^Nota 6 · Existencias/ })).toBeVisible({
    timeout: 15000,
  });
  await page.getByRole('button', { name: 'Comentar la nota 6' }).click();
  const dialog = page.getByRole('dialog', { name: /^Nota 6/ });
  await expect(dialog.getByText('Mercancías')).toBeVisible();
  await dialog.getByLabel('Texto').fill('Menos compras a final de año.\nSe repone en enero.');
  // Salir con texto sin guardar pregunta antes, también con Esc dos veces seguidas.
  const warning = page.getByRole('dialog', { name: '¿Salir sin guardar?' });
  await page.keyboard.press('Escape');
  await expect(warning).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('aviso.png') });
  await page.keyboard.press('Escape');
  await expect(warning).toBeHidden();
  await page.keyboard.press('Escape');
  await expect(warning).toBeVisible();
  await warning.getByRole('button', { name: 'Seguir editando' }).click();
  await expect(dialog.getByLabel('Texto')).toHaveValue(/^Menos compras/);
  await dialog.getByRole('button', { name: 'Guardar' }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText('Se repone en enero.')).toBeVisible();
  await page.getByRole('button', { name: 'Declarar la conformidad' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Declarar la conformidad' }).click();
  await expect(page.getByRole('button', { name: 'Retirar la declaración' })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('notas.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole('heading', { name: /^Ficha R4/ })).toBeVisible();
  // Las tablas se desplazan dentro de su caja; la página, no.
  expect(
    await page.evaluate(
      'document.documentElement.scrollWidth - document.documentElement.clientWidth',
    ),
  ).toBe(0);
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
