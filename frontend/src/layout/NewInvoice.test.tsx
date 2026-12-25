/**
 * «Agregar factura» en la barra superior: visible para administración y contabilidad, no
 * para consulta; el menú pegado al botón elige venta o compra y navega a su alta.
 */
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { json, meBody } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

type Role = Parameters<typeof meBody>[1];

function setup(role: Role, path = '/ledger') {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meBody('1', role)),
    },
    path,
  );
}

async function openMenu() {
  const user = userEvent.setup();
  const button = await screen.findByRole('button', { name: 'Agregar factura' });
  await user.click(button);
  const menu = await screen.findByRole('menu', { name: 'Agregar factura' });
  return { user, button, menu };
}

describe('Agregar factura en la barra superior', () => {
  it.each(['admin', 'accountant'] as const)(
    'aparece para %s en cualquier pantalla',
    async (role) => {
      setup(role, '/trial-balance');
      const button = await screen.findByRole('button', { name: 'Agregar factura' });
      expect(button).toHaveAttribute('title', 'Agregar factura');
      expect(button).toHaveAttribute('aria-haspopup', 'menu');
      expect(button).toHaveAttribute('aria-expanded', 'false');
    },
  );

  it('no aparece para consulta', async () => {
    setup('viewer');
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.queryByRole('button', { name: 'Agregar factura' })).not.toBeInTheDocument();
  });

  it('despliega las dos opciones pegadas al botón, con el foco en la venta', async () => {
    setup('admin');
    const { button, menu } = await openMenu();
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(button).toHaveAttribute('aria-controls', menu.id);
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(2);
    const sale = within(menu).getByRole('menuitem', { name: 'Factura de venta' });
    expect(sale).toHaveAccessibleDescription('Emitir una factura a un cliente');
    expect(sale).not.toHaveAttribute('aria-disabled');
    expect(within(menu).queryByText('Próximamente')).not.toBeInTheDocument();
    const purchase = within(menu).getByRole('menuitem', { name: 'Factura de compra' });
    expect(purchase).toHaveAccessibleDescription('Registrar la factura de un proveedor');
    await waitFor(() => expect(sale).toHaveFocus());
  });

  it.each(['admin', 'accountant'] as const)(
    'la venta lleva al alta de facturas de venta (%s) y cierra el menú',
    async (role) => {
      const view = setup(role);
      const { user, menu } = await openMenu();
      await user.click(within(menu).getByRole('menuitem', { name: 'Factura de venta' }));
      expect(view.currentUrl()).toBe('/sales-invoices/new');
      expect(screen.queryByRole('menu', { name: 'Agregar factura' })).not.toBeInTheDocument();
    },
  );

  it('la compra lleva al alta de facturas de compra y cierra el menú', async () => {
    const view = setup('accountant');
    const { user, menu } = await openMenu();
    await user.click(within(menu).getByRole('menuitem', { name: 'Factura de compra' }));
    expect(view.currentUrl()).toBe('/purchase-invoices/new');
    expect(screen.queryByRole('menu', { name: 'Agregar factura' })).not.toBeInTheDocument();
  });

  it('la compra también se elige con el teclado', async () => {
    const view = setup('admin');
    const { user, menu } = await openMenu();
    const sale = within(menu).getByRole('menuitem', { name: 'Factura de venta' });
    const purchase = within(menu).getByRole('menuitem', { name: 'Factura de compra' });
    await waitFor(() => expect(sale).toHaveFocus());
    await user.keyboard('{ArrowDown}');
    expect(purchase).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(sale).toHaveFocus();
    await user.keyboard('{ArrowUp}');
    expect(purchase).toHaveFocus();
    await user.keyboard('{Home}');
    expect(sale).toHaveFocus();
    await user.keyboard('{End}{Enter}');
    expect(view.currentUrl()).toBe('/purchase-invoices/new');
  });

  it('la venta también se elige con el teclado', async () => {
    const view = setup('accountant');
    const { user, menu } = await openMenu();
    await waitFor(() =>
      expect(within(menu).getByRole('menuitem', { name: 'Factura de venta' })).toHaveFocus(),
    );
    await user.keyboard('{Enter}');
    expect(view.currentUrl()).toBe('/sales-invoices/new');
  });

  it('Esc cierra y devuelve el foco al botón', async () => {
    setup('admin');
    const { user, button, menu } = await openMenu();
    await waitFor(() => expect(within(menu).getAllByRole('menuitem')[0]).toHaveFocus());
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu', { name: 'Agregar factura' })).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('se cierra al pulsar fuera y al volver a pulsar el botón', async () => {
    setup('admin');
    const { user, button } = await openMenu();
    await user.click(screen.getByRole('navigation', { name: 'Menú principal' }));
    expect(screen.queryByRole('menu', { name: 'Agregar factura' })).not.toBeInTheDocument();
    await user.click(button);
    expect(await screen.findByRole('menu', { name: 'Agregar factura' })).toBeInTheDocument();
    await user.click(button);
    expect(screen.queryByRole('menu', { name: 'Agregar factura' })).not.toBeInTheDocument();
  });

  it('en francés y en inglés', async () => {
    await i18n.changeLanguage('fr');
    try {
      const view = setup('admin');
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: 'Ajouter une facture' }));
      const menu = await screen.findByRole('menu', { name: 'Ajouter une facture' });
      expect(within(menu).getByRole('menuitem', { name: 'Facture de vente' })).toBeVisible();
      expect(within(menu).getByRole('menuitem', { name: 'Facture d’achat' })).toBeVisible();
      expect(within(menu).queryByText('Bientôt disponible')).not.toBeInTheDocument();
      view.unmount();
      await i18n.changeLanguage('en');
      setup('admin');
      await user.click(await screen.findByRole('button', { name: 'Add invoice' }));
      const en = await screen.findByRole('menu', { name: 'Add invoice' });
      expect(within(en).getByRole('menuitem', { name: 'Sales invoice' })).toBeVisible();
      expect(within(en).getByRole('menuitem', { name: 'Purchase invoice' })).toBeVisible();
      expect(within(en).queryByText('Coming soon')).not.toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('es');
    }
  });
});
