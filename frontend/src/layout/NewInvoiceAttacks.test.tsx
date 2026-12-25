/**
 * Pruebas de ataque básicas del botón «Agregar factura» (commit 1cfdfae): el rol consulta
 * no lo ve en ninguna pantalla ni idioma, ni hay un menú de alta oculto en el DOM.
 */
import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { json, meBody } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

function setupViewer(path: string) {
  return renderApp(
    {
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(meBody('1', 'viewer')),
    },
    path,
  );
}

const NAMES = /Agregar factura|Ajouter une facture|Add invoice/;

describe('Agregar factura: rol consulta', () => {
  it.each(['/ledger', '/trial-balance', '/purchase-invoices', '/entries', '/settings'])(
    'en %s no hay botón, ni menú, ni opción de compra',
    async (path) => {
      const view = setupViewer(path);
      await screen.findByRole('navigation', { name: 'Menú principal' });
      expect(screen.queryByRole('button', { name: NAMES })).not.toBeInTheDocument();
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
      expect(screen.queryByRole('menuitem', { name: /Factura de compra/ })).not.toBeInTheDocument();
      expect(document.querySelector('[aria-haspopup="menu"][title="Agregar factura"]')).toBeNull();
      view.unmount();
    },
  );

  it.each(['fr', 'en'])('tampoco en %s', async (language) => {
    await i18n.changeLanguage(language);
    try {
      setupViewer('/ledger');
      await screen.findByRole('navigation');
      expect(screen.queryByRole('button', { name: NAMES })).not.toBeInTheDocument();
    } finally {
      await i18n.changeLanguage('es');
    }
  });
});
