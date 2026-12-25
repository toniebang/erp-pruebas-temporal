import { expect, type Page, type Route, test } from '@playwright/test';

import { isTenantRequest, ME_BODY, mockSession } from './fakeSession';

/**
 * Facturas de venta con la API simulada (page.route): la lista, el panel lateral con
 * `?invoice=` (Atrás lo cierra), el aviso de la fecha de entrega, la descarga del PDF con
 * la sesión y el aviso de datos del cliente que faltan, la dirección antigua
 * `/sales-invoices/<id>` y (F6, parte 2) el alta de un borrador desde «Agregar factura» y
 * su emisión con la confirmación que muestra el asiento, y el aviso cuando otra persona
 * cambió el borrador mientras se editaba (409 `version_conflict`). Toda petición de la pantalla
 * está simulada (ventas, configuración de facturación, cuentas y terceros): una sin
 * simular iría al servidor real sin sesión y la aplicación cerraría la sesión. Todo va
 * al subdominio.
 */
const page1 = (results: unknown[]) => ({
  count: results.length,
  next: null,
  previous: null,
  results,
});

const line = (amount: string) => ({
  line_no: 1,
  description: 'Consultoría de obra',
  quantity: '1',
  unit_price: amount,
  discount_percent: '0',
  account: 12,
  account_code: '706',
  account_name: 'Prestaciones de servicios',
  amount,
});

const summary = {
  id: 500,
  version: 4,
  status: 'issued',
  number: 'FV-2026-000001',
  issue_date: '2026-12-01',
  due_date: '2026-12-31',
  customer: 9,
  customer_name: 'Construcciones Malabo SA',
  customer_tax_id: '',
  customer_data_is_snapshot: true,
  currency: 'XAF',
  total: '1837500',
  journal_entry: 77,
  journal_entry_number: 'VE-2026-000001',
  created_at: '2026-12-01T09:00:00Z',
  issued_at: '2026-12-01T10:00:00Z',
};

const draftSummary = {
  ...summary,
  id: 501,
  version: 2,
  status: 'draft',
  number: null,
  issue_date: null,
  due_date: null,
  customer_data_is_snapshot: false,
  total: '25000',
  journal_entry: null,
  journal_entry_number: null,
  issued_at: null,
};

function detail(base: typeof summary | typeof draftSummary, extra: Record<string, unknown>) {
  return {
    ...base,
    delivery_date: null,
    delivery_notice: null,
    language: 'es',
    fiscal_year: base.status === 'issued' ? 1 : null,
    customer_city: 'Malabo',
    customer_country: 'GQ',
    customer_kind: 'company',
    notes: '',
    customer_address: '',
    created_by_email: 'e2e@example.com',
    issued_by_email: base.status === 'issued' ? 'e2e@example.com' : null,
    lines: [line(base.total)],
    ...extra,
  };
}

const ISSUED = detail(summary, {
  delivery_date: '2026-11-11',
  delivery_notice: {
    code: 'late_invoice',
    message: 'La factura tiene fecha 2026-12-01 y la entrega fue el 2026-11-11.',
    days: 20,
    max_days: 15,
  },
  language: 'fr',
});

const DRAFT = detail(draftSummary, {
  delivery_notice: {
    code: 'delivery_date_missing',
    message: 'Falta la fecha de entrega.',
    days: null,
    max_days: 15,
  },
});

const SETTINGS = {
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
};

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
  account(21, '411', 'Clientes', true, true),
  account(10, '7', 'Cuentas de ingresos', false),
  account(11, '701', 'Ventas de mercancías', true),
  account(12, '706', 'Prestaciones de servicios', true),
  account(13, '709', 'Rebajas concedidas', true),
];

const CUSTOMER = {
  id: 9,
  code: 'CLI001',
  name: 'Construcciones Malabo SA',
  trade_name: '',
  kind: 'company',
  is_customer: true,
  is_supplier: false,
  tax_id: 'GQ123456',
  country: 'GQ',
  legal_form: 'SA',
  trade_register_number: '',
  anif_code: '',
  city: 'Malabo',
  payment_term_days: 30,
  supplier_payment_term_days: null,
  is_active: true,
  created_at: '2026-12-01T10:00:00Z',
  address: '',
  email: '',
  phone: '',
  notes: '',
  created_by_email: 'e2e@example.com',
};

