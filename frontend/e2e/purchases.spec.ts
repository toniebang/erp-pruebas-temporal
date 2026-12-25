import { expect, type Page, type Route, test } from '@playwright/test';

import { isTenantRequest, mockSession } from './fakeSession';

/**
 * Facturas de compra con la API simulada (page.route): crea un borrador desde la lista
 * (proveedor, número y fecha, base del proveedor, una línea con cuenta de gasto) y lo
 * registra con la confirmación que muestra el asiento. Comprueba el subdominio, la
 * Idempotency-Key de crear y registrar e importes como texto.
 */
const page1 = (results: unknown[]) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
});

function account(id: number, code: string, name: string, posting: boolean, party = false) {
  return {
    id,
    code,
    name,
    parent: null,
    parent_code: null,
    is_active: true,
    allows_posting: posting,
    requires_party: party,
    accepts_entries: posting,
    created_at: '2026-12-01T10:00:00Z',
  };
}

const ACCOUNTS = [
  account(1, '401', 'Proveedores', true, true),
  account(2, '6', 'Cuentas de gastos', false),
  account(3, '601', 'Compras de mercaderías', true),
  account(4, '605', 'Otras compras', true),
];

const SUPPLIER = {
  id: 9,
  code: 'PRV001',
  name: 'Distribuciones Bata SL',
  trade_name: '',
  kind: 'company',
  is_customer: false,
  is_supplier: true,
  tax_id: 'GQ654321',
  country: 'GQ',
  legal_form: '',
  trade_register_number: '',
  anif_code: '',
  city: 'Bata',
  payment_term_days: null,
  supplier_payment_term_days: null,
  is_active: true,
  created_at: '2026-12-01T10:00:00Z',
  address: '',
  email: '',
  phone: '',
  notes: '',
  created_by_email: 'e2e@example.com',
};

const SETTINGS = {
  purchase_journal: 5,
  purchase_journal_code: 'CO',
  payable_account: 1,
  payable_account_code: '401',
  default_expense_account: 3,
  default_expense_account_code: '601',
  extra_expense_prefixes: [],
  expense_rule: '60, 61, 62, 63 (salvo 603, 609, 68, 69, 60x9)',
  payable_rule: '40 (salvo 402, 408, 409 y sus subcuentas)',
  updated_at: '2026-12-01T10:00:00Z',
};

type Line = { description: string; quantity: string; unit_price: string; account?: number };

function invoiceFrom(body: {
  supplier_invoice_number: string;
  supplier_invoice_date: string;
  supplier_total: string;
  lines: Line[];
}) {
  return {
    id: 41,
    version: 1,
    status: 'draft',
    number: null,
    supplier_invoice_number: body.supplier_invoice_number,
    supplier_invoice_date: body.supplier_invoice_date,
    registration_date: null,
    due_date: null,
    supplier: 9,
    supplier_name: SUPPLIER.name,
    supplier_tax_id: SUPPLIER.tax_id,
    supplier_data_is_snapshot: false,
    currency: 'XAF',
    total: '75000',
    supplier_total: body.supplier_total,
    journal_entry: null,
    journal_entry_number: null,
    created_at: '2026-12-11T09:00:00Z',
    registered_at: null,
    notes: '',
    fiscal_year: null,
    supplier_address: '',
    supplier_city: 'Bata',
    supplier_country: 'GQ',
    supplier_kind: 'company',
    created_by_email: 'e2e@example.com',
    registered_by_email: null,
    lines: body.lines.map((line, index) => {
      const found = ACCOUNTS.find((item) => item.id === (line.account ?? 3)) ?? ACCOUNTS[2];
      return {
        line_no: index + 1,
        description: line.description,
        quantity: line.quantity,
        unit_price: line.unit_price,
        discount_percent: '0',
        account: found?.id,
        account_code: found?.code,
        account_name: found?.name,
        amount: '75000',
      };
    }),
  };
}

function outside(route: Route) {
  return !isTenantRequest(route.request().headers(), route.request().url());
}

/** La lista de compras pide los proveedores del filtro: sin esto, la petición iría al
 * servidor real sin sesión y la aplicación cerraría la sesión. */
