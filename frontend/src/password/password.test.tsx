import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { json, meBody, type RecordedRequest } from '../test/fakeApi';
import { renderApp } from '../test/renderApp';
import { resetToken } from './resetToken';

const TOKEN = 'eyJtIjoxLCJmIjoiYWJjIn0:1vXyZ0:Abc_def-123456789';
const NEW = 'Otra-contraseña-456';
const anonymous = {
  '/auth/refresh/': () => json({ detail: 'x', code: 'token_not_valid' }, 401),
};
const empty = (status: number) => new Response(null, { status });
const sent = (requests: RecordedRequest[], path: string) =>
  requests
    .filter((r) => r.url === `/api${path}`)
    .map((r) => JSON.parse(r.body ?? 'null') as unknown);

afterEach(async () => {
  resetToken.forget();
  window.history.replaceState(null, '', '/');
  await i18n.changeLanguage('es');
});

describe('¿Olvidaste tu contraseña?', () => {
  it('se llega desde el acceso con el correo ya escrito y no revela si la cuenta existe', async () => {
    const user = userEvent.setup();
    const { requests } = renderApp({
      ...anonymous,
      '/auth/password/forgot/': () => empty(202),
    });
    await user.type(await screen.findByLabelText('Correo electrónico'), 'ana@example.com');
    await user.click(screen.getByRole('link', { name: '¿Olvidaste tu contraseña?' }));
    expect(screen.getByLabelText('Correo electrónico')).toHaveValue('ana@example.com');
    await user.click(screen.getByRole('button', { name: 'Enviar enlace' }));
    expect(await screen.findByText(/Si ana@example.com tiene acceso/)).toBeInTheDocument();
    expect(sent(requests, '/auth/password/forgot/')).toEqual([
      { email: 'ana@example.com', language: 'es' },
    ]);
    await user.click(screen.getByRole('link', { name: 'Volver a Acceder' }));
    expect(screen.getByLabelText('Correo electrónico')).toHaveValue('ana@example.com');
  });

  it('no envía un correo mal escrito y explica el límite de intentos', async () => {
    const user = userEvent.setup();
    const { requests } = renderApp(
      { ...anonymous, '/auth/password/forgot/': () => json({ detail: 'x' }, 429) },
      '/recuperar-contrasena',
    );
    const field = await screen.findByLabelText('Correo electrónico');
    await user.type(field, 'ana');
    await user.click(screen.getByRole('button', { name: 'Enviar enlace' }));
    expect(field).toHaveFocus();
    expect(field).toHaveAttribute('aria-invalid', 'true');
    expect(sent(requests, '/auth/password/forgot/')).toEqual([]);
    await user.type(field, '@example.com');
    await user.click(screen.getByRole('button', { name: 'Enviar enlace' }));
    expect(await screen.findByText(/Demasiados intentos/)).toBeInTheDocument();
  });
});

describe('Contraseña nueva desde el enlace', () => {
  function open(reset: () => Response, hash = `#token=${encodeURIComponent(TOKEN)}`) {
    window.history.replaceState(null, '', `/nueva-contrasena${hash}`);
    const view = renderApp(
      { ...anonymous, '/auth/password/reset/': reset },
      `/nueva-contrasena${hash}`,
    );
    return { ...view, user: userEvent.setup() };
  }
  async function fill(user: ReturnType<typeof userEvent.setup>, first: string, second = first) {
    const password = screen.getByLabelText('Contraseña nueva');
    const confirm = screen.getByLabelText('Repite la contraseña nueva');
    await user.clear(password);
    await user.clear(confirm);
    await user.type(password, first);
    await user.type(confirm, second);
    await user.click(screen.getByRole('button', { name: 'Guardar contraseña' }));
  }

  it('quita el token de la dirección, la guarda y lleva al acceso', async () => {
    const { user, requests } = open(() => empty(204));
    expect(window.location.hash).toBe('');
    await fill(user, NEW);
    expect(await screen.findByRole('heading', { name: 'Contraseña cambiada' })).toBeInTheDocument();
    expect(sent(requests, '/auth/password/reset/')).toEqual([
      { token: TOKEN, password: NEW, language: 'es' },
    ]);
    await user.click(screen.getByRole('button', { name: 'Ir al inicio de sesión' }));
    expect(await screen.findByRole('heading', { name: 'Acceder' })).toBeInTheDocument();
  });

  it('comprueba la longitud y que coincidan antes de enviar', async () => {
    const { user, requests } = open(() => empty(204));
    await fill(user, 'corta');
    expect(screen.getByText(/demasiado corta/)).toBeInTheDocument();
    await fill(user, NEW, `${NEW}x`);
    expect(screen.getByText(/no coinciden/)).toBeInTheDocument();
    expect(screen.getByLabelText('Repite la contraseña nueva')).toHaveFocus();
    expect(sent(requests, '/auth/password/reset/')).toEqual([]);
  });

  it('explica por qué el servidor la rechaza y deja corregirla', async () => {
    const { user } = open(() => json({ password: ['Es demasiado común.'] }, 400));
    await fill(user, 'contraseña1234');
    expect(await screen.findByText(/Es demasiado común/)).toBeInTheDocument();
    expect(screen.getByLabelText('Contraseña nueva')).toHaveFocus();
  });

  it('con un enlace usado o caducado ofrece pedir otro', async () => {
    const { user } = open(() => json({ detail: 'x', code: 'invalid_reset_link' }, 400));
    await fill(user, NEW);
    expect(await screen.findByText('El enlace ya no vale')).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Pedir otro enlace' }));
    expect(await screen.findByRole('button', { name: 'Enviar enlace' })).toBeInTheDocument();
  });

  it.each(['', '#token=corto', '#token=%3Cscript%3Ealert(1)%3C%2Fscript%3Exxxxxxxx'])(
    'sin un token válido no pide la contraseña (%s)',
    (hash) => {
      open(() => empty(204), hash);
      expect(screen.getByText('El enlace ya no vale')).toBeInTheDocument();
      expect(screen.queryByLabelText('Contraseña nueva')).not.toBeInTheDocument();
    },
  );

  it('se abre en el idioma del correo', async () => {
    open(() => empty(204), `#token=${TOKEN}&lang=fr`);
    expect(await screen.findByText('Créez un nouveau mot de passe')).toBeInTheDocument();
  });
});