function outside(route: Route) {
  return !isTenantRequest(route.request().headers(), route.request().url());
}

/** Ventas (lista, detalle y PDF) y terceros del filtro de cliente. */
async function mockSales(page: Page, seen: string[]) {
  await page.route(
    (url) => url.pathname.startsWith('/api/invoicing/') || url.pathname.startsWith('/api/parties/'),
    async (route) => {
      if (outside(route)) {
        return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
      }
      const request = route.request();
      const url = new URL(request.url());
      seen.push(url.pathname + url.search);
      expect(request.method()).toBe('GET');
      if (url.pathname === '/api/parties/') return route.fulfill({ json: page1([]) });
      if (url.pathname === '/api/invoicing/settings/') return route.fulfill({ json: SETTINGS });
      if (url.pathname === '/api/invoicing/invoices/') {
        const status = url.searchParams.get('status');
        const rows = [draftSummary, summary].filter((row) => !status || row.status === status);
        return route.fulfill({ json: page1(rows) });
      }
      if (url.pathname === '/api/invoicing/invoices/500/') return route.fulfill({ json: ISSUED });
      if (url.pathname === '/api/invoicing/invoices/501/') return route.fulfill({ json: DRAFT });
      if (url.pathname === '/api/invoicing/invoices/500/pdf/') {
        expect(request.headers()['authorization']).toBeTruthy();
        return route.fulfill({
          status: 200,
          body: '%PDF-1.4 e2e',
          headers: {
            'content-type': 'application/pdf',
            'content-disposition': 'attachment; filename="FV-2026-000001.pdf"',
            'x-customer-data-missing': 'tax_id,address',
          },
        });
      }
      return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
    },
  );
}

test.beforeEach(async ({ page }) => {
  await mockSession(page);
});