async function mockSuppliers(page: Page) {
  await page.route('**/api/parties/**', async (route) => {
    expect(outside(route)).toBe(false);
    return route.fulfill({ json: page1([SUPPLIER]) });
  });
}

test.beforeEach(async ({ page }) => {
  await mockSession(page);
});

test('crea un borrador de factura de compra y lo registra (API simulada)', async ({ page }) => {
  let invoice: ReturnType<typeof invoiceFrom> | null = null;
  const keys: { create?: string; register?: string } = {};
  let createBody: unknown = null;

  await page.route(
    (url) =>
      url.pathname.startsWith('/api/invoicing/') ||
      url.pathname.startsWith('/api/parties/') ||
      url.pathname === '/api/accounting/accounts/',
    async (route) => {
      if (outside(route)) {
        return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
      }
      const request = route.request();
      const { pathname } = new URL(request.url());
      if (pathname === '/api/accounting/accounts/') return route.fulfill({ json: page1(ACCOUNTS) });
      if (pathname === '/api/parties/') return route.fulfill({ json: page1([SUPPLIER]) });
      if (pathname === '/api/invoicing/purchase-settings/')
        return route.fulfill({ json: SETTINGS });
      if (pathname === '/api/invoicing/purchase-invoices/' && request.method() === 'POST') {
        keys.create = request.headers()['idempotency-key'];
        createBody = request.postDataJSON();
        invoice = invoiceFrom(createBody as Parameters<typeof invoiceFrom>[0]);
        return route.fulfill({ status: 201, json: { ...invoice, warnings: [] } });
      }
      if (pathname === '/api/invoicing/purchase-invoices/') {
        return route.fulfill({ json: page1([]) });
      }
      if (pathname === '/api/invoicing/purchase-invoices/41/register/' && invoice) {
        expect(request.postDataJSON()).toEqual({
          expected_version: invoice.version,
          expected_total: invoice.total,
        });
        keys.register = request.headers()['idempotency-key'];
        invoice = {
          ...invoice,
          version: invoice.version + 1,
          status: 'registered',
          number: 'FC-2026-000001',
          registration_date: '2026-12-11',
          due_date: '2026-12-10',
          supplier_data_is_snapshot: true,
          journal_entry: 88,
          journal_entry_number: 'CO-2026-000001',
          registered_at: '2026-12-11T10:00:00Z',
        } as unknown as ReturnType<typeof invoiceFrom>;
        return route.fulfill({
          json: {
            ...invoice,
            warnings: ['Esta factura de compra se ha registrado sin el IVA soportado.'],
          },
        });
      }
      if (pathname === '/api/invoicing/purchase-invoices/41/' && invoice) {
        return route.fulfill({ json: invoice });
      }
      return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
    },
  );

  await page.goto('/purchase-invoices');
  await expect(page.getByRole('heading', { level: 1, name: 'Facturas de compra' })).toBeVisible();
  await page.getByRole('button', { name: 'Nueva factura de compra' }).click();
  await expect(
    page.getByRole('heading', { level: 1, name: 'Nueva factura de compra' }),
  ).toBeVisible();

  const supplier = page.getByRole('combobox', { name: 'Proveedor' });
  await supplier.fill('Distri');
  await page.getByRole('option', { name: /Distribuciones Bata SL/ }).click();
  await page.getByLabel('Número de la factura del proveedor').fill('DB-500');
  await page.getByLabel('Fecha de la factura del proveedor').fill('10/12/2026');
  await page
    .getByLabel('Base (total sin IVA) según la factura del proveedor, en XAF')
    .fill('75.000');

  const account1 = page.getByRole('combobox', { name: 'Cuenta de gasto de la línea 1' });
  await account1.fill('605');
  await account1.press('Enter');
  await expect(account1).toHaveValue('605 Otras compras');
  await page.getByLabel('Descripción de la línea 1').fill('Material de oficina');
  await page.getByLabel('Cantidad de la línea 1').fill('3');
  await page.getByLabel('Precio unitario de la línea 1').fill('25000');
  await expect(
    page.getByText('La suma de las líneas coincide con la base de la factura del proveedor.'),
  ).toBeVisible();

  await page.keyboard.press('Control+s');
  await expect(page.getByText('Borrador guardado.')).toBeVisible();
  await expect(page.getByText('Borrador guardado.')).toHaveCSS('color', 'rgb(28, 110, 79)');
  // Guardar abre la factura en el panel lateral sobre la lista.
  await expect(page).toHaveURL(/\/purchase-invoices\?invoice=41$/);
  expect(keys.create).toBeTruthy();
  expect(createBody).toEqual({
    supplier: 9,
    supplier_invoice_number: 'DB-500',
    supplier_invoice_date: '2026-12-10',
    supplier_total: '75000',
    lines: [{ description: 'Material de oficina', quantity: '3', unit_price: '25000', account: 4 }],
  });

  await page.getByRole('button', { name: 'Registrar factura' }).click();
  const dialog = page.getByRole('dialog', { name: 'Registrar la factura de compra' });
  await expect(dialog.getByText('Debe y Haber cuadran.')).toBeVisible();
  await dialog.getByRole('button', { name: 'Registrar factura' }).click();

  await expect(
    page.getByRole('dialog', { name: 'Factura de compra FC-2026-000001' }),
  ).toBeVisible();
  await expect(page.getByText('Factura registrada con el número FC-2026-000001.')).toBeVisible();
  await expect(page.getByText('Factura registrada con el número FC-2026-000001.')).toHaveCSS(
    'color',
    'rgb(28, 110, 79)',
  );
  await expect(page.getByRole('link', { name: 'CO-2026-000001' })).toBeVisible();
  expect(keys.register).toBeTruthy();
});

