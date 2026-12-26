import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import i18n from '../i18n';
import { json, ME_BODY } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { NAV_COLLAPSED_STORAGE_KEY, readNavCollapsed } from './useNavCollapsed';

/** D-192: menú lateral plegable. */

const routes = {
  '/auth/refresh/': () => json({ access: 'R1' }),
  '/me/': () => json(ME_BODY),
};

const NAV_NAMES = [
  'Inicio',
  'Plan de cuentas',
  'Asientos',
  'Libro diario',
  'Libro mayor',
  'Balance de comprobación',
  'Estados financieros',
  'Terceros',
  'Facturas de venta',
  'Facturas de compra',
  'Periodos y cierres',
  'Tareas de cierre',
];

async function openApp(path = '/ledger', navName = 'Menú principal') {
  const view = renderApp(routes, path);
  const nav = await screen.findByRole('navigation', { name: navName });
  return { ...view, nav };
}

const shell = (nav: HTMLElement) => nav.closest('[data-nav]');

afterEach(async () => {
  vi.restoreAllMocks();
  if (i18n.language !== 'es') await i18n.changeLanguage('es');
});

describe('menú lateral plegable', () => {
  it('«Administración» se pliega sola, se recuerda y no esconde la página abierta', async () => {
    const user = userEvent.setup();
    const { nav, unmount } = await openApp('/audit');
    const title = within(nav).getByRole('button', { name: 'Administración' });
    expect(title).toHaveAttribute('aria-expanded', 'true');
    expect(within(nav).getByRole('link', { name: 'Usuarios' })).toBeInTheDocument();
    await user.click(title);
    expect(title).toHaveAttribute('aria-expanded', 'false');
    expect(within(nav).queryByRole('link', { name: 'Usuarios' })).toBeNull();
    expect(within(nav).getByRole('link', { name: 'Auditoría' })).toBeInTheDocument();
    unmount();

    const again = (await openApp()).nav;
    expect(within(again).queryByRole('link', { name: 'Auditoría' })).toBeNull();
    // En la columna de iconos no hay título que pulsar: salen todas las entradas.
    await user.click(screen.getByRole('button', { name: 'Plegar menú' }));
    expect(within(again).getByRole('link', { name: 'Auditoría' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Desplegar menú' }));
    await user.click(within(again).getByRole('button', { name: 'Administración' }));
    expect(within(again).getByRole('link', { name: 'Auditoría' })).toBeInTheDocument();
  });

  it('desplegado por defecto: el botón dice «Plegar menú», controla el menú y está expandido', async () => {
    const { nav } = await openApp();
    const toggle = screen.getByRole('button', { name: 'Plegar menú' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const controlled = document.getElementById(toggle.getAttribute('aria-controls') ?? '');
    expect(controlled).not.toBeNull();
    expect(controlled).toContainElement(nav);
    expect(shell(nav)).toHaveAttribute('data-nav', 'expanded');
    // Desplegado, las entradas no llevan tooltip: el nombre ya se ve.
    expect(within(nav).getByRole('link', { name: 'Libro mayor' })).not.toHaveAttribute('title');
  });

  it('plegado: cada entrada conserva su nombre accesible y lo muestra como tooltip', async () => {
    const { nav } = await openApp();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Plegar menú' }));

    const toggle = screen.getByRole('button', { name: 'Desplegar menú' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(shell(nav)).toHaveAttribute('data-nav', 'collapsed');
    for (const name of NAV_NAMES) {
      const link = within(nav).getByRole('link', { name });
      expect(link).toHaveAttribute('title', name);
    }
    // El módulo activo sigue marcado.
    expect(within(nav).getByRole('link', { name: 'Libro mayor' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    // El título de sección sigue para los lectores de pantalla y nombra su lista.
    expect(within(nav).getByRole('heading', { name: 'Facturas' })).toBeInTheDocument();
    expect(within(nav).getByRole('list', { name: 'Facturas' })).toBeInTheDocument();
    // Pie: cerrar sesión solo con icono, con nombre y tooltip.
    const logout = screen.getByRole('button', { name: 'Cerrar sesión' });
    expect(logout).toHaveAttribute('title', 'Cerrar sesión');
    expect(screen.getByRole('button', { name: 'Ajustes' })).toBeInTheDocument();
  });

  it('recuerda la preferencia en este navegador al volver a abrir la aplicación', async () => {
    const first = await openApp();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Plegar menú' }));
    expect(localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBe('1');
    first.unmount();

    const second = await openApp('/entries');
    expect(shell(second.nav)).toHaveAttribute('data-nav', 'collapsed');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Desplegar menú' }));
    expect(localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBeNull();
    expect(shell(second.nav)).toHaveAttribute('data-nav', 'expanded');
    expect(screen.getByRole('button', { name: 'Plegar menú' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('se maneja con el teclado (Intro y Espacio) y el foco se queda en el botón', async () => {
    const { nav } = await openApp();
    const user = userEvent.setup();
    const toggle = screen.getByRole('button', { name: 'Plegar menú' });
    toggle.focus();
    await user.keyboard('{Enter}');
    expect(shell(nav)).toHaveAttribute('data-nav', 'collapsed');
    expect(toggle).toHaveFocus();
    expect(toggle).toHaveAccessibleName('Desplegar menú');
    await user.keyboard(' ');
    expect(shell(nav)).toHaveAttribute('data-nav', 'expanded');
    expect(toggle).toHaveFocus();
  });

  it('plegado se puede navegar: el enlace lleva a su pantalla', async () => {
    localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, '1');
    const { nav } = await openApp();
    await userEvent.setup().click(within(nav).getByRole('link', { name: 'Facturas de venta' }));
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Facturas de venta' }),
    ).toBeInTheDocument();
    expect(shell(nav)).toHaveAttribute('data-nav', 'collapsed');
  });

  it('un valor guardado que no es «1» o un almacenamiento que falla dejan el menú desplegado', async () => {
    localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, 'true');
    const first = await openApp();
    expect(shell(first.nav)).toHaveAttribute('data-nav', 'expanded');
    first.unmount();

    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    const second = await openApp();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Plegar menú' }));
    // Sin almacenamiento, el cambio vale para esta visita.
    expect(shell(second.nav)).toHaveAttribute('data-nav', 'collapsed');
  });

  it.each(['yes', '{}', 'true', '0', ' 1', '1 ', '01', '"1"', 'null', '', '1'.repeat(100_000)])(
    'un valor guardado raro («%s») deja el menú desplegado y se puede plegar',
    async (value) => {
      localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, value);
      expect(readNavCollapsed()).toBe(false);
      const { nav } = await openApp();
      expect(shell(nav)).toHaveAttribute('data-nav', 'expanded');
      await userEvent.setup().click(screen.getByRole('button', { name: 'Plegar menú' }));
      expect(localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBe('1');
    },
  );

  it('si borrar la preferencia falla (cuota o modo privado), el menú se despliega igual', async () => {
    localStorage.setItem(NAV_COLLAPSED_STORAGE_KEY, '1');
    const { nav } = await openApp();
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('quota', 'QuotaExceededError');
    });
    await userEvent.setup().click(screen.getByRole('button', { name: 'Desplegar menú' }));
    expect(shell(nav)).toHaveAttribute('data-nav', 'expanded');
  });

  it('si guardar falla por cuota, el menú se pliega solo durante esta visita', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('quota', 'QuotaExceededError');
    });
    const { nav } = await openApp();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Plegar menú' }));
    expect(shell(nav)).toHaveAttribute('data-nav', 'collapsed');
    expect(localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBeNull();
  });

  it('si el propio acceso a localStorage lanza (navegador que lo bloquea), desplegado por defecto', async () => {
    vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
      throw new DOMException('denied', 'SecurityError');
    });
    expect(readNavCollapsed()).toBe(false);
    const { nav } = await openApp();
    expect(shell(nav)).toHaveAttribute('data-nav', 'expanded');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Plegar menú' }));
    expect(shell(nav)).toHaveAttribute('data-nav', 'collapsed');
  });

  it('pulsar muchas veces seguidas deja el estado y lo guardado coherentes', async () => {
    const { nav } = await openApp();
    const user = userEvent.setup();
    const toggle = screen.getByRole('button', { name: 'Plegar menú' });
    for (let i = 0; i < 7; i += 1) await user.click(toggle);
    expect(shell(nav)).toHaveAttribute('data-nav', 'collapsed');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(localStorage.getItem(NAV_COLLAPSED_STORAGE_KEY)).toBe('1');
  });

  it('en francés', async () => {
    await i18n.changeLanguage('fr');
    await openApp('/ledger', 'Menu principal');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Replier le menu' }));
    expect(screen.getByRole('button', { name: 'Déplier le menu' })).toBeInTheDocument();
  });
});