test('actividad reciente permite volver a una venta y vaciar la lista en móvil', async ({
  page,
}) => {
  await mockSales(page, []);
  await page.goto('/sales-invoices');
  const button = page.getByRole('button', { name: 'Actividad reciente' });
  const recent = page.getByRole('region', { name: 'Actividad reciente' });
  await button.click();
  await expect(recent.getByText(/Aquí aparecerán/)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(button).toBeFocused();
  const table = page.getByRole('table', { name: 'Facturas de venta' });
  const dialog = page.getByRole('dialog', { name: 'Factura de venta FV-2026-000001' });
  await table.getByRole('link', { name: 'FV-2026-000001' }).click();
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await page.setViewportSize({ width: 390, height: 844 });
  await table.scrollIntoViewIfNeeded();
  await expect(table).toBeInViewport();
  expect((await table.locator('..').boundingBox())?.width).toBeLessThanOrEqual(390);
  expect((await table.boundingBox())?.width).toBeGreaterThan(390);
  await button.click();
  await expect(recent).toBeInViewport({ ratio: 1 });
  await recent.getByRole('link', { name: /FV-2026-000001/ }).click();
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await button.click();
  await expect(recent.getByRole('link')).toHaveCount(1);
  await recent.getByRole('button', { name: 'Vaciar lista' }).click();
  await expect(recent.getByText(/Aquí aparecerán/)).toBeVisible();
  await expect(table.getByRole('link', { name: 'FV-2026-000001' })).toBeVisible();
});

test('consulta las facturas de venta, abre el panel y descarga el PDF (API simulada)', async ({
  page,
}) => {
  const seen: string[] = [];
  await mockSales(page, seen);

  await page.setViewportSize({ width: 1720, height: 940 });
  await page.goto('/sales-invoices');
  await expect(page.getByRole('heading', { level: 1, name: 'Facturas de venta' })).toBeVisible();
  await expect(page.getByText('2 facturas.')).toBeVisible();
  const table = page.getByRole('table', { name: 'Facturas de venta' });
  await expect(table.getByRole('link', { name: 'Borrador n.º 501' })).toBeVisible();
  await expect(table.getByText('1.837.500')).toBeVisible();
  expect((await table.locator('..').boundingBox())?.width).toBeGreaterThan(1250);
  await table.screenshot({ path: test.info().outputPath('ventas-ancho.png') });

  // Filtro de estado: se envía al servidor.
  await page.getByLabel('Estado').selectOption({ label: 'Emitidas' });
  await expect(page.getByText('1 factura.')).toBeVisible();
  expect(seen).toContain('/api/invoicing/invoices/?status=issued&page=1');

  // Abrir desde la fila: panel con `?invoice=`, aviso de entrega neutro e idioma.
  await table.getByRole('link', { name: 'FV-2026-000001' }).click();
  const panel = page.getByRole('dialog', { name: 'Factura de venta FV-2026-000001' });
  await expect(panel).toBeVisible();
  await expect(page).toHaveURL(/\/sales-invoices\?invoice=500$/);
  await expect(panel.getByText(/han pasado 20 días, más de los 15/)).toBeVisible();
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await expect(panel.getByText('Idioma del PDF: Español / Francés')).toBeVisible();
  await expect(panel.getByText('Total de la factura (XAF)')).toBeVisible();

  // PDF: nombre del servidor y aviso de los datos del cliente que faltan.
  const download = page.waitForEvent('download');
  await panel.getByRole('button', { name: 'Descargar PDF' }).click();
  expect((await download).suggestedFilename()).toBe('FV-2026-000001.pdf');
  await expect(
    panel.getByText(/En el PDF faltan datos del cliente: NIF y dirección/),
  ).toBeVisible();

  // Atrás cierra el panel y vuelve a la lista con el filtro.
  await page.goBack();
  await expect(panel).toBeHidden();
  await expect(page).toHaveURL(/\/sales-invoices$/);
  await expect(page.getByLabel('Estado')).toHaveValue('issued');
  await expect(table.getByRole('link', { name: 'FV-2026-000001' })).toBeFocused();
});

test('la dirección antigua de un borrador abre el panel con sus acciones', async ({ page }) => {
  const seen: string[] = [];
  await mockSales(page, seen);
  await page.goto('/sales-invoices/501');
  const panel = page.getByRole('dialog', { name: 'Borrador de factura de venta' });
  await expect(panel).toBeVisible();
  await expect(page).toHaveURL(/\/sales-invoices\?invoice=501$/);
  await expect(
    panel.getByText('Este borrador todavía no tiene número ni asiento: los recibe al emitirlo.'),
  ).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Emitir factura' })).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Editar borrador' })).toBeVisible();
  await expect(panel.getByText(/falta la fecha de entrega del bien/)).toBeVisible();
  await panel.getByRole('button', { name: 'Cerrar la factura' }).click();
  await expect(panel).toBeHidden();
  await expect(page).toHaveURL(/\/sales-invoices$/);
});

