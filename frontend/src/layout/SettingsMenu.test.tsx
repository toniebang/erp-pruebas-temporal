import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { json, meBody, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

/** Menú de ajustes (D-295) y cambio del nombre propio (D-293). */
const base = { '/auth/refresh/': () => json({ access: 'T' }), '/me/': () => json(meBody()) };

async function openMenu() {
  renderApp(base, '/ledger');
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Ajustes' }));
  return user;
}

const item = (name: RegExp) => screen.getByRole('menuitem', { name });

it('idioma y tema salen plegados, y «Ver perfil» el último y con el foco', async () => {
  await openMenu();
  const items = within(screen.getByRole('menu')).getAllByRole('menuitem');
  expect(items.map((node) => node.getAttribute('aria-label') ?? node.textContent)).toEqual([
    'Idioma, Español',
    expect.stringMatching(/^Tema, /),
    'Ver perfil',
  ]);
  expect(items[2]).toHaveFocus();
  expect(screen.queryByRole('menuitemradio')).toBeNull();
});

it('al pulsar una sección salen sus opciones y se pliega la otra', async () => {
  const user = await openMenu();
  await user.click(item(/^Idioma/));
  expect(item(/^Idioma/)).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getAllByRole('menuitemradio')).toHaveLength(3);
  expect(screen.getByRole('menuitemradio', { name: /Español/ })).toBeChecked();
  await user.click(item(/^Tema/));
  expect(item(/^Idioma/)).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('menuitemradio', { name: /Español/ })).toBeNull();
  // Elegir un tema lo aplica y deja el menú abierto, para poder comparar.
  await user.click(screen.getByRole('menuitemradio', { name: 'Ébano' }));
  expect(item(/^Tema, Ébano/)).toBeInTheDocument();
  await user.click(item(/^Tema/));
  expect(screen.queryByRole('menuitemradio')).toBeNull();
});

it('con el teclado: derecha despliega, izquierda pliega; al reabrirlo sale plegado', async () => {
  const user = await openMenu();
  await user.keyboard('{ArrowUp}');
  expect(item(/^Tema/)).toHaveFocus();
  await user.keyboard('{ArrowRight}');
  expect(item(/^Tema/)).toHaveAttribute('aria-expanded', 'true');
  expect(item(/^Tema/)).toHaveFocus();
  await user.keyboard('{ArrowUp}');
  expect(document.activeElement).toHaveAttribute('role', 'menuitemradio');
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('menu')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Ajustes' }));
  expect(screen.queryByRole('menuitemradio')).toBeNull();
});

it('cambia el nombre propio desde el perfil y lo enseña al momento', async () => {
  let name = 'Ana Nguema';
  const view = renderApp(
    {
      ...base,
      '/me/': () => json({ ...meBody(), full_name: name }),
      '/me/name/': (request: RecordedRequest) => {
        name = (JSON.parse(request.body ?? '{}') as { full_name: string }).full_name;
        return json({ full_name: name });
      },
    },
    '/ledger',
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: /^Tu perfil/ }));
  await user.click(screen.getByRole('button', { name: 'Cambiar tu nombre' }));
  const input = screen.getByRole('textbox', { name: /Nombre/ });
  const save = screen.getByRole('button', { name: 'Guardar' });
  expect(save).toBeDisabled(); // sin cambios no hay nada que guardar
  await user.clear(input);
  await user.type(input, '   ');
  expect(save).toBeDisabled();
  await user.clear(input);
  await user.type(input, ' Ana Nguema Obiang ');
  await user.click(save);
  await waitFor(() => expect(screen.getAllByText('Ana Nguema Obiang').length).toBeGreaterThan(0));
  const sent = view.requests.filter((r) => r.url === '/api/me/name/');
  expect(sent.map((r) => [r.method, r.body])).toEqual([
    ['PATCH', '{"full_name":"Ana Nguema Obiang"}'],
  ]);
});