test('adjunta, descarga y retira un justificante con sesión de empresa', async ({
  page,
}, testInfo) => {
  const invoice = invoiceFrom({
    supplier_invoice_number: 'PRO-4',
    supplier_invoice_date: '2026-12-11',
    supplier_total: '75000',
    lines: [{ description: 'Material', quantity: '1', unit_price: '75000' }],
  });
  const base = '/api/invoicing/purchase-invoices/41/';
  const bytes = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
    'base64',
  );
  const file = {
    id: '12',
    filename: 'compra-Bata.png',
    content_type: 'image/png',
    size: bytes.length,
    created_at: '2026-12-15T10:25:00Z',
  };
  let attached = false;
  await mockSuppliers(page);
  await page.route('**/api/invoicing/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    expect(outside(route)).toBe(false);
    expect(request.headers()['authorization']).toBe('Bearer e2e-access');
    if (path === base) return route.fulfill({ json: invoice });
    if (path === '/api/invoicing/purchase-invoices/') return route.fulfill({ json: page1([]) });
    if (path.endsWith('/purchase-settings/')) return route.fulfill({ json: SETTINGS });
    if (path === base + 'attachments/') {
      if (request.method() === 'POST') {
        expect(request.headers()['content-type']).toContain('multipart/form-data; boundary=');
        expect(request.postDataBuffer()?.includes(bytes)).toBeTruthy();
        attached = true;
        return route.fulfill({ status: 201, json: file });
      }
      return route.fulfill({ json: attached ? [file] : [] });
    }
    if (path === base + 'attachments/12/' && attached) {
      if (request.method() === 'DELETE') {
        attached = false;
        return route.fulfill({ status: 204 });
      }
      return route.fulfill({ body: bytes, contentType: file.content_type });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto('/purchase-invoices/41');
  await page.getByText('Adjuntos', { exact: true }).click();
  await expect(page.getByText('Esta factura aún no tiene adjuntos.')).toBeVisible();
  const picker = page.locator('input[type=file]');
  await picker.setInputFiles({ name: 'error.txt', mimeType: 'text/plain', buffer: bytes });
  await expect(page.getByRole('alert')).toContainText('Elige un PDF');
  await picker.setInputFiles({ name: file.filename, mimeType: file.content_type, buffer: bytes });
  await expect(page.getByText('Archivo adjuntado.')).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  const panel = page.locator('details').filter({ hasText: 'Adjuntos' });
  await panel.screenshot({ path: testInfo.outputPath('adjuntos.png') });
  expect(
    await panel.evaluate(
      (el: { scrollWidth: number; clientWidth: number }) => el.scrollWidth <= el.clientWidth,
    ),
  ).toBe(true);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Descargar compra-Bata.png' }).click();
  expect((await download).suggestedFilename()).toBe(file.filename);
  await page.getByRole('button', { name: 'Quitar compra-Bata.png' }).click();
  const dialog = page.getByRole('dialog', { name: 'Quitar compra-Bata.png' });
  await dialog.getByRole('button', { name: 'Cancelar' }).click();
  expect(attached).toBe(true);
  await page.getByRole('button', { name: 'Quitar compra-Bata.png' }).click();
  await dialog.getByRole('button', { name: 'Quitar', exact: true }).click();
  await expect(page.getByText('Esta factura aún no tiene adjuntos.')).toBeVisible();
  expect(attached).toBe(false);
});

test('abre la factura en un panel lateral sobre la lista, sin cambiar de pantalla', async ({
  page,
}, testInfo) => {
  const invoice = invoiceFrom({
    supplier_invoice_number: 'PRO-7',
    supplier_invoice_date: '2026-12-11',
    supplier_total: '75000',
    lines: [{ description: 'Material', quantity: '1', unit_price: '75000' }],
  });
  await mockSuppliers(page);
  await page.route('**/api/invoicing/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    expect(outside(route)).toBe(false);
    if (path === '/api/invoicing/purchase-invoices/') {
      return route.fulfill({ json: page1([invoice]) });
    }
    if (path === '/api/invoicing/purchase-invoices/41/') return route.fulfill({ json: invoice });
    if (path.endsWith('/purchase-settings/')) return route.fulfill({ json: SETTINGS });
    if (path.endsWith('/attachments/')) return route.fulfill({ json: [] });
    return route.fulfill({ status: 404 });
  });
  await page.setViewportSize({ width: 1720, height: 940 });
  await page.goto('/purchase-invoices');
  const row = page.getByRole('link', { name: 'PRO-7' });
  const table = page.getByRole('table', { name: 'Facturas de compra' });
  await expect(row).toBeVisible();
  expect((await table.locator('..').boundingBox())?.width).toBeGreaterThan(1250);
  await table.screenshot({ path: testInfo.outputPath('compras-ancho.png') });
  await page.setViewportSize({ width: 1280, height: 800 });
  await row.click();
  await expect(page).toHaveURL(/\/purchase-invoices\?invoice=41$/);
  const panel = page.getByRole('dialog', { name: 'Borrador de factura de compra' });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Cerrar la factura' })).toBeFocused();
  await expect(page.getByRole('heading', { level: 1, name: 'Facturas de compra' })).toBeVisible();

  // Mitad de la pantalla, pegado a la derecha, con el fondo desenfocado.
  // Se mide cuando termina de deslizarse (Firefox mide a mitad de la animación).
  await expect
    .poll(async () => {
      const box = await panel.boundingBox();
      return box && [Math.round(box.width), Math.round(box.x + box.width)];
    })
    .toEqual([640, 1280]);
  const backdrop = await page.evaluate(
    "getComputedStyle(document.querySelector('dialog[open]'), '::backdrop').backdropFilter",
  );
  expect(backdrop).toContain('blur');
  await page.screenshot({ path: testInfo.outputPath('panel.png') });

  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  await expect(page).toHaveURL(/\/purchase-invoices$/);
  await expect(row).toBeFocused();

  // Atrás cierra el panel; Adelante lo vuelve a abrir.
  await row.click();
  await expect(panel).toBeVisible();
  await page.goBack();
  await expect(panel).toBeHidden();
  await expect(page).toHaveURL(/\/purchase-invoices$/);
  await page.goForward();
  await expect(panel).toBeVisible();

  // Pulsar el fondo (a la izquierda del panel) lo cierra.
  await page.mouse.click(100, 400);
  await expect(panel).toBeHidden();

  // Enlace antiguo y pantalla estrecha: todo el ancho; sin animación si se pide.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/purchase-invoices/41');
  await expect(page).toHaveURL(/\/purchase-invoices\?invoice=41$/);
  await expect(panel).toBeVisible();
  const narrow = await panel.boundingBox();
  expect(narrow && Math.round(narrow.width)).toBe(390);
  await expect(panel).toHaveCSS('animation-name', 'none');
  await page.screenshot({ path: testInfo.outputPath('panel-movil.png') });
});