describe('Cambiar contraseña en el perfil', () => {
  async function open(change: (request: RecordedRequest) => Response) {
    let refreshes = 0;
    const view = renderApp({
      '/auth/refresh/': () => json({ access: `T${String((refreshes += 1))}` }),
      '/me/': () => json(meBody()),
      '/auth/password/change/': change,
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /^Tu perfil/ }));
    await user.click(screen.getByRole('button', { name: 'Cambiar contraseña' }));
    expect(screen.getByLabelText('Contraseña actual')).toHaveFocus();
    return { ...view, user };
  }
  async function fill(user: ReturnType<typeof userEvent.setup>, current: string) {
    if (current !== '') await user.type(screen.getByLabelText('Contraseña actual'), current);
    await user.type(screen.getByLabelText('Contraseña nueva'), NEW);
    await user.type(screen.getByLabelText('Repite la contraseña nueva'), NEW);
    await user.click(screen.getByRole('button', { name: 'Guardar contraseña' }));
  }

  it('la cambia y sigue la sesión con el token nuevo', async () => {
    const { user, requests, services } = await open(() => json({ access: 'NUEVO' }));
    await fill(user, 'la-de-antes');
    expect(await screen.findByText(/Contraseña cambiada/)).toBeInTheDocument();
    expect(sent(requests, '/auth/password/change/')).toEqual([
      { current_password: 'la-de-antes', password: NEW, language: 'es' },
    ]);
    await services.client.getMe();
    const last = requests.filter((r) => r.url === '/api/me/').at(-1);
    expect(JSON.stringify(last?.headers)).toContain('Bearer NUEVO');
    await user.click(screen.getByRole('button', { name: 'Cerrar' }));
    // Vuelve al perfil, de donde se abrió.
    expect(screen.getByRole('dialog', { name: 'Tu perfil' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Volver' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByRole('navigation', { name: 'Menú principal' })).toBeInTheDocument();
  });

  it('pide la actual y señala si no es correcta, sin cerrar la sesión', async () => {
    const { user, requests } = await open(() =>
      json({ detail: 'x', code: 'invalid_password' }, 400),
    );
    await fill(user, '');
    expect(screen.getByText('Escribe tu contraseña actual.')).toBeInTheDocument();
    expect(sent(requests, '/auth/password/change/')).toEqual([]);
    await user.type(screen.getByLabelText('Contraseña actual'), 'otra');
    await user.click(screen.getByRole('button', { name: 'Guardar contraseña' }));
    expect(await screen.findByText('La contraseña actual no es correcta.')).toBeInTheDocument();
    expect(screen.getByLabelText('Contraseña actual')).toHaveFocus();
  });

  it('no admite la misma contraseña', async () => {
    const { user } = await open(() =>
      json({ detail: 'x', code: 'same_password', field: 'password' }, 400),
    );
    await fill(user, NEW);
    expect(await screen.findByText(/debe ser distinta de la actual/)).toBeInTheDocument();
  });

  it('si el token ha caducado, lo renueva y repite el cambio', async () => {
    const { user, requests } = await open((request) =>
      JSON.stringify(request.headers).includes('Bearer T1')
        ? json({ detail: 'x' }, 401)
        : json({ access: 'NUEVO' }),
    );
    await fill(user, 'la-de-antes');
    expect(await screen.findByText(/Contraseña cambiada/)).toBeInTheDocument();
    expect(sent(requests, '/auth/password/change/')).toHaveLength(2);
  });
});