test('crea un borrador de venta desde «Agregar factura» y lo emite (API simulada)', async ({
  page,
}) => {
  await page.addInitScript(() => localStorage.setItem('ohadaerp.theme', 'dark'));
  type Body = {
    customer: number;
    delivery_date?: string;
    language?: string;
    lines: { description: string; quantity: string; unit_price: string; account?: number }[];
  };
  let invoice: Record<string, unknown> | null = null;
  let createBody: Body | null = null;
  const keys: { create?: string; issue: string[] } = { issue: [] };
  const issueBodies: unknown[] = [];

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
      if (pathname === '/api/parties/') return route.fulfill({ json: page1([CUSTOMER]) });
      if (pathname === '/api/invoicing/settings/') return route.fulfill({ json: SETTINGS });
      if (pathname === '/api/invoicing/invoices/' && request.method() === 'POST') {
        keys.create = request.headers()['idempotency-key'];
        createBody = request.postDataJSON() as Body;
        const body = createBody;
        invoice = detail(
          { ...draftSummary, id: 61, version: 1, customer: 9, total: '150000' },
          {
            delivery_date: body.delivery_date ?? null,
            delivery_notice: null,
            language: body.language ?? 'es',
            lines: body.lines.map((item, index) => ({
              line_no: index + 1,
              description: item.description,
              quantity: item.quantity,
              unit_price: item.unit_price,
              discount_percent: '0',
              account: 12,
              account_code: '706',
              account_name: 'Prestaciones de servicios',
              amount: '150000',
            })),
          },
        );
        return route.fulfill({
          status: 201,
          json: { ...invoice, warnings: [], warning_codes: [] },
        });
      }
      if (pathname === '/api/invoicing/invoices/') {
        const rows = invoice ? [invoice] : [];
        return route.fulfill({ json: page1(rows) });
      }
      if (pathname === '/api/invoicing/invoices/61/issue/' && invoice) {
        expect(request.method()).toBe('POST');
        issueBodies.push(request.postDataJSON());
        keys.issue.push(request.headers()['idempotency-key'] ?? '');
        invoice = {
          ...invoice,
          version: 2,
          status: 'issued',
          number: 'FV-2026-000004',
          issue_date: '2026-12-17',
          due_date: '2027-01-16',
          customer_data_is_snapshot: true,
          journal_entry: 91,
          journal_entry_number: 'VE-2026-000004',
          issued_at: '2026-12-17T10:00:00Z',
          issued_by_email: 'e2e@example.com',
          fiscal_year: 1,
        };
        return route.fulfill({
          json: {
            ...invoice,
            warnings: ['Esta factura no incluye el IVA (servidor).'],
            warning_codes: ['vat_not_included'],
          },
        });
      }
      if (pathname === '/api/invoicing/invoices/61/' && invoice) {
        return route.fulfill({ json: invoice });
      }
      return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
    },
  );

  await page.goto('/sales-invoices');
  await expect(page.getByRole('heading', { level: 1, name: 'Facturas de venta' })).toBeVisible();
  // Menú «Agregar factura» de la barra superior: la venta ya está activa.
  // exact: la lista de ventas tiene además el botón «Nueva factura de venta».
  await page.getByRole('button', { name: 'Agregar factura', exact: true }).click();
  const menu = page.getByRole('menu', { name: 'Agregar factura' });
  await expect(menu.getByText('Próximamente')).toHaveCount(0);
  await menu.getByRole('menuitem', { name: 'Factura de venta' }).click();
  await expect(page).toHaveURL(/\/sales-invoices\/new$/);
  await expect(
    page.getByRole('heading', { level: 1, name: 'Nueva factura de venta' }),
  ).toBeVisible();

  const customer = page.getByRole('combobox', { name: 'Cliente' });
  await customer.fill('Constru');
  await page.getByRole('option', { name: /Construcciones Malabo SA/ }).click();
  await page.getByLabel('Fecha de entrega').fill('15/12/2026');
  await page.getByLabel('Idioma del documento').selectOption({ label: 'Español / Francés' });
  await page.getByLabel('Descripción de la línea 1').fill('Consultoría de obra');
  await page.getByLabel('Cantidad de la línea 1').fill('3');
  await page.getByLabel('Precio unitario de la línea 1').fill('50000');
  await expect(page.getByText('150.000').first()).toBeVisible();

  await page.keyboard.press('Control+s');
  const draftPanel = page.getByRole('dialog', { name: 'Borrador de factura de venta' });
  const saved = draftPanel.getByText('Borrador guardado.');
  await expect(saved).toBeVisible();
  await expect(saved).toHaveCSS('color', 'rgb(88, 185, 154)');
  await expect(saved.locator('svg')).toBeVisible();
  await expect(draftPanel.getByText(/Este borrador todavía no tiene número/)).not.toHaveCSS(
    'color',
    'rgb(88, 185, 154)',
  );
  await expect(page).toHaveURL(/\/sales-invoices\?invoice=61$/);
  expect(keys.create).toBeTruthy();
  expect(createBody).toEqual({
    customer: 9,
    delivery_date: '2026-12-15',
    language: 'fr',
    lines: [{ description: 'Consultoría de obra', quantity: '3', unit_price: '50000' }],
  });

  // Emitir: confirmación irreversible con el asiento (411 al Debe, 706 al Haber).
  await draftPanel.getByRole('button', { name: 'Emitir factura' }).click();
  const dialog = page.getByRole('dialog', { name: 'Emitir la factura de venta' });
  await expect(dialog.getByText(/Emitir no se puede deshacer/)).toBeVisible();
  await expect(dialog.getByText('Debe y Haber cuadran.')).toBeVisible();
  await expect(dialog.getByRole('table').getByText('411')).toBeVisible();
  await expect(dialog.getByRole('table').getByText('706')).toBeVisible();
  await dialog.getByRole('button', { name: 'Emitir factura' }).dblclick();

  const issued = page.getByRole('dialog', { name: 'Factura de venta FV-2026-000004' });
  await expect(issued).toBeVisible();
  await expect(issued.getByText('Factura emitida con el número FV-2026-000004.')).toBeVisible();
  await expect(issued.getByText('Factura emitida con el número FV-2026-000004.')).toHaveCSS(
    'color',
    'rgb(88, 185, 154)',
  );
  await expect(issued.getByText(/^Esta factura no incluye el IVA/)).toBeVisible();
  await expect(issued.getByRole('alert')).toHaveCount(0);
  await expect(issued.getByRole('link', { name: 'VE-2026-000004' })).toBeVisible();
  // Una sola emisión, con la versión que se veía y clave.
  expect(keys.issue).toHaveLength(1);
  expect(keys.issue[0]).toBeTruthy();
  expect(issueBodies).toEqual([{ expected_version: 1 }]);
});

