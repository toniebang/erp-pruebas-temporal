import { expect, type Route, test } from '@playwright/test';

import { isTenantRequest, mockSession } from './fakeSession';

/**
 * Asientos con la API simulada (page.route): sin backend ni credenciales y sin escribir
 * en ninguna base. Registra un asiento desde la lista (con el buscador de cuentas, el
 * cuadre en vivo, Ctrl S y la confirmación), abre su detalle y el libro diario.
 * Comprueba que las peticiones van al subdominio de la empresa, sin X-Company, y que el
 * alta lleva Idempotency-Key e importes como texto en moneda base.
 */
function account(id: number, code: string, name: string, acceptsEntries: boolean) {
  return {
    id,
    code,
    name,
    parent: null,
    parent_code: null,
    is_active: true,
    allows_posting: acceptsEntries,
    requires_party: false,
    accepts_entries: acceptsEntries,
    created_at: '2026-12-01T10:00:00Z',
  };
}

const ACCOUNTS = [
  account(1, '5', 'Cuentas de tesorería', false),
  account(2, '57', 'Caja', true),
  account(3, '7', 'Cuentas de ingresos', false),
  account(4, '701', 'Ventas de mercaderías', true),
];

const JOURNALS = [
  {
    id: 1,
    code: 'OD',
    name: 'Operaciones diversas',
    is_active: true,
    created_at: '2026-01-01T08:00:00Z',
  },
];

function line(no: number, accountId: number, debit: string, credit: string) {
  const found = ACCOUNTS.find((item) => item.id === accountId) ?? ACCOUNTS[0];
  return {
    line_no: no,
    account: accountId,
    account_code: found?.code,
    account_name: found?.name,
    debit,
    credit,
    description: '',
    currency: null,
    amount_currency: null,
    exchange_rate: null,
    party: null,
    party_code: null,
    party_name: null,
  };
}

function entry(id: number, sequence: number, date: string, description: string, lines: unknown[]) {
  return {
    id,
    number: `OD-2026-${String(sequence).padStart(6, '0')}`,
    registration_number: id,
    fiscal_year: 1,
    journal: 1,
    journal_code: 'OD',
    year: 2026,
    sequence_number: sequence,
    date,
    description,
    document_reference: `TK-${String(id)}`,
    document_date: null,
    line_count: lines.length,
    reversal_of: null,
    reversal_of_number: null,
    reversed_by: null,
    reversed_by_number: null,
    created_at: `${date}T09:00:00Z`,
    created_by_email: 'e2e@example.com',
    lines,
  };
}

const page1 = (results: unknown[]) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
});

function outside(route: Route) {
  return !isTenantRequest(route.request().headers(), route.request().url());
}

test.beforeEach(async ({ page }) => {
  await mockSession(page);
});

test('la lista muestra el total y el estado sin recortar columnas en escritorio', async ({
  page,
}, testInfo) => {
  const rows = [
    'Venta al contado',
    'Pago de la factura FC-2026-029',
    'Compra de material de oficina',
    'Intereses del préstamo bancario',
  ].map((description, i) => ({
    ...entry(i + 1, i + 1, '2026-03-15', description, [{}, {}]),
    total_debit: '3365000',
    total_credit: '3365000',
  }));
  await page.route('**/api/accounting/entries/**', (route) => route.fulfill({ json: page1(rows) }));
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/entries');
  const list = page.getByRole('table', { name: 'Asientos de la empresa' });
  await expect(list.getByText('Confirmado')).toHaveCount(4);
  await expect(list.getByRole('columnheader', { name: 'Total (XAF)' })).toBeVisible();
  const number = list.getByRole('link', { name: 'OD-2026-000001' });
  await expect(number).toHaveCSS('font-family', /IBM Plex Mono/);
  await expect(number).toHaveCSS('font-size', '12px');
  await expect(number).toHaveCSS('font-weight', '500');
  const amount = list.getByText('3.365.000', { exact: true }).first();
  await expect(amount).toHaveCSS('font-family', /Inter Variable/);
  await expect(amount).toHaveCSS('font-size', '14px');
  await expect(amount).toHaveCSS('font-variant-numeric', /tabular-nums/);
  const fits = await list.evaluate(
    (table: { offsetWidth: number; parentElement: { clientWidth: number } | null }) =>
      table.offsetWidth <= (table.parentElement?.clientWidth ?? 0) + 1,
  );
  await page.screenshot({ path: testInfo.outputPath('entries.png') });
  expect(fits).toBe(true);
});

