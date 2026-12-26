import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { LANGUAGE_STORAGE_KEY } from '../i18n/languages';
import { json, ME_BODY } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { LANGUAGE_TRANSITION_MS } from './languageTransition';

const routes = {
  '/auth/refresh/': () => json({ access: 'R1' }),
  '/me/': () => json(ME_BODY),
};

describe('estructura principal', () => {
  it('marca el módulo activo con aria-current y navega a otro módulo', async () => {
    renderApp(routes, '/ledger');
    const nav = await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.getByRole('link', { name: 'Libro mayor' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('link', { name: 'Facturas de venta' }));
    expect(
      screen.getByRole('heading', { level: 1, name: 'Facturas de venta' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Facturas de venta' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(nav).toBeInTheDocument();
  });

  it('Ctrl K abre el buscador, evita la función del navegador y Esc lo cierra', async () => {
    renderApp(routes, '/ledger');
    await screen.findByRole('navigation', { name: 'Menú principal' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    // El atajo se registra en un useEffect (efecto pasivo) y el foco del diálogo también:
    // con la suite cargada, `findByRole` puede volver tras el commit y antes de que React
    // ejecute esos efectos. Se espera a que el atajo esté activo y a que llegue el foco.
    await waitFor(() => {
      const event = new KeyboardEvent('keydown', {
        key: 'k',
        ctrlKey: true,
        bubbles: true,
        cancelable: true,
      });
      fireEvent(window, event);
      expect(event.defaultPrevented).toBe(true);
    });

    const dialog = await screen.findByRole('dialog', { name: 'Buscar' });
    const input = screen.getByLabelText('Buscar cuentas, terceros, documentos y pantallas');
    await waitFor(() => expect(input).toHaveFocus());
    expect(dialog).toHaveTextContent('De momento solo se buscan pantallas');

    fireEvent(dialog, new Event('cancel', { cancelable: true }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('K sin Ctrl no abre el buscador', async () => {
    renderApp(routes, '/ledger');
    await screen.findByRole('navigation', { name: 'Menú principal' });
    const event = new KeyboardEvent('keydown', { key: 'k', bubbles: true, cancelable: true });
    fireEvent(window, event);
    expect(event.defaultPrevented).toBe(false);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('el botón del menú abre el buscador y «Cerrar» lo cierra', async () => {
    renderApp(routes, '/ledger');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Buscar/ }));
    expect(screen.getByRole('dialog', { name: 'Buscar' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cerrar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('Esc cierra el buscador aunque el campo tenga texto, y lo vacía', async () => {
    renderApp(routes, '/ledger');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Buscar/ }));
    const input = screen.getByRole('searchbox');
    await user.type(input, 'mayor');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Buscar/ }));
    expect(screen.getByRole('searchbox')).toHaveValue('');
  });

  it('el idioma se cambia en Ajustes (no en la barra superior) y se recuerda', async () => {
    renderApp(routes, '/ledger');
    const user = userEvent.setup();
    await screen.findByRole('link', { name: 'Libro mayor' });
    expect(screen.queryByRole('group', { name: 'Idioma' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Ajustes' }));
    await user.click(screen.getByRole('menuitem', { name: 'Idioma, Español' }));
    await user.click(screen.getByRole('menuitemradio', { name: /Français/ }));
    // Velo de carga de unos 3 s, con el texto ya en el idioma de destino.
    expect(screen.getByText('Passage au français').closest('[role="status"]')).not.toBeNull();
    expect(await screen.findByRole('link', { name: 'Grand livre' })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Passage au français')).not.toBeInTheDocument(), {
      timeout: LANGUAGE_TRANSITION_MS + 1000,
    });
    await user.click(screen.getByRole('button', { name: 'Paramètres' }));
    await user.click(screen.getByRole('menuitem', { name: 'Langue, Français' }));
    expect(screen.getByRole('menuitemradio', { name: /Français/ })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('fr');
    expect(document.documentElement.lang).toBe('fr');
    await i18n.changeLanguage('es');
  }, 15000);
});