test('ataque: la emisión que recibe un 503 se reintenta con la misma clave y numera una sola vez', async ({
  page,
}) => {
  let invoice: Record<string, unknown> = { ...DRAFT };
  const keys: string[] = [];
  const bodies: string[] = [];
  let issues = 0;
  await page.route(
    (url) => url.pathname.startsWith('/api/invoicing/') || url.pathname.startsWith('/api/parties/'),
    async (route) => {
      if (outside(route)) {
        return route.fulfill({ status: 400, json: { detail: 'Petición fuera del subdominio.' } });
      }
      const request = route.request();
      const { pathname } = new URL(request.url());
      if (pathname === '/api/parties/') return route.fulfill({ json: page1([]) });
      if (pathname === '/api/invoicing/settings/') return route.fulfill({ json: SETTINGS });
      if (pathname === '/api/invoicing/invoices/') return route.fulfill({ json: page1([invoice]) });
      if (pathname === '/api/invoicing/invoices/501/') return route.fulfill({ json: invoice });
      if (pathname === '/api/invoicing/invoices/501/issue/') {
        keys.push(request.headers()['idempotency-key'] ?? '');
        bodies.push(request.postData() ?? '');
        if (keys.length === 1) {
          return route.fulfill({ status: 503, json: { detail: 'Servicio no disponible.' } });
        }
        // Idempotencia: la misma clave devuelve la misma emisión.
        if (new Set(keys).size === 1 && issues === 0) {
          issues += 1;
          invoice = {
            ...invoice,
            version: 3,
            status: 'issued',
            number: 'FV-2026-000002',
            issue_date: '2026-12-17',
            due_date: '2027-01-16',
            customer_data_is_snapshot: true,
            journal_entry: 92,
            journal_entry_number: 'VE-2026-000002',
            issued_at: '2026-12-17T10:00:00Z',
            issued_by_email: 'e2e@example.com',
            fiscal_year: 1,
          };
        }
        return route.fulfill({ json: { ...invoice, warnings: [], warning_codes: [] } });
      }
      return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
    },
  );

  await page.goto('/sales-invoices?invoice=501');
  const panel = page.getByRole('dialog', { name: 'Borrador de factura de venta' });
  await panel.getByRole('button', { name: 'Emitir factura' }).click();
  const dialog = page.getByRole('dialog', { name: 'Emitir la factura de venta' });
  await expect(dialog.getByText('Debe y Haber cuadran.')).toBeVisible();
  await dialog.getByRole('button', { name: 'Emitir factura' }).click();
  await expect(dialog.getByText(/No ha llegado una respuesta clara del servidor/)).toBeVisible();
  await dialog.getByRole('button', { name: 'Emitir factura' }).click();
  const issued = page.getByRole('dialog', { name: 'Factura de venta FV-2026-000002' });
  await expect(issued.getByText('Factura emitida con el número FV-2026-000002.')).toBeVisible();
  expect(keys).toHaveLength(2);
  expect(keys[1]).toBe(keys[0]);
  // El reintento repite exactamente el cuerpo (misma versión).
  expect(bodies).toEqual(['{"expected_version":2}', '{"expected_version":2}']);
  expect(issues).toBe(1);
});

