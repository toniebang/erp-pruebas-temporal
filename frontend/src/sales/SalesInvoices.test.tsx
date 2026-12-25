/**
 * Lista de facturas de venta (F6, parte 1, solo consulta): columnas, filtros que admite
 * el backend (estado, cliente, periodo de emisión), paginación, estado vacío, errores,
 * roles (el lector también la ve), aislamiento (todo va al subdominio de la empresa) e
 * idiomas.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { hostFor, json, type RecordedRequest } from '../test/fakeApi';
import { issuedSale, renderSales, salesWorld } from '../test/salesFixtures';

const LIST = '/api/invoicing/invoices/';

const listCalls = (requests: RecordedRequest[]) =>
  requests.filter((r) => r.url.split('?')[0] === LIST);
const lastQuery = (requests: RecordedRequest[]) =>
  Object.fromEntries(new URLSearchParams(listCalls(requests).at(-1)?.url.split('?')[1] ?? ''));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('Facturas de venta: lista', () => {
  it('muestra número (o «Borrador»), fecha, cliente, estado y total del servidor', async () => {
    const view = renderSales(salesWorld(), '/sales-invoices');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Facturas de venta' }),
    ).toBeVisible();
    const table = await screen.findByRole('table', { name: 'Facturas de venta' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(within(table).getByRole('columnheader', { name: 'Hora' })).toBeVisible();
    expect(within(table).getByRole('columnheader', { name: 'Registrado por' })).toBeVisible();
    expect(within(rows[0] ?? table).getByText('10:00')).toBeVisible();
    // Borrador sin fecha primero; luego por fecha de emisión descendente.
    expect(rows.map((row) => within(row).getAllByRole('cell')[0]?.textContent)).toEqual([
      'Borrador n.º 501',
      'FV-2026-000002',
      'FV-2026-000001',
    ]);
    const issued = rows[2];
    expect(issued).toBeDefined();
    if (!issued) return;
    expect(within(issued).getByText('20/11/2026')).toBeInTheDocument();
    expect(within(issued).getByText('11:00')).toBeVisible();
    expect(within(issued).getByText('ana@example.com')).toBeVisible();
    expect(within(issued).getByText('Construcciones Malabo SA')).toBeInTheDocument();
    expect(within(issued).getByText('Emitida')).toBeInTheDocument();
    expect(within(issued).getByText('1.837.500')).toBeInTheDocument();
    expect(within(rows[0] ?? table).getByText('Sin indicar')).toBeInTheDocument();
    expect(screen.getByText('3 facturas.')).toBeInTheDocument();
    expect(lastQuery(view.requests)).toEqual({ page: '1' });
  });

  it('el menú lleva a la lista y ya no muestra «Próximamente»', async () => {
    renderSales(salesWorld(), '/sales-invoices');
    await screen.findByRole('table', { name: 'Facturas de venta' });
    expect(screen.queryByText('Próximamente', { selector: 'h1 ~ *' })).toBeNull();
    expect(screen.getByRole('link', { name: 'Facturas de venta' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('el importe enorme se muestra sin pérdida', async () => {
    const big = '123456789012345678901';
    renderSales(
      salesWorld({ invoices: [issuedSale({ total: big, lines: [] })] }),
      '/sales-invoices',
    );
    expect(await screen.findByText('123.456.789.012.345.678.901')).toBeInTheDocument();
  });

  it('estado vacío sin filtros', async () => {
    renderSales(salesWorld({ invoices: [] }), '/sales-invoices');
    expect(
      await screen.findByRole('heading', { name: 'Todavía no hay facturas de venta' }),
    ).toBeInTheDocument();
  });

  it('error del servidor: aviso con «Reintentar»', async () => {
    renderSales(salesWorld(), '/sales-invoices', '1', {
      '/invoicing/invoices/': () => json({ detail: 'Error' }, 500),
    });
    expect(
      await screen.findByText('No se han podido cargar las facturas de venta.'),
    ).toBeInTheDocument();
  });

  it('una respuesta malformada no se muestra: error de carga', async () => {
    renderSales(salesWorld(), '/sales-invoices', '1', {
      '/invoicing/invoices/': () =>
        json({
          count: 1,
          next: null,
          previous: null,
          results: [{ ...issuedSale(), number: null }],
        }),
    });
    expect(
      await screen.findByText('No se han podido cargar las facturas de venta.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Facturas de venta' })).toBeNull();
  });
});

describe('Facturas de venta: filtros y paginación', () => {
  it('filtra por estado y lo envía al servidor', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices');
    await screen.findByRole('table', { name: 'Facturas de venta' });
    await user.selectOptions(screen.getByLabelText('Estado'), 'Borradores');
    await screen.findByText('1 factura.');
    expect(lastQuery(view.requests)).toEqual({ status: 'draft', page: '1' });
    expect(screen.queryByRole('link', { name: 'FV-2026-000001' })).toBeNull();
    await user.selectOptions(screen.getByLabelText('Estado'), 'Emitidas');
    await screen.findByText('2 facturas.');
    expect(lastQuery(view.requests)).toEqual({ status: 'issued', page: '1' });
  });

  it('filtra por cliente (solo terceros clientes) y se puede quitar', async () => {
    const user = userEvent.setup();
    const view = renderSales(
      salesWorld({
        invoices: [
          issuedSale(),
          issuedSale({
            id: 503,
            customer: 3,
            number: 'FV-2026-000003',
            journal_entry: 79,
            journal_entry_number: 'VE-2026-000003',
            customer_name: 'Eyang Obiang, Pedro',
          }),
        ],
      }),
      '/sales-invoices',
    );
    await screen.findByText('2 facturas.');
    const picker = screen.getByRole('combobox', { name: 'Cliente' });
    await user.type(picker, 'Constru');
    await user.click(await screen.findByRole('option', { name: /Construcciones Malabo SA/ }));
    await screen.findByText('1 factura.');
    expect(lastQuery(view.requests)).toEqual({ customer: '1', page: '1' });
    const partyCalls = view.requests.filter((r) => r.url.startsWith('/api/parties/'));
    expect(partyCalls.length).toBeGreaterThan(0);
    for (const call of partyCalls) expect(call.url).toContain('is_customer=true');
    await user.click(screen.getByRole('button', { name: 'Quitar el cliente' }));
    // Sin filtro vuelve la lista completa (de la caché: ya se había pedido).
    await screen.findByText('2 facturas.');
    expect(screen.getByRole('combobox', { name: 'Cliente' })).toHaveValue('');
  });

  it('filtra por periodo de emisión con el filtro de periodo', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices');
    await screen.findByText('3 facturas.');
    await user.type(screen.getByLabelText('Desde'), '01/12/2026');
    await user.type(screen.getByLabelText('Hasta'), '31/12/2026');
    await user.click(screen.getByRole('button', { name: 'Ver periodo' }));
    await screen.findByText('1 factura.');
    expect(lastQuery(view.requests)).toEqual({
      date_from: '2026-12-01',
      date_to: '2026-12-31',
      page: '1',
    });
    expect(screen.getByRole('link', { name: 'FV-2026-000002' })).toBeInTheDocument();
  });

  it('pagina con el servidor y vuelve a la primera al filtrar', async () => {
    const user = userEvent.setup();
    const invoices = Array.from({ length: 60 }, (_, index) =>
      issuedSale({
        id: 1000 + index,
        number: `FV-2026-${String(index + 1).padStart(6, '0')}`,
        journal_entry: 2000 + index,
        journal_entry_number: `VE-2026-${String(index + 1).padStart(6, '0')}`,
        issue_date: `2026-11-${String((index % 28) + 1).padStart(2, '0')}`,
      }),
    );
    const view = renderSales(salesWorld({ invoices }), '/sales-invoices');
    await screen.findByText('60 facturas.');
    const pager = screen.getByRole('navigation', {
      name: 'Páginas de la lista de facturas de venta',
    });
    expect(within(pager).getByText('Página 1 de 2')).toBeInTheDocument();
    await user.click(within(pager).getByRole('button', { name: 'Página siguiente' }));
    await waitFor(() => expect(lastQuery(view.requests)).toEqual({ page: '2' }));
    await within(pager).findByText('Página 2 de 2');
    expect(within(screen.getByRole('table')).getAllByRole('row')).toHaveLength(11);
    await user.selectOptions(screen.getByLabelText('Estado'), 'Emitidas');
    await waitFor(() => expect(lastQuery(view.requests)).toEqual({ status: 'issued', page: '1' }));
  });
});

describe('Facturas de venta: roles y aislamiento', () => {
  it('el lector (consulta) ve la lista', async () => {
    renderSales(salesWorld(), '/sales-invoices', '2');
    expect(await screen.findByRole('link', { name: 'FV-2026-000001' })).toBeInTheDocument();
    expect(screen.getByText('3 facturas.')).toBeInTheDocument();
  });

  it('todas las peticiones van a la API relativa del subdominio, sin X-Company', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices', '3');
    await user.click(await screen.findByRole('link', { name: 'FV-2026-000001' }));
    await screen.findByRole('dialog', { name: 'Factura de venta FV-2026-000001' });
    expect(view.requests.length).toBeGreaterThan(0);
    for (const request of view.requests) {
      expect(request.url.startsWith('/api/'), request.url).toBe(true);
      expect(request.headers).not.toHaveProperty('x-company');
      expect(request.host).toBe(hostFor('3'));
    }
  });
});

describe('Facturas de venta: idiomas', () => {
  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    renderSales(salesWorld(), '/sales-invoices');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Factures de vente' }),
    ).toBeVisible();
    expect(await screen.findByRole('link', { name: 'Brouillon n° 501' })).toBeInTheDocument();
    expect(screen.getAllByText('Émise').length).toBeGreaterThan(0);
  });

  it('en inglés', async () => {
    await i18n.changeLanguage('en');
    renderSales(salesWorld(), '/sales-invoices');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sales invoices' })).toBeVisible();
    expect(await screen.findByRole('link', { name: 'Draft no. 501' })).toBeInTheDocument();
  });
});
