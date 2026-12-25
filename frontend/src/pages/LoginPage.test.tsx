import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { json, ME_BODY } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';

const noSession = () => json({ detail: 'x', code: 'token_not_valid' }, 401);

async function fillAndSubmit(email: string, password: string) {
  const user = userEvent.setup();
  if (email) await user.type(screen.getByLabelText('Correo electrónico'), email);
  if (password) await user.type(screen.getByLabelText('Contraseña'), password);
  await user.click(screen.getByRole('button', { name: 'Acceder' }));
}

describe('LoginPage', () => {
  it('sin sesión muestra el inicio de sesión sin menú', async () => {
    renderApp({ '/auth/refresh/': noSession }, '/ledger');
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('permite ver la contraseña escrita', async () => {
    renderApp({ '/auth/refresh/': noSession });
    await screen.findByRole('heading', { name: 'Acceder' });
    expect(screen.getByLabelText('Correo electrónico')).toHaveAttribute(
      'placeholder',
      'nombre@empresa.com',
    );
    const user = userEvent.setup();
    const password = screen.getByLabelText('Contraseña');
    await user.type(password, 'secreta');
    expect(password).toHaveAttribute('type', 'password');
    const reveal = screen.getByRole('button', { name: 'Mostrar la contraseña' });
    expect(reveal).toHaveAttribute('aria-pressed', 'false');
    await user.click(reveal);
    expect(password).toHaveAttribute('type', 'text');
    expect(reveal).toHaveAttribute('aria-pressed', 'true');
    await user.click(reveal);
    expect(password).toHaveAttribute('type', 'password');
  });

  it('valida los campos antes de enviar', async () => {
    const { requests } = renderApp({ '/auth/refresh/': noSession });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillAndSubmit('', '');
    expect(screen.getByText('Escribe tu correo electrónico.')).toBeInTheDocument();
    expect(screen.getByText('Escribe tu contraseña.')).toBeInTheDocument();
    expect(screen.getByLabelText('Correo electrónico')).toHaveFocus();
    expect(screen.getByLabelText('Correo electrónico')).toHaveAttribute('aria-invalid', 'true');
    expect(requests.some((r) => r.url === '/api/auth/login/')).toBe(false);
  });

  it('avisa si el correo no tiene forma de correo', async () => {
    renderApp({ '/auth/refresh/': noSession });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillAndSubmit('ana', 'x');
    expect(screen.getByText(/El correo electrónico no es válido/)).toBeInTheDocument();
  });

  it('credenciales incorrectas', async () => {
    renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ detail: 'No active account' }, 401),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillAndSubmit('ana@example.com', 'mala');
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'El correo o la contraseña no son correctos',
    );
  });

  it('demasiados intentos, con el tiempo de espera', async () => {
    renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ detail: 'throttled' }, 429, { 'Retry-After': '42' }),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillAndSubmit('ana@example.com', 'x');
    expect(await screen.findByRole('alert')).toHaveTextContent('Espera 42 segundos');
  });

  it('sin conexión', async () => {
    renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => Promise.reject(new TypeError('Failed to fetch')),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillAndSubmit('ana@example.com', 'x');
    expect(await screen.findByRole('alert')).toHaveTextContent('No hay conexión con el servidor');
  });

  it('con credenciales correctas entra en la aplicación', async () => {
    renderApp({
      '/auth/refresh/': noSession,
      '/auth/login/': () => json({ access: 'A1' }),
      '/me/': () => json(ME_BODY),
    });
    await screen.findByRole('heading', { name: 'Acceder' });
    await fillAndSubmit('ana@example.com', 'buena');
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Plan de cuentas' }),
    ).toBeInTheDocument();
  });

  it('recupera la sesión al cargar si la cookie de refresh es válida', async () => {
    renderApp({ '/auth/refresh/': () => json({ access: 'R1' }), '/me/': () => json(ME_BODY) });
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Plan de cuentas' }),
    ).toBeInTheDocument();
  });

  it('cerrar sesión vuelve al inicio de sesión con un aviso', async () => {
    renderApp({
      '/auth/refresh/': () => json({ access: 'R1' }),
      '/me/': () => json(ME_BODY),
      '/auth/logout/': () => new Response(null, { status: 204 }),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Cerrar sesión' }));
    await user.click(await screen.findByRole('button', { name: 'Sí, cerrar sesión' }));
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('Has cerrado la sesión.');
    });
  });
});
