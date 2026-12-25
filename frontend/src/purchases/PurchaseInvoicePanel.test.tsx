/**
 * Panel lateral de la factura de compra sobre la lista: se abre sin salir de la lista,
 * se refleja en la dirección (`?invoice=`), se cierra con Esc, el botón, el fondo o
 * Atrás devolviendo el foco a la fila, conserva los filtros y respeta el rol.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import type { RecordedRequest } from '../test/fakeApi';
import { purchasesWorld, renderPurchases } from '../test/purchaseFixtures';

const BASE = '/api/invoicing/purchase-invoices/';
const DRAFT = 'Borrador de factura de compra';
const REGISTERED = 'Factura de compra FC-2026-000001';

const calls = (requests: RecordedRequest[], method: string, path: string) =>
  requests.filter((r) => r.method === method && r.url.split('?')[0] === path);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-11T10:00:00Z'));
});

afterEach(async () => {
  vi.useRealTimers();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

async function openDraftFromList() {
  const user = userEvent.setup();
  const view = renderPurchases(purchasesWorld(), '/purchase-invoices');
  const row = await screen.findByRole('link', { name: 'DB-2026-77' });
  await user.click(row);
  const panel = await screen.findByRole('dialog', { name: DRAFT });
  return { user, view, row, panel };
}

describe('Panel de la factura: abrir desde la lista', () => {
  it('se abre sobre la lista, con la factura en la dirección y el foco en «Cerrar»', async () => {
    const { view, panel } = await openDraftFromList();
    expect(view.currentUrl()).toBe('/purchase-invoices?invoice=501');
    // La lista sigue montada detrás.
    expect(screen.getByRole('heading', { level: 1, name: 'Facturas de compra' })).toBeVisible();
    expect(panel).toHaveAttribute('aria-modal', 'true');
    expect(panel).toHaveAttribute('open');
    const close = within(panel).getByRole('button', { name: 'Cerrar la factura' });
    expect(close).toHaveFocus();
    // Cabecera: estado, número del proveedor y proveedor; contenido y totales del detalle.
    expect(within(panel).getByText('Borrador')).toBeInTheDocument();
    expect(within(panel).getAllByText('Distribuciones Bata SL').length).toBeGreaterThan(0);
    expect(within(panel).getByRole('table', { name: 'Líneas de la factura' })).toBeInTheDocument();
    expect(within(panel).getByText('Suma de las líneas')).toBeInTheDocument();
  });

  it('los enlaces de las filas llevan a la misma lista con `?invoice=`', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices');
    expect(await screen.findByRole('link', { name: 'DB-2026-77' })).toHaveAttribute(
      'href',
      '/purchase-invoices?invoice=501',
    );
  });

  it('desde el libro de recibidas conserva la pestaña al abrir y al cerrar', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices?tab=book');
    const table = await screen.findByRole('table', { name: /Facturas recibidas del/ });
    const row = within(table).getByRole('link', { name: 'FC-2026-000001' });
    await user.click(row);
    await screen.findByRole('dialog', { name: REGISTERED });
    expect(view.currentUrl()).toBe('/purchase-invoices?tab=book&invoice=500');
    await user.click(screen.getByRole('button', { name: 'Cerrar la factura' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/purchase-invoices?tab=book');
    expect(row).toHaveFocus();
  });

  it('los filtros de la lista se conservan al abrir y cerrar', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices');
    await screen.findByRole('link', { name: 'DB-2026-77' });
    await user.selectOptions(screen.getByLabelText('Estado'), 'Borradores');
    await waitFor(() =>
      expect(view.requests.some((r) => r.url.includes('status=draft'))).toBe(true),
    );
    await screen.findByText('1 factura.');
    await user.click(screen.getByRole('link', { name: 'DB-2026-77' }));
    await screen.findByRole('dialog', { name: DRAFT });
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.getByLabelText('Estado')).toHaveValue('draft');
    expect(screen.getByText('1 factura.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'DB-2026-10' })).toBeNull();
  });
});

describe('Panel de la factura: cerrar', () => {
  it('Esc lo cierra y el foco vuelve a la fila', async () => {
    const { user, view, row } = await openDraftFromList();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/purchase-invoices');
    expect(row).toHaveFocus();
  });

  it('el botón de cerrar lo cierra y el foco vuelve a la fila', async () => {
    const { user, view, row, panel } = await openDraftFromList();
    await user.click(within(panel).getByRole('button', { name: 'Cerrar la factura' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/purchase-invoices');
    expect(row).toHaveFocus();
  });

  it('pulsar el fondo lo cierra; pulsar dentro del panel no', async () => {
    const { user, view, row, panel } = await openDraftFromList();
    await user.click(within(panel).getByRole('heading', { name: DRAFT }));
    await user.click(within(panel).getByText('Suma de las líneas'));
    expect(screen.getByRole('dialog', { name: DRAFT })).toBeInTheDocument();
    // El fondo (::backdrop) es el propio <dialog>: el contenido lo ocupa entero.
    await user.click(panel);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/purchase-invoices');
    expect(row).toHaveFocus();
  });

  it('Atrás del navegador lo cierra y vuelve a la lista', async () => {
    const { view, row } = await openDraftFromList();
    await view.goBack();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/purchase-invoices');
    expect(screen.getByRole('heading', { level: 1, name: 'Facturas de compra' })).toBeVisible();
    expect(row).toHaveFocus();
  });

  it('Esc dentro de un diálogo del panel no cierra el panel', async () => {
    const { user, view, panel } = await openDraftFromList();
    await user.click(within(panel).getByRole('button', { name: 'Borrar borrador' }));
    const confirm = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    within(confirm).getAllByRole('button')[0]?.focus();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog', { name: DRAFT })).toBeInTheDocument();
    expect(view.currentUrl()).toBe('/purchase-invoices?invoice=501');
  });
});

describe('Panel de la factura: enlaces directos y antiguos', () => {
  it('un enlace con `?invoice=` abre la lista con el panel; cerrar quita el parámetro', async () => {
    const user = userEvent.setup();
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=500');
    const panel = await screen.findByRole('dialog', { name: REGISTERED });
    expect(within(panel).getByRole('link', { name: 'CO-2026-000001' })).toHaveAttribute(
      'href',
      '/entries/77',
    );
    expect(screen.getByRole('heading', { level: 1, name: 'Facturas de compra' })).toBeVisible();
    const row = await screen.findByRole('link', { name: 'DB-2026-10' });
    await user.click(within(panel).getByRole('button', { name: 'Cerrar la factura' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(view.currentUrl()).toBe('/purchase-invoices');
    // Sin la fila de origen, el foco va a la fila de esa factura en la lista.
    expect(row).toHaveFocus();
  });

  it('la dirección antigua `/purchase-invoices/501` redirige a la lista con el panel', async () => {
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices/501');
    await screen.findByRole('dialog', { name: DRAFT });
    expect(view.currentUrl()).toBe('/purchase-invoices?invoice=501');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Facturas de compra' }),
    ).toBeVisible();
  });

  it('un id no válido en la dirección: el panel dice que no existe, sin pedir nada', async () => {
    const view = renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=abc');
    const panel = await screen.findByRole('dialog', { name: 'Factura de compra' });
    expect(
      within(panel).getByText('Esta factura de compra no existe o no es de esta empresa.'),
    ).toBeInTheDocument();
    expect(view.requests.some((r) => r.url.includes('/purchase-invoices/abc'))).toBe(false);
  });

  it('una factura de otra empresa o inexistente: aviso de error dentro del panel', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=999');
    const panel = await screen.findByRole('dialog', { name: 'Factura de compra' });
    expect(
      await within(panel).findByText('No se ha podido cargar la factura de compra.'),
    ).toBeInTheDocument();
  });
});

describe('Panel de la factura: acciones', () => {
  it('borrar el borrador desde el panel lo cierra y lo quita de la lista', async () => {
    const { user, view, panel } = await openDraftFromList();
    await user.click(within(panel).getByRole('button', { name: 'Borrar borrador' }));
    const confirm = await screen.findByRole('dialog', { name: 'Borrar el borrador' });
    await user.click(within(confirm).getByRole('button', { name: 'Borrar borrador' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(view.currentUrl()).toBe('/purchase-invoices'));
    expect(calls(view.requests, 'DELETE', `${BASE}501/`)).toHaveLength(1);
    await waitFor(() => expect(screen.queryByRole('link', { name: 'DB-2026-77' })).toBeNull());
  });

  it('«Editar borrador» lleva al formulario de edición', async () => {
    const { user, view, panel } = await openDraftFromList();
    await user.click(within(panel).getByRole('button', { name: 'Editar borrador' }));
    await screen.findByRole('heading', {
      level: 1,
      name: 'Editar borrador de factura de compra',
    });
    expect(view.currentUrl()).toBe('/purchase-invoices/501/edit');
  });

  it('registrar desde el panel: el panel muestra el número y deja de ofrecer acciones', async () => {
    const { user, panel } = await openDraftFromList();
    await user.click(within(panel).getByRole('button', { name: 'Registrar factura' }));
    const dialog = await screen.findByRole('dialog', { name: 'Registrar la factura de compra' });
    await within(dialog).findByRole('table');
    await user.click(within(dialog).getByRole('button', { name: 'Registrar factura' }));
    const registered = await screen.findByRole('dialog', {
      name: 'Factura de compra FC-2026-000002',
    });
    expect(
      within(registered).getByText('Factura registrada con el número FC-2026-000002.'),
    ).toBeInTheDocument();
    expect(within(registered).queryByRole('button', { name: 'Registrar factura' })).toBeNull();
    expect(within(registered).queryByRole('button', { name: 'Borrar borrador' })).toBeNull();
  });

  it('registrada: sin acciones al pie', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=500');
    const panel = await screen.findByRole('dialog', { name: REGISTERED });
    expect(within(panel).queryByRole('button', { name: 'Editar borrador' })).toBeNull();
    expect(within(panel).queryByRole('button', { name: 'Borrar borrador' })).toBeNull();
    expect(within(panel).queryByRole('button', { name: 'Registrar factura' })).toBeNull();
  });
});

describe('Panel de la factura: rol', () => {
  it('el lector: sin acciones, sin adjuntos ni datos internos', async () => {
    const user = userEvent.setup();
    renderPurchases(purchasesWorld(), '/purchase-invoices', '2');
    await user.click(await screen.findByRole('link', { name: 'DB-2026-77' }));
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    expect(within(panel).getByRole('table', { name: 'Líneas de la factura' })).toBeInTheDocument();
    for (const name of ['Editar borrador', 'Borrar borrador', 'Registrar factura']) {
      expect(within(panel).queryByRole('button', { name })).toBeNull();
    }
    expect(within(panel).queryByText('Adjuntos')).toBeNull();
    expect(within(panel).queryByText('Pedido urgente')).toBeNull();
    expect(within(panel).queryByText('Avenida de Bata 1')).toBeNull();
  });

  it('el lector no ve datos internos aunque el servidor los envíe por error', async () => {
    const world = purchasesWorld();
    const serialize = world.purchases.serialize.bind(world.purchases);
    world.purchases.serialize = (raw, _role, list) => serialize(raw, 'admin', list);
    renderPurchases(world, '/purchase-invoices?invoice=501', '2');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    expect(within(panel).queryByText('Pedido urgente')).toBeNull();
    expect(within(panel).queryByText('Avenida de Bata 1')).toBeNull();
  });

  it('el contador: acciones, adjuntos y datos internos', async () => {
    renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=501', '3');
    const panel = await screen.findByRole('dialog', { name: DRAFT });
    for (const name of ['Editar borrador', 'Borrar borrador', 'Registrar factura']) {
      expect(within(panel).getByRole('button', { name })).toBeInTheDocument();
    }
    expect(within(panel).getByText('Adjuntos')).toBeInTheDocument();
    expect(within(panel).getByText('Pedido urgente')).toBeInTheDocument();
  });
});

describe('Panel de la factura: idiomas', () => {
  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=501');
    const panel = await screen.findByRole('dialog', { name: "Brouillon de facture d'achat" });
    expect(within(panel).getByRole('button', { name: 'Fermer la facture' })).toBeInTheDocument();
    expect(
      within(panel).getByRole('button', { name: 'Enregistrer la facture' }),
    ).toBeInTheDocument();
  });

  it('en inglés', async () => {
    await i18n.changeLanguage('en');
    renderPurchases(purchasesWorld(), '/purchase-invoices?invoice=501');
    await screen.findByRole('dialog', { name: /purchase invoice/i });
    expect(screen.getByRole('button', { name: 'Close the invoice' })).toBeInTheDocument();
  });
});
