import { expect, test } from '@playwright/test';
import { ME_BODY, mockSession } from './fakeSession';

test('cierre del ejercicio, vista rápida y acceso a borradores', async ({ page }, testInfo) => {
  // Prueba larga con dos cambios de idioma (velo de 3 s cada uno): en Firefox pasa de 30 s.
  test.setTimeout(60_000);
  await mockSession(page);
  await page.route('**/api/me/', (route) =>
    route.fulfill({ json: { ...ME_BODY, today: '2026-12-16' } }),
  );
  const year = { id: 8, start_date: '2026-01-01', end_date: '2026-12-31', periods: [] };
  await page.route('**/api/accounting/fiscal-years/**', (route) =>
    route.fulfill({ json: { count: 1, next: null, previous: null, results: [year] } }),
  );
  await page.route('**/api/accounting/fiscal-years/8/close-status/', (route) =>
    route.fulfill({
      json: {
        fiscal_year: 8,
        tasks: [
          ...['sales', 'purchases', 'parties', 'chronology'].map((key, index) => ({
            key,
            count: index < 2 ? 1 : 0,
            status: index < 2 ? 'pending' : 'done',
            page: 1,
            pages: 1,
            items:
              index < 2
                ? [{ id: 23 + index, label: index === 0 ? 'Empresa Diallo' : 'FC-381' }]
                : [],
          })),
          { key: 'periods', count: 3, available: 2, status: 'pending' },
          ...['issued', 'received'].map((key) => ({
            key,
            status: 'done',
            difference: '0',
            count: 0,
          })),
          ...['depreciation', 'accruals', 'closingEntries', 'statements'].map((key) => ({
            key,
            status: 'manual',
          })),
        ],
      },
    }),
  );
  // El enlace del borrador de venta abre la lista de ventas con su panel: la lista, el
  // detalle y el buscador de clientes del filtro piden la API (simulada aquí).
  const draft = {
    id: 23,
    version: 1,
    status: 'draft',
    number: null,
    issue_date: null,
    due_date: null,
    customer: 4,
    customer_name: 'Empresa Diallo',
    customer_tax_id: '',
    customer_data_is_snapshot: false,
    currency: 'XAF',
    total: '25000',
    journal_entry: null,
    journal_entry_number: null,
    created_at: '2026-12-10T09:00:00Z',
    issued_at: null,
  };
  await page.route('**/api/invoicing/invoices/**', (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname === '/api/invoicing/invoices/')
      return route.fulfill({ json: { count: 1, next: null, previous: null, results: [draft] } });
    if (pathname === '/api/invoicing/invoices/23/')
      return route.fulfill({
        json: {
          ...draft,
          delivery_date: '2026-12-09',
          delivery_notice: null,
          language: 'es',
          fiscal_year: null,
          customer_city: 'Malabo',
          customer_country: 'GQ',
          customer_kind: 'company',
          notes: '',
          customer_address: '',
          created_by_email: 'e2e@example.com',
          issued_by_email: null,
          lines: [
            {
              line_no: 1,
              description: 'Consultoría',
              quantity: '1',
              unit_price: '25000',
              discount_percent: '0',
              account: 12,
              account_code: '706',
              account_name: 'Prestaciones de servicios',
              amount: '25000',
            },
          ],
        },
      });
    return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
  });
  await page.route('**/api/parties/**', (route) =>
    route.fulfill({ json: { count: 0, next: null, previous: null, results: [] } }),
  );
  // F6 parte 2: el panel de un borrador pide la configuración de facturación a quien puede
  // emitir. Sin simularla iría al servidor real sin sesión y la sesión se cerraría.
  await page.route('**/api/invoicing/settings/', (route) =>
    route.fulfill({
      json: {
        sales_journal: 6,
        sales_journal_code: 'VE',
        receivable_account: 21,
        receivable_account_code: '411',
        default_revenue_account: 12,
        default_revenue_account_code: '706',
        extra_revenue_prefixes: [],
        revenue_rule: '70 (salvo 709) y los prefijos adicionales',
        updated_at: '2026-12-01T10:00:00Z',
        updated_by_email: 'e2e@example.com',
      },
    }),
  );
  await page.goto('/closing');
  const icon = page.getByRole('button', { name: /Cierre 2026.*57%/ });
  await expect(icon).toBeVisible();
  await expect(icon).toContainText('3');
  await expect(page.getByRole('progressbar')).toHaveAttribute('value', '4');
  await page.screenshot({ path: testInfo.outputPath('close.png'), fullPage: true });
  await page.getByRole('button', { name: 'Ajustes', exact: true }).click();
  await page.getByRole('menuitem', { name: /^Tema/ }).click();
  for (const [name, theme] of [
    ['Atlántico', 'atlantico'],
    ['Ureka', 'ureka'],
    ['Ébano', 'dark'],
  ] as const) {
    await page.getByRole('menuitemradio', { name }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
  }
  await page.reload();
  await expect(icon).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await icon.click();
  const panel = page.getByRole('dialog');
  await page.screenshot({ path: testInfo.outputPath('quick.png') });
  await expect(panel.getByRole('link', { name: /FC-381/ })).toHaveAttribute(
    'href',
    '/purchase-invoices?invoice=24',
  );
  await expect(panel.getByRole('link', { name: /periodos/ })).toHaveAttribute(
    'href',
    '/periods?year=8',
  );
  await expect(panel.getByRole('link', { name: /Empresa Diallo/ })).toHaveAttribute(
    'href',
    '/sales-invoices?invoice=23',
  );
  await panel.getByRole('link', { name: /Empresa Diallo/ }).click();
  await expect(page.getByRole('dialog', { name: 'Borrador de factura de venta' })).toBeVisible();
  await expect(page.getByText('Consultoría')).toBeVisible();
  await page.keyboard.press('Escape');
  await icon.click();
  await panel.getByRole('link', { name: /Ver todas/ }).click();
  await expect(page).toHaveURL(/\/closing$/);
  await page.getByRole('button', { name: /^(Ajustes|Settings|Paramètres)$/ }).click();
  await page.getByRole('menuitem', { name: /^(Idioma|Language|Langue)/ }).click();
  await page.getByRole('menuitemradio', { name: /English/ }).click();
  await expect(page.getByRole('heading', { name: 'Closing tasks' })).toBeVisible();
  // El velo del cambio de idioma tapa la página hasta que termina.
  await expect(page.getByText('Switching to English')).toBeHidden();
  await page.getByRole('button', { name: /^(Ajustes|Settings|Paramètres)$/ }).click();
  await page.getByRole('menuitem', { name: /^(Idioma|Language|Langue)/ }).click();
  await page.getByRole('menuitemradio', { name: /Français/ }).click();
  await expect(page.getByRole('heading', { name: 'Travaux de clôture' })).toBeVisible();
  await expect(page.getByText('Passage au français')).toBeHidden();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: /Clôture 2026/ }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath('mobile.png') });
  expect(
    await page.locator('body').evaluate((el: { scrollWidth: number }) => el.scrollWidth),
  ).toBeLessThanOrEqual(390);
});