test('combina mes y búsqueda y recupera los resultados al borrar el texto', async ({ page }) => {
  const march = {
    id: 3,
    fiscal_year: 1,
    label: '2026-03',
    start_date: '2026-03-01',
    end_date: '2026-03-31',
    status: 'open',
    close_deadline: '2026-04-30',
    close_overdue: false,
  };
  const year = { id: 1, start_date: '2026-01-01', end_date: '2026-12-31', periods: [march] };
  await page.route('**/api/accounting/fiscal-years/**', (route) =>
    route.fulfill({ json: page1([year]) }),
  );
  const row = entry(1, 1, '2026-03-15', 'Venta al contado', [{}, {}]);
  await page.route('**/api/accounting/entries/**', (route) => {
    const params = new URL(route.request().url()).searchParams;
    const matches =
      params.get('date_from') === march.start_date &&
      params.get('date_to') === march.end_date &&
      !params.has('search');
    return route.fulfill({ json: page1(matches ? [row] : []) });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/entries');
  // En el móvil los filtros se despliegan con su botón (D-271).
  await page.getByRole('button', { name: 'Filtros' }).click();
  await page.locator('select').filter({ hasText: 'Todos los meses' }).selectOption('3');
  const number = page.getByRole('link', { name: row.number });
  await expect(number).toBeVisible();
  const search = page.getByRole('searchbox');
  await search.fill('inexistente');
  await expect(page.getByText(/Ningún asiento coincide/)).toBeVisible();
  await search.clear();
  await expect(number).toBeVisible();
  await page.getByLabel('Fechas y orden').click();
  // El campo de fecha muestra DD/MM/AAAA (DateField); la API sigue en ISO.
  const shown = (iso: string) => iso.split('-').reverse().join('/');
  await expect(page.getByLabel('Desde', { exact: true })).toHaveValue(shown(march.start_date));
  await expect(page.getByLabel('Hasta', { exact: true })).toHaveValue(shown(march.end_date));
  const width = await page
    .locator('html')
    .evaluate((el: { scrollWidth: number }) => el.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);
});

test('registra un asiento desde la lista y lo abre (API simulada)', async ({ page }) => {
  const entries = [
    entry(1, 1, '2026-03-15', 'Venta al contado', [
      line(1, 2, '500000.00', '0.00'),
      line(2, 4, '0.00', '500000.00'),
    ]),
  ];
  const posts: { body: unknown; key: string | undefined }[] = [];
  await page.route(
    (url) => url.pathname.startsWith('/api/accounting/'),
    async (route) => {
      if (outside(route)) {
        return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
      }
      const request = route.request();
      const { pathname } = new URL(request.url());
      if (pathname === '/api/accounting/accounts/') return route.fulfill({ json: page1(ACCOUNTS) });
      if (pathname === '/api/accounting/journals/') return route.fulfill({ json: page1(JOURNALS) });
      if (pathname === '/api/accounting/fiscal-years/') return route.fulfill({ json: page1([]) });
      if (pathname === '/api/accounting/entries/' && request.method() === 'POST') {
        const body = request.postDataJSON() as {
          date: string;
          description: string;
          lines: { account: number; debit?: string; credit?: string }[];
        };
        posts.push({ body, key: request.headers()['idempotency-key'] });
        const created = entry(
          2,
          2,
          body.date,
          body.description,
          body.lines.map((item, index) =>
            line(index + 1, item.account, `${item.debit ?? '0'}.00`, `${item.credit ?? '0'}.00`),
          ),
        );
        entries.push(created);
        return route.fulfill({ status: 201, json: created });
      }
      if (pathname === '/api/accounting/entries/') {
        return route.fulfill({
          json: page1(
            entries.map((item) =>
              Object.fromEntries(
                Object.entries(item).filter(
                  ([key]) => key !== 'lines' && key !== 'created_by_email',
                ),
              ),
            ),
          ),
        });
      }
      const detail = /^\/api\/accounting\/entries\/(\d+)\/$/.exec(pathname);
      const found = entries.find((item) => String(item.id) === detail?.[1]);
      if (found) return route.fulfill({ json: found });
      return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
    },
  );

  await page.goto('/entries');
  const list = page.getByRole('table', { name: 'Asientos de la empresa' });
  await expect(list.getByRole('link', { name: 'OD-2026-000001' })).toBeVisible();
  await page.getByRole('button', { name: 'Nuevo asiento' }).click();
  await expect(page.getByRole('heading', { level: 1, name: 'Nuevo asiento' })).toBeVisible();

  await page.getByLabel('Diario').selectOption({ label: 'OD — Operaciones diversas' });
  await page.getByLabel('Justificante', { exact: true }).fill('TK-77');
  await page.getByLabel('Concepto', { exact: true }).fill('Venta del día');

  const account1 = page.getByRole('combobox', { name: 'Cuenta de la línea 1' });
  await account1.fill('caja');
  await expect(page.getByRole('option', { name: /^57 Caja/ })).toBeVisible();
  // Las cuentas de agrupación no se ofrecen.
  await account1.fill('5');
  await expect(
    page.getByRole('listbox', { name: 'Cuenta de la línea 1' }).getByRole('option'),
  ).toHaveCount(1);
  await account1.press('Enter');
  await expect(account1).toHaveValue('57 Caja');
  await page.getByLabel('Debe de la línea 1').fill('25000');

  const account2 = page.getByRole('combobox', { name: 'Cuenta de la línea 2' });
  await account2.fill('701');
  await account2.press('Enter');
  await page.getByLabel('Haber de la línea 2').fill('20000');
  await expect(page.getByText('Descuadre de 5.000 XAF')).toBeVisible();
  await page.getByLabel('Haber de la línea 2').fill('25.000');
  await expect(page.getByText('Debe y Haber cuadran.')).toBeVisible();

  await page.keyboard.press('Control+s');
  const dialog = page.getByRole('dialog', { name: 'Contabilizar el asiento' });
  await expect(dialog).toContainText('25.000 XAF');
  expect(posts).toHaveLength(0);
  await dialog.getByRole('button', { name: 'Contabilizar asiento' }).click();

  await expect(
    page.getByRole('heading', { level: 1, name: 'Asiento OD-2026-000002' }),
  ).toBeVisible();
  await expect(page.getByText('Asiento OD-2026-000002 contabilizado.')).toBeVisible();
  await expect(page).toHaveURL(/\/entries\/2$/);
  const lines = page.getByRole('table', { name: 'Líneas del asiento OD-2026-000002' });
  await expect(lines.getByRole('cell', { name: '25.000' }).first()).toBeVisible();

  expect(posts).toHaveLength(1);
  expect(posts[0]?.key).toBeTruthy();
  expect(posts[0]?.body).toMatchObject({
    journal: 1,
    description: 'Venta del día',
    document_reference: 'TK-77',
    lines: [
      { account: 2, debit: '25000' },
      { account: 4, credit: '25000' },
    ],
  });
});

test('libro diario y centralización con la API simulada', async ({ page }) => {
  const header = {
    date_from: '2026-01-01',
    date_to: '2026-12-09',
    currency: 'XAF',
    last_posting_number: 1,
    last_registration_number: 1,
    generated_at: '2026-12-09T10:00:00+00:00',
  };
  await page.route('**/api/accounting/reports/**', (route) => {
    if (outside(route)) {
      return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
    }
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith('/general-journal/')) {
      return route.fulfill({
        json: {
          ...header,
          order: 'date',
          count: 1,
          page: 1,
          page_size: 50,
          num_pages: 1,
          totals: { debit: '500000', credit: '500000' },
          results: [
            {
              id: 1,
              registration_number: 1,
              fiscal_year: 1,
              number: 'OD-2026-000001',
              journal: 1,
              journal_code: 'OD',
              date: '2026-03-15',
              description: 'Venta al contado',
              document_reference: 'TK-1',
              document_date: null,
              reversal_of: null,
              reversal_of_number: null,
              lines: [
                {
                  line_no: 1,
                  account: 2,
                  account_code: '57',
                  account_name: 'Caja',
                  debit: '500000',
                  credit: '0',
                  description: '',
                },
                {
                  line_no: 2,
                  account: 4,
                  account_code: '701',
                  account_name: 'Ventas de mercaderías',
                  debit: '0',
                  credit: '500000',
                  description: '',
                },
              ],
            },
          ],
        },
      });
    }
    const row = {
      journal: 1,
      journal_code: 'OD',
      journal_name: 'Operaciones diversas',
      journal_is_active: true,
      debit: '500000',
      credit: '500000',
    };
    return route.fulfill({
      json: {
        ...header,
        months: [
          {
            year: 2026,
            month: 3,
            partial: false,
            journals: [row],
            totals: { debit: '500000', credit: '500000' },
          },
        ],
        journals: [row],
        totals: { debit: '500000', credit: '500000' },
      },
    });
  });

  await page.goto('/journal');
  const journal = page.getByRole('table', { name: 'Libro diario del 01/01/2026 al 09/12/2026' });
  await expect(journal.getByText('OD-2026-000001')).toBeVisible();
  await expect(page.getByText(/Incluye los asientos contabilizados hasta el nº 1 /)).toBeVisible();
  await page.getByRole('tab', { name: 'Centralización mensual' }).click();
  await expect(page).toHaveURL(/tab=centralization/);
  const byJournal = page.getByRole('table', {
    name: 'Total por diario del 01/01/2026 al 09/12/2026',
  });
  await expect(byJournal.getByRole('cell', { name: '500.000' }).first()).toBeVisible();
});
