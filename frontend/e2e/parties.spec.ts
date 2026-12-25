import { expect, test } from '@playwright/test';

import { isTenantRequest, mockSession } from './fakeSession';

/**
 * Terceros con la API simulada (page.route): sin backend ni credenciales y sin escribir
 * en ninguna base. Abre un tercero desde la lista y su mayor; comprueba que las
 * peticiones van al subdominio de la empresa y no llevan X-Company.
 */
const PARTY = {
  id: 1,
  code: 'CLI001',
  name: 'Construcciones Malabo SA',
  trade_name: 'Comalsa',
  kind: 'company',
  is_customer: true,
  is_supplier: false,
  tax_id: 'GQ123456',
  country: 'GQ',
  legal_form: 'SA',
  trade_register_number: '',
  anif_code: '',
  address: 'Calle de la Independencia 4',
  city: 'Malabo',
  email: 'compras@comalsa.gq',
  phone: '',
  notes: '',
  payment_term_days: 30,
  is_active: true,
  created_at: '2026-12-01T10:00:00Z',
  created_by_email: 'e2e@example.com',
};

const LEDGER = {
  date_from: '2026-01-01',
  date_to: '2026-12-09',
  currency: 'XAF',
  last_posting_number: 2,
  last_registration_number: 2,
  generated_at: '2026-12-09T10:00:00+00:00',
  party: {
    id: 1,
    code: 'CLI001',
    name: PARTY.name,
    tax_id: 'GQ123456',
    is_customer: true,
    is_supplier: false,
    is_active: true,
  },
  account: null,
  opening_balance: '0',
  totals: { debit: '1837500', credit: '837500' },
  closing_balance: '1000000',
  count: 2,
  page: 1,
  page_size: 100,
  num_pages: 1,
  results: [
    {
      entry: 1,
      entry_number: 'VE-2026-000001',
      registration_number: 1,
      fiscal_year: 1,
      journal_code: 'VE',
      date: '2026-02-10',
      document_reference: 'FV-2026-000001',
      entry_description: 'Factura',
      reversal_of_number: null,
      line_no: 1,
      account: 3,
      account_code: '411',
      account_name: 'Clientes',
      description: '',
      debit: '1837500',
      credit: '0',
      balance: '1837500',
    },
    {
      entry: 2,
      entry_number: 'BQ-2026-000001',
      registration_number: 2,
      fiscal_year: 1,
      journal_code: 'BQ',
      date: '2026-03-05',
      document_reference: 'TRF-88',
      entry_description: 'Cobro',
      reversal_of_number: null,
      line_no: 1,
      account: 3,
      account_code: '411',
      account_name: 'Clientes',
      description: '',
      debit: '0',
      credit: '837500',
      balance: '1000000',
    },
  ],
};

test.beforeEach(async ({ page }) => {
  await mockSession(page);
  await page.route('**/api/parties/**', (route) => {
    if (!isTenantRequest(route.request().headers(), route.request().url())) {
      return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
    }
    const { pathname } = new URL(route.request().url());
    if (pathname === '/api/parties/1/') return route.fulfill({ status: 200, json: PARTY });
    return route.fulfill({
      status: 200,
      json: { count: 1, next: null, previous: null, results: [PARTY] },
    });
  });
  await page.route('**/api/accounting/reports/party-ledger/**', (route) => {
    if (!isTenantRequest(route.request().headers(), route.request().url())) {
      return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
    }
    return route.fulfill({ status: 200, json: LEDGER });
  });
});

test('abre un tercero desde la lista y ve su mayor (API simulada)', async ({ page }) => {
  await page.goto('/ledger');
  const nav = page.getByRole('navigation', { name: 'Menú principal' });
  await nav.getByRole('link', { name: 'Terceros' }).click();

  await expect(page.getByRole('heading', { level: 1, name: 'Terceros' })).toBeVisible();
  const list = page.getByRole('table', { name: 'Terceros de la empresa' });
  await list.getByRole('link', { name: 'Construcciones Malabo SA' }).click();

  await expect(
    page.getByRole('heading', { level: 1, name: 'Construcciones Malabo SA' }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/parties\/1$/);
  await expect(page.getByRole('tab', { name: 'Mayor' })).toHaveAttribute('aria-selected', 'true');
  const ledger = page.getByRole('table', { name: /^Mayor de «Construcciones Malabo SA»/ });
  await expect(ledger.getByRole('row')).toHaveCount(5);
  await expect(ledger.getByRole('cell', { name: '1.837.500' }).first()).toBeVisible();
  const totals = ledger.getByRole('row', { name: /Total del periodo y saldo final/ });
  await expect(totals).toContainText('1.000.000');
  await expect(nav.getByRole('link', { name: 'Terceros' })).toHaveAttribute('aria-current', 'page');
});
