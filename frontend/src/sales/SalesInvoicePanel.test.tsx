/**
 * Panel lateral de la factura de venta (solo lectura): se abre sobre la lista con
 * `?invoice=`, Atrás y Esc lo cierran devolviendo el foco a la fila, muestra fechas
 * (también la de entrega), líneas, total, idioma del documento y el aviso de entrega
 * (neutro, nunca en rojo), descarga el PDF con la sesión y avisa de los datos que
 * faltan. La dirección antigua `/sales-invoices/<id>` redirige al panel.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { json, type RecordedRequest } from '../test/fakeApi';
import { renderSales, salesWorld } from '../test/salesFixtures';

const PDF = (id: string) => `/api/invoicing/invoices/${id}/pdf/`;
const DRAFT = 'Borrador de factura de venta';
const ISSUED = 'Factura de venta FV-2026-000001';
const LATE = 'Factura de venta FV-2026-000002';

const calls = (requests: RecordedRequest[], path: string) =>
  requests.filter((r) => r.url.split('?')[0] === path);

let saved: { name: string; href: string }[] = [];
const create = vi.fn(() => 'blob:pdf-1');
const revoke = vi.fn();

beforeEach(() => {
  saved = [];
  create.mockClear();
  revoke.mockClear();
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-17T10:00:00Z'));
  Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    if (this.download) saved.push({ name: this.download, href: this.href });
  });
});

afterEach(async () => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

async function openFromList(name: string, title: string, company: '1' | '2' | '3' = '1') {
  const user = userEvent.setup();
  const view = renderSales(salesWorld(), '/sales-invoices', company);
  const row = await screen.findByRole('link', { name });
  await user.click(row);
  const panel = await screen.findByRole('dialog', { name: title });
  return { user, view, row, panel };
}

describe('Panel de la factura de venta: abrir y cerrar', () => {
  it('se abre sobre la lista con `?invoice=` y el foco en «Cerrar»', async () => {
    const { view, panel } = await openFromList('FV-2026-000001', ISSUED);
    expect(view.currentUrl()).toBe('/sales-invoices?invoice=500');
    expect(screen.getByRole('heading', { level: 1, name: 'Facturas de venta' })).toBeVisible();
    expect(panel).toHaveAttribute('aria-modal', 'true');
    expect(within(panel).getByRole('button', { name: 'Cerrar la factura' })).toHaveFocus();
  });

  it('los enlaces de las filas llevan a la lista con `?invoice=`', async () => {
    renderSales(salesWorld(), '/sales-invoices');
    expect(await screen.findByRole('link', { name: 'Borrador n.º 501' })).toHaveAttribute(
      'href',
      '/sales-invoices?invoice=501',
    );
  });

  it('Atrás del navegador lo cierra y el foco vuelve a la fila', async () => {
    const { view, row } = await openFromList('FV-2026-000001', ISSUED);
    await view.goBack();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/sales-invoices');
    expect(row).toHaveFocus();
  });

  it('Esc lo cierra, conserva los filtros y devuelve el foco a la fila', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices');
    await screen.findByText('3 facturas.');
    await user.selectOptions(screen.getByLabelText('Estado'), 'Emitidas');
    await screen.findByText('2 facturas.');
    const row = screen.getByRole('link', { name: 'FV-2026-000002' });
    await user.click(row);
    await screen.findByRole('dialog', { name: LATE });
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/sales-invoices');
    expect(screen.getByLabelText('Estado')).toHaveValue('issued');
    expect(row).toHaveFocus();
  });

  it('un enlace directo abre el panel; cerrar quita el parámetro sin volver atrás', async () => {
    const user = userEvent.setup();
    const view = renderSales(salesWorld(), '/sales-invoices?invoice=500');
    const panel = await screen.findByRole('dialog', { name: ISSUED });
    await screen.findByRole('link', { name: 'FV-2026-000001' });
    await user.click(within(panel).getByRole('button', { name: 'Cerrar la factura' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/sales-invoices');
  });

  it('la dirección antigua `/sales-invoices/501` (tareas de cierre) redirige al panel', async () => {
    const view = renderSales(salesWorld(), '/sales-invoices/501');
    await screen.findByRole('dialog', { name: DRAFT });
    expect(view.currentUrl()).toBe('/sales-invoices?invoice=501');
  });

  it('un id no válido: el panel dice que no existe, sin pedir nada', async () => {
    const view = renderSales(salesWorld(), '/sales-invoices?invoice=abc');
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta' });
    expect(
      within(panel).getByText('Esta factura de venta no existe o no es de esta empresa.'),
    ).toBeInTheDocument();
    expect(view.requests.some((r) => r.url.includes('/invoices/abc'))).toBe(false);
  });

  it('una factura de otra empresa o inexistente: error dentro del panel', async () => {
    renderSales(salesWorld(), '/sales-invoices?invoice=999');
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta' });
    expect(
      await within(panel).findByText('No se ha podido cargar la factura de venta.'),
    ).toBeInTheDocument();
  });

  it('un detalle malformado (total distinto de las líneas) no se muestra', async () => {
    renderSales(salesWorld(), '/sales-invoices?invoice=500', '1', {
      '/invoicing/invoices/500/': () =>
        json({ ...salesWorld().sales.invoices.get('1')?.[0], total: '1' }),
    });
    const panel = await screen.findByRole('dialog', { name: 'Factura de venta' });
    expect(
      await within(panel).findByText('No se ha podido cargar la factura de venta.'),
    ).toBeInTheDocument();
    expect(within(panel).queryByRole('table')).toBeNull();
  });
});

describe('Panel de la factura de venta: contenido', () => {
  it('emitida: número, estado, cliente, fechas (también entrega), líneas, total e idioma', async () => {
    const { panel } = await openFromList('FV-2026-000001', ISSUED);
    expect(within(panel).getByText('Emitida')).toBeInTheDocument();
    const item = (label: string) =>
      within(panel).getByText(label, { selector: 'dt' }).nextElementSibling?.textContent;
    expect(item('Número')).toBe('FV-2026-000001');
    expect(item('Fecha de emisión')).toBe('20/11/2026');
    expect(item('Vencimiento')).toBe('20/12/2026');
    expect(item('Fecha de entrega')).toBe('20/11/2026');
    expect(item('Idioma del documento')).toBe('Español');
    expect(item('Asiento')).toBe('VE-2026-000001');
    expect(within(panel).getByRole('link', { name: 'VE-2026-000001' })).toHaveAttribute(
      'href',
      '/entries/77',
    );
    const lines = within(panel).getByRole('table', { name: 'Líneas de la factura' });
    expect(within(lines).getByText('Total de la factura (XAF)')).toBeInTheDocument();
    expect(within(lines).getAllByText('1.837.500').length).toBeGreaterThan(0);
    // Sin aviso de entrega (entregada el mismo día).
    expect(within(panel).queryByText('Fecha de entrega:')).toBeNull();
    expect(within(panel).getByText('Idioma del PDF: Español')).toBeInTheDocument();
  });

  it('borrador: nota de que el número y el asiento llegan al emitir, fechas pendientes e idioma bilingüe', async () => {
    const { panel } = await openFromList('Borrador n.º 501', DRAFT);
    expect(within(panel).getByText('Borrador')).toBeInTheDocument();
    expect(
      within(panel).getByText(
        'Este borrador todavía no tiene número ni asiento: los recibe al emitirlo.',
      ),
    ).toBeInTheDocument();
    expect(within(panel).getByText('Se asigna al emitir')).toBeInTheDocument();
    expect(within(panel).getByText('Al emitir (hoy, si no se indica)')).toBeInTheDocument();
    expect(within(panel).getAllByText('Español / Francés').length).toBeGreaterThan(0);
  });

  it('aviso de fecha de entrega que falta: neutro (no es alerta ni error)', async () => {
    const { panel } = await openFromList('Borrador n.º 501', DRAFT);
    const notice = within(panel).getByText(/falta la fecha de entrega del bien/);
    const block = notice.closest('[role]');
    expect(block).toHaveAttribute('role', 'status');
    expect(block?.className).not.toMatch(/error|warning/);
    expect(within(panel).queryByRole('alert')).toBeNull();
  });

  it('aviso de factura tardía con los días y el plazo', async () => {
    const { panel } = await openFromList('FV-2026-000002', LATE);
    expect(
      within(panel).getByText(
        /entre la entrega \(11\/11\/2026\) y la fecha de la factura han pasado 20 días, más de los 15/,
      ),
    ).toBeInTheDocument();
    expect(within(panel).queryByRole('alert')).toBeNull();
    expect(within(panel).getByText('Idioma del PDF: Español / Inglés')).toBeInTheDocument();
  });
});

describe('Panel de la factura de venta: PDF', () => {
  it('descarga con la sesión y el nombre del servidor, sin avisos si no faltan datos', async () => {
    const { user, view, panel } = await openFromList('FV-2026-000001', ISSUED);
    await user.click(within(panel).getByRole('button', { name: 'Descargar PDF' }));
    await waitFor(() =>
      expect(saved).toEqual([{ name: 'FV-2026-000001.pdf', href: 'blob:pdf-1' }]),
    );
    const [request] = calls(view.requests, PDF('500'));
    expect(request?.url).toBe(PDF('500'));
    expect(request?.headers['authorization']).toBe('Bearer R1');
    expect(within(panel).getByText('PDF descargado: FV-2026-000001.pdf.')).toBeInTheDocument();
    expect(within(panel).queryByText(/faltan datos/)).toBeNull();
    expect(within(panel).queryByRole('note')).toBeNull();
  });

  it('con `X-Customer-Data-Missing` en un borrador: avisa de lo que falta y cómo arreglarlo', async () => {
    const world = salesWorld();
    world.sales.pdfs.set('1:501', { missingCustomer: 'tax_id,address' });
    const user = userEvent.setup();
    renderSales(world, '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    await user.click(await within(panel).findByRole('button', { name: 'Descargar PDF' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.name).toBe('borrador-501.pdf');
    expect(
      await within(panel).findByText(
        'Al cliente le faltan datos que la factura debe llevar: NIF y dirección. Complétalos en la ficha del cliente antes de emitir.',
      ),
    ).toBeInTheDocument();
  });

  it('en una emitida, el aviso explica que la factura conserva los datos; también el emisor', async () => {
    const world = salesWorld();
    world.sales.pdfs.set('1:500', { missingCustomer: 'address,raro', missingIssuer: 'tax_id' });
    const user = userEvent.setup();
    renderSales(world, '/sales-invoices?invoice=500');
    const panel = await screen.findByRole('dialog', { name: ISSUED });
    await user.click(await within(panel).findByRole('button', { name: 'Descargar PDF' }));
    expect(
      await within(panel).findByText(
        'En el PDF faltan datos del cliente: dirección y otros datos. La factura emitida conserva los datos que tenía el cliente al emitirla.',
      ),
    ).toBeInTheDocument();
    expect(
      within(panel).getByText(/En el PDF faltan datos fiscales de la empresa: NIF\./),
    ).toBeInTheDocument();
  });

  it('error al descargar: aviso con el motivo y sin guardar nada', async () => {
    const user = userEvent.setup();
    renderSales(salesWorld(), '/sales-invoices?invoice=500', '1', {
      '/invoicing/invoices/500/pdf/': () => json({ detail: 'Demasiadas peticiones.' }, 429),
    });
    const panel = await screen.findByRole('dialog', { name: ISSUED });
    await user.click(await within(panel).findByRole('button', { name: 'Descargar PDF' }));
    expect(
      await within(panel).findByText(/Se han pedido demasiados PDF en poco tiempo/),
    ).toBeInTheDocument();
    expect(saved).toHaveLength(0);
  });

  it('un nombre de archivo raro del servidor se sustituye por uno seguro', async () => {
    const world = salesWorld();
    world.sales.pdfs.set('1:500', { filename: '../../evil.exe' });
    const user = userEvent.setup();
    renderSales(world, '/sales-invoices?invoice=500');
    const panel = await screen.findByRole('dialog', { name: ISSUED });
    await user.click(await within(panel).findByRole('button', { name: 'Descargar PDF' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.name).toBe('factura.pdf');
  });
});

describe('Panel de la factura de venta: roles', () => {
  it('el lector ve el detalle y descarga el PDF, sin datos internos', async () => {
    const { user, view, panel } = await openFromList('Borrador n.º 501', DRAFT, '2');
    expect(within(panel).getByRole('table', { name: 'Líneas de la factura' })).toBeInTheDocument();
    expect(within(panel).queryByText('Cliente preferente')).toBeNull();
    expect(within(panel).queryByText('Calle de la Independencia 4')).toBeNull();
    expect(within(panel).getByText(/Copia de consulta/)).toBeInTheDocument();
    await user.click(within(panel).getByRole('button', { name: 'Descargar PDF' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(calls(view.requests, PDF('501'))).toHaveLength(1);
  });

  it('el lector no ve datos internos aunque el servidor los envíe por error', async () => {
    const world = salesWorld();
    const serialize = world.sales.serialize.bind(world.sales);
    world.sales.serialize = (raw, _role, list) => serialize(raw, 'admin', list);
    renderSales(world, '/sales-invoices?invoice=501', '2');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    expect(within(panel).queryByText('Cliente preferente')).toBeNull();
    expect(within(panel).queryByText('Calle de la Independencia 4')).toBeNull();
  });

  it('el contador ve dirección, observaciones y quién la creó', async () => {
    renderSales(salesWorld(), '/sales-invoices?invoice=501', '3');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    expect(within(panel).getByText('Cliente preferente')).toBeInTheDocument();
    expect(within(panel).getByText('Calle de la Independencia 4')).toBeInTheDocument();
    expect(within(panel).queryByText(/Copia de consulta/)).toBeNull();
  });
});

describe('Panel de la factura de venta: idiomas', () => {
  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    renderSales(salesWorld(), '/sales-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: 'Brouillon de facture de vente' });
    expect(within(panel).getByRole('button', { name: 'Fermer la facture' })).toBeInTheDocument();
    expect(
      await within(panel).findByRole('button', { name: 'Télécharger le PDF' }),
    ).toBeInTheDocument();
    expect(within(panel).getAllByText('Espagnol / Français').length).toBeGreaterThan(0);
  });

  it('en inglés', async () => {
    await i18n.changeLanguage('en');
    renderSales(salesWorld(), '/sales-invoices?invoice=502');
    const panel = await screen.findByRole('dialog', { name: 'Sales invoice FV-2026-000002' });
    expect(await within(panel).findByText('PDF language: Spanish / English')).toBeInTheDocument();
  });
});