test('conflicto: otra persona cambió el borrador; al guardar se avisa y «Recargar» trae su versión', async ({
  page,
}) => {
  let invoice: Record<string, unknown> = { ...DRAFT };
  const editBodies: unknown[] = [];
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
      if (pathname === '/api/parties/') return route.fulfill({ json: page1([CUSTOMER]) });
      if (pathname === '/api/invoicing/settings/') return route.fulfill({ json: SETTINGS });
      if (pathname === '/api/invoicing/invoices/') return route.fulfill({ json: page1([invoice]) });
      if (pathname === '/api/invoicing/invoices/501/') return route.fulfill({ json: invoice });
      if (pathname === '/api/invoicing/invoices/501/edit-lock/')
        return route.fulfill({ json: { ttl: 120 } });
      if (pathname === '/api/invoicing/invoices/501/edit/') {
        expect(request.method()).toBe('POST');
        editBodies.push(request.postDataJSON());
        // Otra persona guardó antes: el servidor ya tiene la versión 3.
        invoice = {
          ...invoice,
          version: 3,
          lines: [{ ...line('25000'), description: 'Cambiado por otra persona' }],
        };
        return route.fulfill({
          status: 409,
          json: {
            detail:
              'La factura ha cambiado desde que la abriste (otra persona la ha modificado). ' +
              'Vuelve a cargarla, revisa los cambios e inténtalo de nuevo.',
            code: 'version_conflict',
            field: 'expected_version',
            current_version: 3,
          },
        });
      }
      return route.fulfill({ status: 404, json: { detail: 'No encontrado.' } });
    },
  );

  await page.goto('/sales-invoices/501/edit');
  await expect(
    page.getByRole('heading', { level: 1, name: 'Editar borrador de factura de venta' }),
  ).toBeVisible();
  const description = page.getByLabel('Descripción de la línea 1');
  await expect(description).toHaveValue('Consultoría de obra');
  await description.fill('Consultoría y dirección de obra');
  await page.getByRole('button', { name: 'Guardar borrador' }).click();

  const notice = page
    .getByRole('alert')
    .filter({ hasText: 'Otra persona ha modificado este borrador mientras lo tenías abierto.' });
  await expect(notice).toBeVisible();
  await expect(notice.getByText(/Tus cambios no se han guardado/)).toBeVisible();
  // Lo escrito no se pierde en silencio y no se reintenta solo.
  await expect(description).toHaveValue('Consultoría y dirección de obra');
  expect(editBodies).toHaveLength(1);
  expect(editBodies[0]).toMatchObject({ expected_version: 2 });

  await notice.getByRole('button', { name: 'Recargar' }).click();
  await expect(description).toHaveValue('Cambiado por otra persona');
  await expect(notice).toBeHidden();
  expect(editBodies).toHaveLength(1);
});

test('ataque: el rol consulta no puede crear ni editar aunque escriba la dirección', async ({
  page,
}) => {
  const seen: string[] = [];
  await mockSales(page, seen);
  await page.route('**/api/me/', (route) =>
    route.fulfill({ status: 200, json: { ...ME_BODY, role: 'viewer' } }),
  );
  for (const path of ['/sales-invoices/new', '/sales-invoices/501/edit']) {
    await page.goto(path);
    await expect(
      page.getByText('Tu rol solo permite consultar las facturas de venta.'),
    ).toBeVisible();
    await expect(page.getByRole('button', { name: 'Guardar borrador' })).toHaveCount(0);
    await page.keyboard.press('Control+s');
  }
  await page.goto('/sales-invoices?invoice=501');
  const panel = page.getByRole('dialog', { name: 'Borrador de factura de venta' });
  await expect(panel.getByRole('button', { name: 'Descargar PDF' })).toBeVisible();
  await expect(panel.getByRole('button', { name: /Editar|Emitir|Borrar/ })).toHaveCount(0);
  // mockSales falla si llega cualquier petición que no sea GET.
});
